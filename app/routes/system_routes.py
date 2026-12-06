"""系统信息、性能指标、电源操作、面板自升级。"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import shell
from ..audit import AuditEvent, audit
from ..auth import client_ip, require_auth, require_internal
from ..config import MODE_INTERNAL, config
from ..metrics import basic_info, metrics, top_processes
from ..prefs import prefs
from ..snapshot import ready_payload
from ..utils import is_root

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(require_auth)])

# 仓库根目录（app/ 的上级）
BASE_DIR = Path(__file__).resolve().parent.parent.parent


class PowerBody(BaseModel):
    action: str  # reboot | shutdown | cancel
    confirm: str = ""


class SelfUpdateBody(BaseModel):
    ref: str = ""  # 目标分支/标签/commit，空 = 默认 origin/main


@router.get("/info")
async def info():
    return basic_info()


@router.get("/metrics")
async def current_metrics():
    """实时指标：只读后台采集器发布的快照（采集与查询分离，2.1）。

    2.1 之前这里每次请求都跑一遍全量 psutil，并把结果写回采样基线：5 个标签页
    相当于每秒 2.5 次重复采样，历史曲线被请求节奏污染（速率出现 0 或翻倍）。
    现在请求成本 = 一次字典拷贝；采集周期与「低功耗模式」由后台统一控制。
    """
    got = metrics.latest()
    if got is None:
        # 服务刚启动、首轮采样还没完成（lifespan 会先采一次，正常见不到）
        raise HTTPException(503, "指标采集尚未就绪，请稍后刷新")
    data, age = got
    interval = 10 if prefs.get("power.save_mode") else 2
    # 统一走 snapshot.ready_payload（2.1）：stale/age 的判定只许一处实现，
    # 否则"3 个周期"这个口径迟早会在两处漂移
    payload = ready_payload(data, interval, age)
    payload["mode"] = config.mode  # 前端据此实时感知模式变化
    payload["sample_interval"] = interval
    return payload


@router.get("/history")
async def history(period: str = "1h"):
    """历史曲线（2.0 M2）：优先读 SQLite（支持 1h/1d/30d/365d），无数据回落内存。"""
    from ..metrics_store import RANGES, store

    if period not in RANGES:
        period = "1h"
    points = await asyncio.to_thread(store.query, period)
    if points:
        return {"points": points, "interval": RANGES[period][1],
                "source": "sqlite", "range": period}
    # 内存回落：interval 要跟当前采样节奏一致（低功耗模式是 10 秒），
    # range 也补上——两个分支的字段集合必须一致，否则按 sqlite 分支写的
    # 前端/脚本在"库还没数据"时会拿到 undefined。
    interval = 10 if prefs.get("power.save_mode") else 2
    return {"points": metrics.history_list(), "interval": interval,
            "source": "memory", "range": period}


@router.get("/processes")
async def processes(limit: int = 15, sort: str = "cpu"):
    return top_processes(limit=max(1, min(limit, 100)), sort=sort)


def _collect_network() -> dict:
    """读网卡 / 地址 / 计数（同步，调用方负责放线程池）。"""
    import psutil

    # Android / PRoot 会把内核的 PermissionError 直接抛出来（不是 psutil.Error）：
    # /proc/net/dev 读不到时，原来整个「网络」视图 500。这里逐项降级：
    # 计数/速率读不到就报 0，页面上仍能看到网卡与地址，并在 degraded 里说明原因。
    degraded: list[str] = []

    def safe(label, fn, default):
        try:
            return fn()
        except (psutil.Error, OSError) as exc:
            degraded.append(f"{label}: {exc}")
            return default

    counters = safe("net_io_counters", lambda: psutil.net_io_counters(pernic=True), {}) or {}
    stats = safe("net_if_stats", psutil.net_if_stats, {}) or {}
    addrs = safe("net_if_addrs", psutil.net_if_addrs, {}) or {}

    interfaces = []
    for name, addr_list in addrs.items():
        nic = counters.get(name)
        st = stats.get(name)
        interfaces.append({
            "name": name,
            "up": bool(st.isup) if st else False,
            "speed": st.speed if st else 0,
            "mtu": st.mtu if st else 0,
            "addresses": [
                {"family": str(a.family), "address": a.address, "netmask": a.netmask}
                for a in addr_list
            ],
            "bytes_sent": nic.bytes_sent if nic else 0,
            "bytes_recv": nic.bytes_recv if nic else 0,
            "packets_sent": nic.packets_sent if nic else 0,
            "packets_recv": nic.packets_recv if nic else 0,
        })
    return {"interfaces": interfaces, "degraded": degraded}


# 网卡列表 / 地址 / 状态变化很慢（秒级通量才变），而前端 6 秒轮询一次。
# 5 秒 TTL 缓存 + 线程池执行：多标签页不再放大成 N 倍 /proc 读取，
# 也避免 psutil 的系统调用直接跑在事件循环上（慢盘 / PRoot 上会卡顿）。
_NETWORK_CACHE: tuple[float, dict] | None = None
_NETWORK_TTL = 5.0


@router.get("/network")
async def network():
    global _NETWORK_CACHE
    now = time.monotonic()
    if _NETWORK_CACHE is not None and now - _NETWORK_CACHE[0] < _NETWORK_TTL:
        return _NETWORK_CACHE[1]
    data = await asyncio.to_thread(_collect_network)
    _NETWORK_CACHE = (now, data)
    return data


@router.get("/capabilities")
async def capabilities():
    """探测本机可用的系统工具，前端据此灰掉不支持的功能。"""
    return {
        # systemctl 存在不等于 systemd 在运行（容器里通常为 PID 1 之外）
        "systemd": os.path.isdir("/run/systemd/system")
        and shell.available("systemctl")
        and shell.available("journalctl"),
        "dmesg": shell.available("dmesg"),
        "lsblk": shell.available("lsblk"),
        "du": shell.available("du"),
        "mount": shell.available("mount"),
        "smartctl": shell.available("smartctl"),
        "is_root": is_root(),
        "mode": config.mode,
        "internal": config.mode == MODE_INTERNAL,
    }


@router.post("/power", dependencies=[Depends(require_internal)])
async def power(body: PowerBody, request: Request):
    if body.confirm != "CONFIRM":
        raise HTTPException(400, "危险操作，需要确认参数 confirm=CONFIRM")
    if not os.path.isdir("/run/systemd/system") or not shell.available("systemctl"):
        raise HTTPException(400, "本机未运行 systemd，无法执行电源操作")
    mapping = {
        "reboot": (["systemctl", "reboot"], "系统正在重启"),
        "shutdown": (["systemctl", "poweroff"], "系统正在关机"),
        "cancel": (["systemctl", "cancel"], "已取消计划中的关机/重启"),
    }
    if body.action not in mapping:
        raise HTTPException(400, "不支持的操作")
    cmd, message = mapping[body.action]
    result = await shell.run(cmd, timeout=10)
    if not result.ok and body.action != "cancel":
        raise HTTPException(500, result.text or "执行失败")
    audit.record(AuditEvent(action="power", target=body.action, source="web",
                            ip=client_ip(request), ok=result.ok))
    return {"ok": True, "message": message}


@router.post("/self-update", dependencies=[Depends(require_internal)])
async def self_update(request: Request, body: SelfUpdateBody | None = None):
    """面板内一键升级。

    关键点：更新进程必须脱离本面板的进程组（setsid）——升级流程会重启面板，
    跟面板同组的进程会被一起带走，更新和其中的健康检查/回滚就都没了。
    更新过程（含失败原因）写入 panel.log，前端轮询 /healthz 观察版本变化。
    """
    update_cmd = [
        sys.executable, "-m", "app.main", "--update", "--app-dir", str(BASE_DIR),
    ]
    ref = ""
    if body and body.ref:
        ref = body.ref.strip()
        # 原样进 argv：以 - 开头会被更新器当成选项解析（参数注入），
        # 换行/空白/超长同样拒绝
        if not re.fullmatch(r"(?!-)[A-Za-z0-9._/\-]{1,100}", ref):
            raise HTTPException(400, "升级目标分支/标签名不合法")
        update_cmd += ["--update-ref", ref]

    log_path = BASE_DIR / "panel.log"
    log_fh = open(log_path, "ab")  # O_APPEND，多进程并发写安全
    try:
        subprocess.Popen(
            update_cmd,
            cwd=BASE_DIR,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=log_fh,
            start_new_session=True,
        )
    finally:
        log_fh.close()  # 子进程持有自己的 fd 副本，父进程随即关闭

    # 会改写代码并重启面板的高危动作，必须留审计（此前只有 power/file 类有记录）
    audit.record(AuditEvent(action="self_update", target=ref or "origin/main",
                            source="web", ip=client_ip(request)))
    return {
        "ok": True,
        "message": "升级已在后台启动：面板数秒内重启，登录态保持；"
                   "完成后版本号见 /healthz，失败自动回滚。详情见 panel.log。",
        "log": str(log_path),
    }
