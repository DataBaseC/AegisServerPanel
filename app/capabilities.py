"""端点能力矩阵（2.1 M1）：一个端点"是什么"只在这里声明一次。

此前同一个端点的性质散在四处：

- 各 ``routes/*.py`` 的 ``Depends(require_internal)`` —— 是否要内网模式；
- ``auth.OPERATOR_FORBIDDEN_PREFIXES`` —— operator 禁止的前缀（黑名单）；
- ``auth._ADMIN_ONLY_ROUTES`` —— operator 禁止的「方法 + 路径正则」；
- ``confirm._EXACT_ACTIONS / _PATTERN_ACTIONS`` —— 哪些写操作要确认令牌。

四处各自表态，漏一处就是静默裸奔：2.1 修掉的「operator 能读任意 root 文件」
正是这样来的——写路径四处都登记了，读路径一处都没登记。

本模块先把这四种性质**收拢成一张表**，并配上「覆盖自检」：任何真实端点若不在
表里，`tests/test_capability_matrix.py` 直接变红，CI 拦在合并前。运行时判定
（``auth.rbac_denial``）暂时保持原实现不动，由同一份测试做**等价性对照**——
表与行为一旦漂移，测试立刻发现；等矩阵稳定后再把运行时切到本表（M2）。

字段含义：

- ``mode``：``public``（无需登录）/ ``auth``（需登录）/ ``internal``（需内网模式）；
- ``role``：允许访问的最低角色；``any`` < ``viewer`` < ``operator`` < ``admin``；
- ``what``：人读的能力名，出现在拒绝文案与诊断输出里。

范围控制：本文件只描述"能力"，不执行鉴权，也不引入新依赖。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Iterator

# ---- 模式 ----
PUBLIC = "public"
AUTH = "auth"
INTERNAL = "internal"

# ---- 角色 ----
ANY = "any"
VIEWER = "viewer"
OPERATOR = "operator"
ADMIN = "admin"
RANK = {ANY: 0, VIEWER: 1, OPERATOR: 2, ADMIN: 3}

# ---- 方法集合 ----
ALL = ("GET", "POST", "PUT", "PATCH", "DELETE")
READ = ("GET",)
WRITE = ("POST", "PUT", "PATCH", "DELETE")


@dataclass(frozen=True, slots=True)
class Cap:
    """一条能力声明：路径正则 + 方法集合 → 模式 / 最低角色 / 能力名 / 确认动作。

    ``confirm`` 不为空表示该操作必须先申请确认令牌（``X-Confirm-Token``），
    取值即 ``confirm.ACTIONS`` 里的动作名——这样"哪些操作要二次确认"也在同一张表里，
    不再有一份单独的路径→动作映射表。
    """

    pattern: re.Pattern[str]
    methods: tuple[str, ...]
    mode: str
    role: str
    what: str
    confirm: str | None = None

    def matches(self, method: str, path: str) -> bool:
        return method in self.methods and self.pattern.match(path) is not None


def cap(pattern: str, methods: tuple[str, ...], mode: str, role: str, what: str,
        confirm: str | None = None) -> Cap:
    return Cap(re.compile(pattern), tuple(methods), mode, role, what, confirm)


# 顺序即优先级：**具体的在前，宽泛的在后**（resolve 取第一条命中的声明）。
CAPS: tuple[Cap, ...] = (
    # ---------- 公开：壳、健康检查、登录前后 ----------
    cap(r"^/$", READ, PUBLIC, ANY, "面板首页"),
    cap(r"^/favicon\.ico$", READ, PUBLIC, ANY, "站点图标"),
    cap(r"^/healthz$", READ, PUBLIC, ANY, "健康检查"),
    cap(r"^/readyz$", READ, PUBLIC, ANY, "就绪检查（依赖不可用返回 503）"),
    # setup 只在未初始化时由端点自己拒绝；logout 对无会话请求是幂等的
    cap(r"^/api/auth/(?:status|login|setup|logout)$", ALL, PUBLIC, ANY,
        "登录 / 初始化 / 登录态 / 退出"),
    # ---------- 本人账号（任何已登录角色）----------
    cap(r"^/api/auth/(?:password|totp(?:/.*)?)$", ALL, AUTH, VIEWER, "本人密码与两步验证"),
    cap(r"^/api/system/version$", READ, AUTH, VIEWER, "版本信息"),

    # ---------- 只读观测面（viewer 可用）----------
    cap(r"^/api/system/", READ, AUTH, VIEWER, "系统信息 / 指标 / 历史 / 网络"),
    cap(r"^/api/processes(?:/[^/]+)?$", READ, AUTH, VIEWER, "进程列表与详情"),
    cap(r"^/api/services(?:/.*)?$", READ, AUTH, VIEWER, "服务列表与单元日志"),
    cap(r"^/api/logs", READ, AUTH, VIEWER, "日志读取与跟随"),
    cap(r"^/api/apps$", READ, AUTH, VIEWER, "应用与端口发现"),
    cap(r"^/api/storage/", READ, AUTH, VIEWER, "磁盘 / 挂载 / 体积 / SMART（只读）"),
    cap(r"^/api/snippets", READ, INTERNAL, VIEWER, "代码片段（令牌渲染为占位符）"),
    cap(r"^/api/panel/market$", READ, INTERNAL, VIEWER, "应用市场模板"),
    cap(r"^/api/panel/selfcheck$", READ, INTERNAL, OPERATOR, "自检快照（卡顿 / fd / 体积）"),

    # ---------- admin-only：等同 root 的能力 ----------
    cap(r"^/api/terminal/", ALL, INTERNAL, ADMIN, "网页终端 / 一次性命令执行"),
    cap(r"^/api/agent/tokens$", ("DELETE",), INTERNAL, ADMIN, "清空 Agent 令牌",
        confirm="tokens"),
    cap(r"^/api/agent/", ALL, INTERNAL, ADMIN, "Agent 令牌与接入"),
    cap(r"^/api/files/trash", ALL, INTERNAL, ADMIN, "回收站（可能含 root 文件副本）"),
    cap(r"^/api/system/power$", WRITE, INTERNAL, ADMIN, "重启 / 关机", confirm="power"),
    cap(r"^/api/system/self-update$", WRITE, INTERNAL, ADMIN, "自更新", confirm="update"),
    cap(r"^/api/storage/(?:mount|unmount)$", WRITE, INTERNAL, ADMIN, "挂载变更"),
    cap(r"^/api/panel/users", ALL, INTERNAL, ADMIN, "多用户管理"),
    cap(r"^/api/panel/config/import$", ("POST",), INTERNAL, ADMIN, "配置导入", confirm="config"),
    cap(r"^/api/panel/config", ALL, INTERNAL, ADMIN, "配置导出 / 导入 / 备份"),
    cap(r"^/api/panel/prefs", ALL, INTERNAL, ADMIN, "面板级参数"),
    cap(r"^/api/panel/listen", ALL, INTERNAL, ADMIN, "监听地址"),
    cap(r"^/api/panel/timezone", ALL, INTERNAL, ADMIN, "时区"),
    cap(r"^/api/panel/sessions", ALL, INTERNAL, ADMIN, "会话管理"),
    cap(r"^/api/panel/audit/export", ALL, INTERNAL, ADMIN, "审计导出"),
    cap(r"^/api/panel/logs/trim", ALL, INTERNAL, ADMIN, "日志清理"),
    cap(r"^/api/panel/recordings", ALL, INTERNAL, ADMIN, "会话录制（终端输入输出原文）"),
    cap(r"^/api/panel/maintenance/cron", ALL, INTERNAL, ADMIN, "crontab 写入"),
    cap(r"^/api/panel/maintenance/updates/apply$", ("POST",), INTERNAL, ADMIN,
        "安装系统更新", confirm="update"),
    cap(r"^/api/panel/maintenance/updates", ALL, INTERNAL, ADMIN, "系统更新"),
    cap(r"^/api/panel/maintenance/backups", WRITE, INTERNAL, ADMIN, "备份创建 / 上传 / 删除"),
    cap(r"^/api/panel/apps$", WRITE, INTERNAL, ADMIN, "常驻应用注册（命令即 shell）"),
    cap(r"^/api/panel/apps/[^/]+$", ("DELETE",), INTERNAL, ADMIN, "常驻应用删除",
        confirm="apps"),
    cap(r"^/api/panel/apps/[^/]+$", ("PUT",), INTERNAL, ADMIN, "常驻应用修改"),
    cap(r"^/api/panel/apps/[^/]+/(?:start|stop|restart|probe)$", WRITE, INTERNAL, ADMIN,
        "常驻应用启停（执行其命令）"),
    cap(r"^/api/panel/apps/[^/]+/logs$", ("DELETE",), INTERNAL, ADMIN, "常驻应用日志清理"),
    cap(r"^/api/panel/market/[^/]+/install$", WRITE, INTERNAL, ADMIN, "应用市场安装"),
    cap(r"^/api/panel/infra/ssh/keys$", WRITE, INTERNAL, ADMIN, "SSH 公钥写入"),
    cap(r"^/api/panel/infra/docker/containers/[^/]+$", ("DELETE",), INTERNAL, ADMIN,
        "Docker 容器删除", confirm="docker"),
    cap(r"^/api/panel/infra/firewall/[^/]+$", WRITE, INTERNAL, ADMIN, "防火墙规则变更",
        confirm="firewall"),
    cap(r"^/api/panel/infra/proxy/reload$", WRITE, INTERNAL, ADMIN, "反向代理重载",
        confirm="proxy"),
    cap(r"^/api/panel/boot(?:/.*)?$", WRITE, INTERNAL, ADMIN, "开机 / 守护任务变更"),

    # ---------- 文件管理（角色门槛 operator；路径范围另由 read/write_roots 约束）----
    cap(r"^/api/files/", ALL, INTERNAL, OPERATOR, "文件管理（读写在 read/write_roots 内）"),

    # 诊断包 = 配置全貌 + 审计 + 能力矩阵（已脱敏，但含用户名 / 地址 / 偏好 /
    # 读根 / 日志白名单）。operator 本该"能干活、带不走东西"（prefs 与
    # config/export 都是 admin），所以它不能从这个口子把配置整体带走（2.1 迭代 D）。
    cap(r"^/api/panel/diagnostics$", READ, INTERNAL, ADMIN, "导出自诊断包（含脱敏配置全貌）"),

    # ---------- 其余内网运维（operator）----------
    cap(r"^/api/panel/(?:apps|audit|boot|confirm|infra|security|tasks)", ALL,
        INTERNAL, OPERATOR, "面板运维（读与有界操作）"),
    cap(r"^/api/processes/[^/]+/(?:nice|signal)$", WRITE, INTERNAL, OPERATOR, "进程信号 / 优先级"),
    cap(r"^/api/services/[^/]+/action$", WRITE, INTERNAL, OPERATOR, "服务启停（有界、可回退）",
        confirm="service"),
    cap(r"^/api/panel/maintenance/backups(?:/remotes)?$", READ, INTERNAL, OPERATOR,
        "备份列表 / 远端列表"),
    cap(r"^/api/docs$|^/api/openapi\.json$", READ, INTERNAL, OPERATOR, "自包含 API 文档"),
)


def resolve(method: str, path: str) -> Cap | None:
    """返回该请求命中的第一条能力声明；未声明返回 None。"""
    for item in CAPS:
        if item.matches(method.upper(), path):
            return item
    return None


def denial(method: str, path: str, role: str) -> str:
    """角色是否被允许；返回空串表示放行。

    注意：这里只判**角色**。模式（public/auth/internal）由各路由的依赖与
    中间件执行，两者正交——同一端点可能"要登录"且"只给 admin"。
    """
    if role == ADMIN:
        return ""
    item = resolve(method, path)
    if item is None:
        return "该端点未在能力矩阵中声明（请补 app/capabilities.py）"
    if RANK.get(role, -1) >= RANK[item.role]:
        return ""
    label = {VIEWER: "只读账号（viewer）", OPERATOR: "运维账号（operator）"}.get(role, role)
    return f"{label}不能执行：{item.what}"


# ---------------------------------------------------------------- 覆盖自检

def walk_app_routes(routes: Iterable) -> Iterator[tuple[str, str]]:
    """展开 FastAPI 的路由树，产出 ``(method, path)``。

    FastAPI 0.16x 起 ``include_router`` 会挂一个延迟包含的 ``_IncludedRouter``
    （对 ``app.routes`` 直接遍历只能看到它，看不到真正的端点），所以这里优先
    展开 ``original_router.routes``。
    """
    for route in routes:
        sub = getattr(route, "original_router", None)
        if sub is not None:
            yield from walk_app_routes(sub.routes)
            continue
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None)
        if not path or not methods or path.startswith("/static"):
            continue
        for method in methods:
            if method in ("HEAD", "OPTIONS"):
                continue
            yield method, path


def uncovered(app) -> list[str]:
    """列出没有任何能力声明的端点（``METHOD path``），按字典序。"""
    missing = {
        f"{method} {path}"
        for method, path in walk_app_routes(app.routes)
        if resolve(method, path) is None
    }
    return sorted(missing)


def summary() -> list[dict]:
    """给诊断页 / 文档用的可读清单。"""
    return [
        {"what": item.what, "mode": item.mode, "role": item.role,
         "methods": list(item.methods), "pattern": item.pattern.pattern}
        for item in CAPS
    ]
