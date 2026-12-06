"""存活与自检（2.1 迭代 C-3）：把"面板现在健康吗"变成可读的数字。

面板最常见的长跑故障不是崩溃，而是**变慢到不可用**：事件循环被某个同步调用
卡住、fd 被终端/日志跟随吃光、子进程越积越多、指标库涨到几百 MB。这些都不会
让 ``/healthz`` 变红（进程还活着），但用户已经点不动了。

这里提供两组东西：

- ``lag_monitor()``：每秒钟测一次 ``sleep`` 的实际延迟，用指数衰减维护一个
  近似 1 分钟窗口的"最大卡顿"。事件循环一被阻塞，这个值立刻上去；
- ``report()``：一次性读出 fd / 线程 / 子进程 / RSS / 指标库与临时目录体积，
  给 ``/api/panel/selfcheck`` 与自诊断包用。

只做观测，不做修复——修复是各自的模块（闸门、保留策略、上限）负责的事。
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from pathlib import Path

_lag = {"last": 0.0, "max": 0.0}

logger = logging.getLogger("serverpanel.health")


async def lag_monitor(interval: float = 1.0) -> None:
    """采样事件循环卡顿。由 lifespan 启动，随服务一起取消。"""
    while True:
        started = time.monotonic()
        await asyncio.sleep(interval)
        lag = max(0.0, time.monotonic() - started - interval)
        _lag["last"] = lag
        # 近似 1 分钟窗口：新值取大，旧值慢衰减（比维护环形缓冲便宜）
        _lag["max"] = max(lag, _lag["max"] * 0.98)


def loop_lag() -> dict:
    return {"last_ms": round(_lag["last"] * 1000, 1),
            "max_ms": round(_lag["max"] * 1000, 1)}


def _dir_size(path: Path) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    continue
    except OSError:
        return 0
    return total


def report() -> dict:
    """当前进程与磁盘用量快照（低频调用，允许几百毫秒）。"""
    from .config import config
    from .utils import work_tmp_dir

    try:
        import psutil

        proc = psutil.Process()
        rss = proc.memory_info().rss
        children = len(proc.children(recursive=True))
    except Exception:  # psutil 在受限环境可能不可用：如实给 0，不拖垮自检
        rss = 0
        children = 0

    try:
        fds = len(os.listdir("/proc/self/fd"))
    except OSError:
        fds = -1  # 非 Linux / 受限环境

    db = Path(config.path).parent / "metrics.db"
    wal = db.with_name(db.name + "-wal")
    try:
        db_bytes = db.stat().st_size
    except OSError:
        db_bytes = 0
    try:
        wal_bytes = wal.stat().st_size
    except OSError:
        wal_bytes = 0

    return {
        "time": int(time.time()),
        "loop": loop_lag(),
        "process": {
            "pid": os.getpid(),
            "rss_mb": round(rss / (1024 ** 2), 1),
            "threads": threading.active_count(),
            "fds": fds,
            "children": children,
        },
        "storage": {
            "metrics_db_mb": round(db_bytes / (1024 ** 2), 1),
            "metrics_wal_mb": round(wal_bytes / (1024 ** 2), 1),
            "tmp_mb": round(_dir_size(Path(work_tmp_dir(config.path))) / (1024 ** 2), 1),
        },
    }


# ---------------------------------------------------------------- 自我看门狗

_ALERT_COOLDOWN = 600.0          # 同类问题 10 分钟内只记一条审计（防止刷屏）
_last_alert: dict[str, float] = {}


def _reset_alerts() -> None:
    """测试用：清空冷却表。"""
    _last_alert.clear()


def _alert(kind: str, summary: str, extra: dict | None = None, record: bool = True) -> None:
    if not record:
        return
    now = time.monotonic()
    if now - _last_alert.get(kind, -_ALERT_COOLDOWN * 10) < _ALERT_COOLDOWN:
        return
    _last_alert[kind] = now
    try:
        from .audit import AuditEvent, audit

        audit.record(AuditEvent(action="self_health", target=kind, summary=summary,
                                source="system", ok=False, extra=extra or {}))
    except Exception:  # 记账失败不能反过来影响服务
        logger.debug("写自检审计失败", exc_info=True)


def check_health(record: bool = True) -> list[str]:
    """跑一轮自检，返回问题描述列表（同时按冷却写审计）。

    覆盖的是"进程活着但已经不干活"的三类：采集器停转、进程快照停转、
    事件循环卡顿。它们的共同点是 ``/healthz`` 依然是绿的——只有看 age
    和 lag 才能发现。只看不修：修复是闸门/保留策略/采集器各自主管的。
    """
    from .prefs import prefs
    from .snapshot import snapshots

    problems: list[str] = []
    interval = 10 if prefs.get("power.save_mode") else 2

    got = snapshots.metrics()
    if got is None:
        problems.append("指标快照尚未就绪")
        _alert("metrics_missing", "指标采集从未产出快照（采集器可能没跑起来）", record=record)
    elif got[1] > max(30.0, interval * 10):
        age = got[1]
        problems.append(f"指标采集停滞 {age:.0f}s")
        _alert("metrics_stale", f"指标采集已停滞 {age:.0f} 秒", {"age": round(age, 1)}, record=record)

    got = snapshots.processes()
    if got is not None and got[1] > max(60.0, interval * 20):
        age = got[1]
        problems.append(f"进程快照停滞 {age:.0f}s")
        _alert("processes_stale", f"进程快照已停滞 {age:.0f} 秒", {"age": round(age, 1)}, record=record)

    if _lag["max"] > 2.0:
        problems.append(f"事件循环卡顿 {_lag['max'] * 1000:.0f}ms")
        _alert("loop_lag", f"事件循环最大卡顿 {_lag['max'] * 1000:.0f} 毫秒",
               {"lag_ms": round(_lag["max"] * 1000, 1)}, record=record)
    return problems


async def watchdog(interval: float = 60.0) -> None:
    """后台看门狗：定期跑 ``check_health``。自身异常绝不外溢。

    为什么需要它：面板的典型长跑故障是"变瞎"——采集线程死了，页面还在，
    只是数字冻结（前端顶栏现在会标 stale，但没人盯着屏幕时看不出来）。
    写进审计后，运维翻审计/接告警就能知道"面板自己出问题了"。
    """
    while True:
        await asyncio.sleep(interval)
        try:
            problems = check_health()
            if problems:
                logger.warning("面板自检发现问题：%s", "；".join(problems))
        except Exception:
            logger.exception("看门狗自身异常（已忽略，不影响服务）")
