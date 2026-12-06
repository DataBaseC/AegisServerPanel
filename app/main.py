"""ServerPanel 应用入口与命令行启动逻辑。"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import socket
import sys
import time
from datetime import datetime
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from . import __version__, confirm
from .alerts import alerts as alert_manager
from .apps import consume_survive, supervisor
from .audit import audit
from .auth import extract_token, request_denial, require_auth
from .config import MODE_INTERNAL, MODE_LABELS, MODE_PUBLIC, config
from .health import lag_monitor, watchdog
from .metrics import metrics
from .metrics_store import store as metrics_store
from .notify import notify
from .prefs import prefs
from .processes import collect_process_rows
from .retention import run as run_retention
from .snapshot import snapshots
from .routes import (
    agent_routes,
    app_routes,
    apps_routes,
    auth_routes,
    file_routes,
    infra_routes,
    log_routes,
    maintenance_routes,
    market_routes,
    panel_routes,
    platform_routes,
    process_routes,
    recording_routes,
    service_routes,
    snippets_routes,
    storage_routes,
    system_routes,
    tasks_routes,
    terminal_routes,
    user_routes,
)

logger = logging.getLogger("serverpanel")
BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


async def _sampler() -> None:
    """周期性采样并落盘；2.0 起低功耗模式自动把间隔放宽到 10 秒。

    顺带每 6 小时清理一次过期审计文件（以前只在 import 时扫一次，
    长期不重启的部署等于永不清理）。
    """
    last_error: tuple[str, float] | None = None
    next_audit_cleanup = 0.0
    tick = 0
    while True:
        tick += 1
        try:
            now = asyncio.get_running_loop().time()
            if now >= next_audit_cleanup:
                await asyncio.to_thread(audit.cleanup_old)
                # 保留策略（2.1 迭代 C）：审计总量 / 回收站 / 临时目录 / 录制。
                # 单项失败在内部隔离，不会中断采样循环。
                report = await asyncio.to_thread(run_retention)
                logger.debug("保留策略: %s", report)
                next_audit_cleanup = now + 6 * 3600
            snapshot = await asyncio.to_thread(metrics.sample, True)
            # 采集与查询分离（2.1）：快照由这里发布，HTTP 只读，不再自己采样
            snapshots.publish_metrics(snapshot)
            # 进程表要两轮 /proc 扫描，降频到每 2 个采样周期（约 4s）；
            # 单独 try：进程采集失败不能影响指标与告警
            if tick % 2 == 1:
                try:
                    snapshots.publish_processes(
                        await asyncio.to_thread(collect_process_rows))
                except Exception as exc:
                    logger.debug("进程快照采集失败: %r", exc)
            for text in alert_manager.evaluate(snapshot):
                # 通知是阻塞 HTTP，必须下线程池（notify 内部失败只记审计）
                await asyncio.to_thread(notify, "alert", text)
        except Exception as exc:  # 采集失败不应影响服务，但要留下线索（限频防日志洪水）
            now = asyncio.get_running_loop().time()
            if last_error is None or last_error[0] != repr(exc) or now - last_error[1] > 300:
                logger.warning("性能采样失败: %r", exc)
                last_error = (repr(exc), now)
        await asyncio.sleep(10 if prefs.get("power.save_mode") else 2)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    # 单实例保护（2.1）：会话/限流计数/配置都在进程内存，多实例会互相覆盖。
    # 放在最前：`uvicorn app.main:app` 与 `--workers N` 都经过这里，拿不到锁就拒启。
    from .instance import acquire as _acquire_instance, lock_path_for as _lock_path

    _acquire_instance(_lock_path(config.path))
    # 能力矩阵自检（2.1 M1）：新端点忘了在 app/capabilities.py 声明时，这里点名。
    # 默认只告警（不打断现网启动）；CI 与发布前设 SERVERPANEL_STRICT_CAPABILITIES=1，
    # 有未声明端点就拒绝启动——"漏登记"从此是硬错误，而不是等出事才发现。
    from .capabilities import uncovered as _uncovered

    missing = _uncovered(app)
    if missing:
        logger.warning("能力矩阵缺少端点声明（%d 个）：%s", len(missing), ", ".join(missing))
        if os.environ.get("SERVERPANEL_STRICT_CAPABILITIES"):
            raise RuntimeError("能力矩阵缺少端点声明：" + ", ".join(missing))
    # 部署健壮性（2.1 审计）：正式入口 main() 已把 tempfile 迁到数据盘，但容器里
    # 常见 `uvicorn app.main:app` 直接启动，绕过 main()。这里补一次（幂等）。
    # 测试进程跳过：pytest 的 tmp_path 基于 tempfile，迁移会让一批用例路径语义变形。
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        from .utils import ensure_workdir

        logger.info("临时目录: %s", ensure_workdir(config.path))
    # 幂等：同一进程多次进出 lifespan（测试/嵌入）时恢复审计落盘线程
    audit.start()
    # 清扫历史遗留的下载打包临时目录（进程上次被杀时的残留）
    await asyncio.to_thread(file_routes.cleanup_stale_archives)
    # 审计历史清理同样是同步 IO（可能扫上千个文件），移到启动后执行；
    # 长期不重启的部署由 _sampler 每 6 小时复跑一次
    await asyncio.to_thread(audit.cleanup_old)
    # 采集器预热：先采一轮，保证服务开始接收请求时快照已就绪。
    # HTTP 读接口不再自己采样（采集与查询分离），没有这一步首屏会 503 几秒。
    try:
        snapshots.publish_metrics(await asyncio.to_thread(metrics.sample, True))
        snapshots.publish_processes(await asyncio.to_thread(collect_process_rows))
    except Exception as exc:  # 采集失败不应阻止服务启动
        logger.warning("首轮采集失败: %r", exc)
    task = asyncio.create_task(_sampler())
    # 事件循环卡顿监控（2.1 迭代 C）：/api/panel/selfcheck 与诊断包读它
    lag_task = asyncio.create_task(lag_monitor())
    # 自我看门狗（2.1 迭代 D）：采集器停转/循环卡顿 → 写审计，没人盯屏也能发现
    watch_task = asyncio.create_task(watchdog())
    # 常驻应用守护：拉起 autostart 应用，并接管崩溃重启
    await supervisor.serve()
    yield
    for pending in (task, lag_task, watch_task):
        pending.cancel()
    for pending in (task, lag_task, watch_task):
        with contextlib.suppress(asyncio.CancelledError):
            await pending
    # 托管应用的去留由交接标记决定：
    # - 升级 / 重启（CLI 先写了标记）→ 保留应用与 pidfile，新实例 adopt_all() 接管；
    # - 其余（--stop、崩溃、Ctrl-C）→ 一并结束，避免留下无人认领的孤儿。
    keep_apps = consume_survive()
    with contextlib.suppress(Exception):
        await supervisor.shutdown(keep_apps=keep_apps)
    # 审计队列是有界缓冲：正常退出要排空，否则重启前最后一批事件会丢。
    # 用 drain() 而不是 close()：单例不能停，停了这个进程后续的审计会被丢弃。
    with contextlib.suppress(Exception):
        await asyncio.to_thread(audit.drain)
    # 收尾：指标库关闭（WAL checkpoint），避免下次启动残留 -wal/-shm。
    # 两个单例都是"可重启"的：审计由本函数开头的 start() 复活，指标库下次用
    # 会重新 open，所以同一进程再次进出 lifespan（测试/嵌入）不会留下死对象。
    with contextlib.suppress(Exception):
        await asyncio.to_thread(metrics_store.close)


app = FastAPI(
    title="ServerPanel",
    version=__version__,
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,  # 不对外暴露接口文档
)


_CSP_TEMPLATE = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                 "connect-src 'self'{ws}; object-src 'none'; base-uri 'self'; "
                 "form-action 'self'; frame-ancestors 'none'")
# 为什么还要显式写 ws://<host>：connect-src 里的 'self' 在 Chrome 71 / Safari 16
# 之前**不覆盖 WebSocket**（scheme 不同）。旧 Android WebView 与 iOS 15 Safari
# 恰好是"手机上看服务器面板"的常见环境——网页终端会在控制台报 CSP 拦截，
# 页面上只是一直"连接中"。这里按请求 Host 放行同源 ws/wss。
_HOST_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-:[]")


def _csp_for(host: str | None) -> str:
    """生成 CSP。host 来自请求头，只接受 IP/域名/端口字符，防止头注入。"""
    extra = ""
    if host and len(host) <= 255 and all(ch in _HOST_CHARS for ch in host):
        extra = f" ws://{host} wss://{host}"
    return _CSP_TEMPLATE.format(ws=extra)


CSP = _csp_for(None)

# 状态变更类方法：对这些请求做 Origin 同源校验（Cookie 认证的 CSRF 纵深防御）
_STATE_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}


def _origin_ok(request: Request) -> bool:
    """有 Origin 头的状态变更请求必须同源或在白名单内。

    浏览器发跨站 POST 一定带 Origin；curl / 脚本不带 Origin，不受影响
    （它们本来也不用 Cookie）。与 SameSite=Lax 构成双重防护。
    """
    origin = request.headers.get("origin")
    if not origin:
        return True
    host = request.headers.get("host")
    if host and origin in (f"http://{host}", f"https://{host}"):
        return True
    return origin in config.allowed_origins


@app.middleware("http")
async def confirm_guard(request: Request, call_next):
    """高危操作的服务端确认令牌（2.0 M1）。

    路径命中矩阵时，必须带 ``X-Confirm-Token``（由 ``/api/panel/confirm`` 签发、
    2 分钟有效、绑定动作）。前端确认框只是引导，真正的门禁在这里。
    """
    action = confirm.action_for(request.method, request.url.path)
    # 公网模式下这些端点本来就会被 403 拦下，确认令牌只在允许执行的内网模式生效，
    # 避免把"模式不允许"误报成"缺少确认令牌"。
    # 令牌绑定申请者会话并一次性消费（防止同一令牌被重放/被其他人复用）。
    if action and config.mode == MODE_INTERNAL and not confirm.verify(
            request.headers.get("x-confirm-token", ""), action,
            extract_token(request)):
        return JSONResponse(
            status_code=400,
            content={"detail": "危险操作需要服务端确认令牌（请在面板中确认后重试）"},
        )
    return await call_next(request)


@app.middleware("http")
async def rbac_guard(request: Request, call_next):
    """方法级 RBAC（2.0 M4）：只在启用多用户后才生效。

    放在 security_headers 内层，是为了让 403 响应同样带上完整的安全响应头。
    判定集中在 ``auth.rbac_denial``：viewer 的非 GET 一律拒绝（白名单
    ``/api/auth/*`` 的自身账号操作），operator 对管理员专属路径拒绝；
    未启用多用户时直接放行——单密码部署的行为与 M3 完全一致。
    """
    denial = request_denial(request)
    if denial:
        return JSONResponse(status_code=403, content={"detail": denial})
    return await call_next(request)


# 超过这个耗时就记一条日志（正常请求零日志；测试里会 monkeypatch 成 0）
SLOW_REQUEST_SECONDS = 2.0


@app.middleware("http")
async def slow_request_log(request: Request, call_next):
    """慢请求日志（2.1 迭代 D）：access_log 关掉是为了少写盘，但"面板变慢"时
    就没法定位是哪个端点。这里只记超过 2 秒的请求（正常请求零日志），
    探活类路径排除（监控每几秒一次，卡了也没意义）。"""
    started = time.perf_counter()
    response = await call_next(request)
    elapsed = time.perf_counter() - started
    path = request.url.path
    if elapsed > SLOW_REQUEST_SECONDS and path not in ("/healthz", "/readyz"):
        logger.warning("慢请求 %.2fs %s %s", elapsed, request.method, path)
    return response


@app.middleware("http")
async def security_headers(request: Request, call_next):
    if request.method in _STATE_CHANGING and not _origin_ok(request):
        return JSONResponse(status_code=403, content={"detail": "跨站请求被拒绝（Origin 不匹配）"})
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = _csp_for(request.headers.get("host"))
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif request.url.path == "/" or request.url.path.startswith("/static/"):
        # 静态壳必须回源校验（2.1）：面板一键升级后，浏览器不能继续用旧的 app.js
        # ——否则用户永远看不到新界面，只能靠"清缓存"自救。no-cache 不是不缓存：
        # ETag/Last-Modified 还在，内容没变就是 304，几乎不花流量。
        response.headers["Cache-Control"] = "no-cache"
    if request.url.path.endswith("/sw.js"):
        # Service Worker 的默认最大作用域是脚本所在目录（/static/）。不显式放开，
        # PWA 的离线壳与根页面 fetch 处理都不生效（manifest 的 scope 写的是 /）。
        response.headers["Service-Worker-Allowed"] = "/"
    # TLS 部署（含反代终止）时下发 HSTS
    proto = request.url.scheme
    if config.trust_proxy:
        proto = (request.headers.get("x-forwarded-proto") or proto).split(",")[0].strip()
    if proto == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    # 内部细节只进日志不回传给客户端；本地调试可设 SERVERPANEL_DEBUG=1
    logger.exception("未处理异常 %s %s", request.method, request.url.path)
    detail = f"服务器内部错误: {exc}" if os.environ.get("SERVERPANEL_DEBUG") else "服务器内部错误"
    return JSONResponse(status_code=500, content={"detail": detail})


for module in (
    auth_routes,
    system_routes,
    storage_routes,
    process_routes,
    service_routes,
    log_routes,
    file_routes,
    terminal_routes,
    app_routes,
    agent_routes,
    apps_routes,
    tasks_routes,
    snippets_routes,
    panel_routes,
    maintenance_routes,
    infra_routes,
    user_routes,
    market_routes,
    platform_routes,
    recording_routes,
):
    app.include_router(module.router)

# 日志实时跟随的 WS 路由不带 require_auth（WS 内部自查会话）
app.include_router(log_routes.stream_router)


@app.get("/healthz")
async def healthz(request: Request):
    # 1.4.0 起最小化：不再对外暴露版本号与构建号（便于攻击者匹配已知漏洞），
    # 也不暴露 initialized（探测"是否已设置密码"）。
    # 2.0 审查修复：只对**本机回环**请求附带 version —— 否则 upgrade 流程的
    # `expect_version` 永远匹配不上，等于"新版本真的起来了吗"从来没被验证过
    # （manage.health_check 只能看到服务在响应，旧版进程照样算通过）。
    client = request.client.host if request.client else ""
    if client in ("127.0.0.1", "::1", "localhost"):
        return {"ok": True, "version": __version__}
    return {"ok": True}


@app.get("/readyz")
async def readyz():
    """就绪检查：依赖坏了返回 503，但进程可能还活着（存活看 /healthz）。

    两者分开的意义：``/healthz`` 只回答"进程在不在"（重启判定）；
    这里回答"能不能正常干活"（摘流量判定）。指标库打不开、配置读不出、
    采集器没起来时，服务该被判为未就绪，而不是让用户对着空页面猜。
    """
    checks = {
        "config": config.load_error is None,
        "metrics_store": metrics_store.healthy,
        "collector": snapshots.metrics() is not None,
    }
    ok = all(checks.values())
    return JSONResponse(status_code=200 if ok else 503,
                        content={"ok": ok, "checks": checks})


@app.get("/api/system/version")
async def system_version(_session: dict = Depends(require_auth)):
    """版本信息（需登录）：前端升级流程轮询用，公网不可见。"""
    build = None
    version_file = BASE_DIR / "VERSION"
    if version_file.exists():
        build = version_file.read_text("utf-8").strip() or None
    return {"ok": True, "version": __version__, "build": build,
            "initialized": config.initialized}


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/favicon.ico")
async def favicon():
    icon = STATIC_DIR / "favicon.svg"
    if icon.exists():
        return FileResponse(icon, media_type="image/svg+xml")
    return Response(status_code=204)


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# 文本响应压缩（2.1 迭代 D）：实测 app.js 305KB → 81KB、style.css 37KB → 9KB，
# 手机移动网络首屏少下 ~250KB；轮询的 JSON（进程 35KB、端口/文件列表）同样受益，
# 长期运行的流量成本也一起降。大文件下载**不能**压：zip/tar/图片本来就压不动，
# 再压一遍只是把 CPU 烧满（单核 100% 跑 1GB），所以那些响应显式带
# Content-Encoding: identity，Starlette 见到已有的 content-encoding 就跳过。
app.add_middleware(GZipMiddleware, minimum_size=1024)


def local_addresses() -> list[str]:
    addresses = set()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            addresses.add(info[4][0])
    except OSError:
        pass
    with contextlib.suppress(OSError):
        # closing 保证 connect 失败时也归还 fd（原写法异常路径会泄漏 socket）
        with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)) as sock:
            sock.connect(("8.8.8.8", 80))
            addresses.add(sock.getsockname()[0])
    return sorted(a for a in addresses if not a.startswith("127."))


def banner(host: str, port: int) -> None:
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    internal = config.mode == MODE_INTERNAL
    try:
        print("\n  ServerPanel %s 已启动" % __version__)
        print("  本机访问:   http://%s:%d" % (shown, port))
        for address in local_addresses():
            print("  局域网访问: http://%s:%d" % (address, port))
        print("  当前模式:   %s" % MODE_LABELS.get(config.mode, config.mode))
        if internal:
            print("              （已解锁终端、文件管理与全部控制功能）")
            tokens = config.agent_tokens
            agent = (f"已启用（{len(tokens)} 个令牌）" if tokens
                     else "未启用（serverpanel --agent-token 生成）")
            print("  Agent 接入: %s" % agent)
        else:
            print("              （只读监控；执行 serverpanel --enable-internal 解锁全部功能）")
        if not config.initialized:
            print("  首次使用：打开上面的地址，设置面板密码")
        print("  配置文件:   %s" % config.path)
        print("  按 Ctrl+C 停止\n")
    finally:
        sys.stdout.flush()  # 保证在 systemd / 重定向场景下也能立即看到地址


def _show_agent_tokens() -> None:
    """列出 Agent 令牌（哈希存储，只能展示元数据）。"""
    tokens = config.agent_tokens
    if not tokens:
        print("尚未生成 Agent 接入令牌，执行 serverpanel --agent-token 生成。")
        return
    print(f"当前 Agent 接入令牌（共 {len(tokens)} 个，哈希存储无法取回明文）：")
    for item in tokens:
        expires = int(item.get("expires_at") or 0)
        expire_text = ("永不过期" if not expires
                       else f"{datetime.fromtimestamp(expires):%Y-%m-%d} 过期")
        print(f"  [{item.get('id')}] {item.get('name')} · "
              f"{item.get('scope')} · {expire_text}")


def main() -> int:
    parser = argparse.ArgumentParser(prog="serverpanel", description="ServerPanel — 本地部署的 Ubuntu 系统控制台")
    parser.add_argument("--host", default=os.environ.get("SERVERPANEL_HOST", "0.0.0.0"),
                        help="监听地址，默认 0.0.0.0（局域网可访问）")
    parser.add_argument("--port", type=int, default=int(os.environ.get("SERVERPANEL_PORT", "8787")),
                        help="监听端口，默认 8787")
    parser.add_argument("--config", help="配置文件路径，默认 /etc/serverpanel/config.json")
    parser.add_argument("--ssl-certfile", help="HTTPS 证书路径（可选）")
    parser.add_argument("--ssl-keyfile", help="HTTPS 私钥路径（可选）")

    # 以下命令用于在服务器本机管理面板，执行后立即退出。
    # 内网模式只能通过这些命令切换，面板界面不提供切换入口。
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--set-password", metavar="PASSWORD", help="直接设置/重置面板密码后退出")
    action.add_argument("--enable-internal", action="store_true",
                        help="激活内网模式：解锁终端、文件管理、电源等全部功能")
    action.add_argument("--disable-internal", action="store_true",
                        help="关闭内网模式，回到公网只读模式")
    action.add_argument("--show-mode", action="store_true", help="显示当前运行模式后退出")
    action.add_argument("--agent-token", action="store_true",
                        help="生成（轮换）Agent 接入令牌并打印后退出")
    action.add_argument("--show-agent-token", action="store_true",
                        help="显示当前 Agent 接入令牌后退出")
    action.add_argument("--revoke-agent-token", action="store_true",
                        help="吊销 Agent 接入令牌后退出")

    # ---- 生命周期管理：安装 / 启停 / 升级（替代手工维护 systemd unit 与守护脚本）----
    action.add_argument("--install", action="store_true",
                        help="安装：生成启动命令、VERSION 标记与守护（systemd 或内置 supervisor）并启动")
    action.add_argument("--start", action="store_true", help="启动面板服务")
    action.add_argument("--stop", action="store_true", help="停止面板服务")
    action.add_argument("--restart", action="store_true", help="重启面板服务")
    action.add_argument("--status", action="store_true", help="查看运行状态与健康检查")
    action.add_argument("--update", action="store_true",
                        help="git 升级：备份配置 → fetch → 切换目标版本 → 装依赖 → 重启 → 健康检查，失败自动回滚")
    action.add_argument("--show-version", action="store_true", help="显示版本与部署来源后退出")

    # ---- 常驻应用 / 常用操作（面板不可用时的救火入口）----
    action.add_argument("--apps", nargs="+", metavar="ACTION", default=None,
                        help="管理常驻应用：list / start|stop|restart|remove|logs <名称>")
    action.add_argument("--recipe", nargs="+", metavar="ACTION", default=None,
                        help="常用操作：list / run <任务ID> [参数=值 ...]")

    parser.add_argument("--app-dir", default=str(BASE_DIR),
                        help="应用目录（install/update/start/stop 使用，默认为代码所在目录）")
    parser.add_argument("--update-ref", default=os.environ.get("SERVERPANEL_UPDATE_REF", "origin/main"),
                        help="update 目标分支/标签/commit，默认 origin/main")
    parser.add_argument("--update-force", action="store_true",
                        help="update 时容忍本地改动（自动 stash）")
    args = parser.parse_args()

    if args.config:
        # 正常路径下 config 单例在**导入期**就已按 argv 解析（app/config.py 的
        # cli_config_path）：audit / metrics_store / trash / 应用注册表都是模块级
        # 单例，目录在导入时按 config.path 推导，晚赋值会让它们全留在默认目录。
        # 这里只兜底"库内嵌调用（不经 argv）"的场景，并明确提示状态目录不会跟随。
        requested = Path(args.config).expanduser()
        if requested != config.path:
            print(f"警告：--config 只在进程启动时生效；当前已导入的状态目录仍基于 "
                  f"{config.path}（审计/指标/回收站/应用注册表不会改写）", file=sys.stderr)
            config.path = requested
            config.load()

    # ---- 生命周期命令 ----
    if any((args.install, args.start, args.stop, args.restart, args.status, args.update)):
        from . import manage  # 延迟导入，常规启动路径不付出额外开销

        target_dir = Path(args.app_dir).expanduser().resolve()
        if args.install:
            return manage.cmd_install(target_dir, args.host, args.port)
        if args.start:
            return manage.cmd_start(target_dir)
        if args.stop:
            return manage.cmd_stop(target_dir)
        if args.restart:
            return manage.cmd_restart(target_dir)
        if args.status:
            return manage.cmd_status(target_dir)
        return manage.cmd_update(target_dir, args.update_ref, args.update_force)

    # ---- 常驻应用 / 常用操作 ----
    if args.apps is not None or args.recipe is not None:
        from . import manage

        target_dir = Path(args.app_dir).expanduser().resolve()
        if args.apps is not None:
            return manage.cmd_apps(target_dir, list(args.apps))
        return manage.cmd_recipe(list(args.recipe))

    if args.show_version:
        print(f"ServerPanel {__version__}")
        version_file = Path(args.app_dir) / "VERSION"
        if version_file.exists():
            print(f"部署来源: {version_file.read_text().strip()}")
        if (Path(args.app_dir) / ".git").exists():
            import subprocess
            r = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                               cwd=args.app_dir, capture_output=True, text=True)
            if r.returncode == 0:
                print(f"代码版本: {r.stdout.strip()}")
        print(f"配置文件: {config.path}")
        return 0

    if args.set_password:
        try:
            config.set_password(args.set_password)
        except ValueError as exc:
            print(f"设置失败: {exc}", file=sys.stderr)
            return 1
        print(f"面板密码已更新，配置文件: {config.path}")
        return 0

    if args.show_mode:
        print(f"当前模式: {MODE_LABELS.get(config.mode, config.mode)}")
        print(f"配置文件: {config.path}")
        return 0

    if args.agent_token:
        token = config.issue_agent_token()
        audit.record_cli("token_created", "CLI 生成令牌", "scope=full")
        print("Agent 接入令牌已生成（full 作用域）：")
        print(f"  {token}")
        print("  使用方式：POST /api/terminal/exec，请求头 X-Agent-Token: <令牌>")
        print("  生效条件：仅在【内网模式】下有效；关闭内网模式后立即失效。")
        print("  明文仅此一次展示，遗失请重新生成（磁盘上只存哈希）。")
        return 0

    if args.show_agent_token:
        _show_agent_tokens()
        return 0

    if args.revoke_agent_token:
        count = config.revoke_all_agent_tokens()
        audit.record_cli("tokens_revoked_all", "-", f"吊销 {count} 个令牌")
        print(f"已吊销全部 {count} 个 Agent 接入令牌，旧令牌立即失效。")
        return 0

    if args.enable_internal:
        config.set_mode(MODE_INTERNAL)
        audit.record_cli("mode_change", "internal", "激活内网模式")
        print("已激活内网模式（完全控制）")
        print("  已解锁：网页终端、文件读写、进程信号、服务启停、挂载/卸载、开关机")
        print("  生效说明：正在运行的面板会在数秒内自动识别，无需重启服务")
        print("  安全提醒：请关闭后执行 serverpanel --disable-internal")
        return 0

    if args.disable_internal:
        config.set_mode(MODE_PUBLIC)
        audit.record_cli("mode_change", "public", "关闭内网模式")
        print("已关闭内网模式，回到公网模式（只读监控）")
        print("  终端、文件管理、电源等敏感功能已锁定")
        return 0

    # 临时目录挪到数据盘（2.1）：multipart 解析 / 打包 / 上传半成品都走 tempfile，
    # 容器里 /tmp 是 tmpfs 时，一次大上传就能把内存打满（先杀面板）。
    # 放在进程启动处而不是 lifespan：这是**进程级**设置，测试用 TestClient 不该被改动
    # （pytest 的 tmp_path 也基于 tempfile，挪走会让一批用例的路径语义变形）。
    from .utils import ensure_workdir

    logger.info("临时目录: %s", ensure_workdir(config.path))
    # 单实例保护（2.1）：拿到失败就直接退出并说清原因，不必等 uvicorn 起完端口
    from .instance import acquire as _acquire_instance, lock_path_for as _lock_path

    try:
        _acquire_instance(_lock_path(config.path))
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    banner(args.host, args.port)
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_level="info",
        access_log=False,
        ssl_certfile=args.ssl_certfile,
        ssl_keyfile=args.ssl_keyfile,
        # 优雅关闭限时：默认无限等待，一个未完成的 WebSocket 就能把重启
        # 卡成几分钟甚至永久（实测教训），守护脚本会被它堵死
        timeout_graceful_shutdown=10,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
