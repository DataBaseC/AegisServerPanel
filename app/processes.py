"""进程表采集（2.1 从 ``routes/process_routes.py`` 抽出）。

抽出来的原因：同一个进程表既要给「进程」页用，也要给后台快照用。原来只有
路由内部的两轮 ``process_iter``，于是**每个请求**都重扫一遍 ``/proc``——
前端 5-6 秒轮询一次，5 个标签页就是 5 倍开销；在 PRoot/Android 上单次要秒级。

现在由后台 collector 周期调用 :func:`collect_process_rows` 写快照，
HTTP 只做「过滤 + 排序 + 截断」这类纯内存操作（同样的语义，零系统调用）。

注意：CPU 百分比用 ``proc.cpu_percent(interval=None)``，它需要上一次调用的
基线。后台每个采样周期都扫一遍，基线自然连续；**不要**改成"每次请求扫一遍"，
那样基线会被请求节奏打乱，读数忽高忽低。
"""

from __future__ import annotations

import psutil


def process_row(proc: psutil.Process) -> dict:
    """把一个进程读成前端需要的行（字段与 2.0 保持一致）。"""
    with proc.oneshot():
        mem = proc.memory_info()
        try:
            create_time = int(proc.create_time())
        except (psutil.Error, OSError):
            create_time = 0
        return {
            "pid": proc.pid,
            "ppid": proc.ppid(),
            "name": proc.name(),
            "user": proc.username(),
            "status": proc.status(),
            "cpu": round(proc.cpu_percent(interval=None), 1),
            "mem": round(proc.memory_percent(), 2),
            "rss": mem.rss,
            "vms": mem.vms,
            "threads": proc.num_threads(),
            "nice": proc.nice(),
            "create_time": create_time,
            "cmdline": " ".join(proc.cmdline()) or proc.name(),
        }


def collect_process_rows() -> list[dict]:
    """全表两轮扫描：第一轮建立 CPU 基线，第二轮逐进程取字段。

    两轮都是 ``/proc`` 访问，**只能在后台线程里跑**（``asyncio.to_thread``），
    绝不能在事件循环上直接调用。
    """
    for proc in psutil.process_iter():
        try:
            proc.cpu_percent(interval=None)
        except (psutil.Error, OSError):
            continue

    rows: list[dict] = []
    for proc in psutil.process_iter():
        try:
            rows.append(process_row(proc))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return rows
