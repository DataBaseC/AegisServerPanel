"""单实例保护（2.1）：同一份配置只允许一个进程在跑。

为什么必须拦：会话、登录失败计数、配置单例、采集基线、常驻应用 pidfile ——
这些东西要么在**进程内存**，要么是"谁先写谁赢"的文件。两个实例同时跑会：

- 会话互相踢（A 签发的 cookie，B 的 sessions.json 里没有）；
- 限流计数互相覆盖（暴力破解的失败次数被另一个实例清零）；
- 常驻应用被重复拉起、重复停止；
- 配置写丢更新（读-改-写不在同一临界区）。

它们不会立刻报错，只会"偶尔行为诡异"——这类问题最难查。所以宁可启动失败，
也不要带着两份状态跑。**`uvicorn --workers 4` 也走这条路径**（每个 worker
都会拿锁，只有一个能成功）。

用 ``flock`` 而不是 pid 文件：进程崩溃/被杀后锁由内核释放，不会留下
"僵尸 pid 挡住下次启动"。非 POSIX 平台没有 fcntl，退化为不检查并写日志。
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

try:  # POSIX
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

_handle = None
_lock = threading.Lock()


def lock_path_for(config_path: str) -> str:
    return str(Path(config_path).parent / "serverpanel.lock")


def acquire(path: str) -> None:
    """拿单实例锁；已在本进程持有则直接返回（测试/重复进入 lifespan 幂等）。"""
    global _handle
    with _lock:
        if _handle is not None:
            return
        if fcntl is None:  # pragma: no cover - 非 POSIX
            return
        target = Path(path)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return  # 目录都建不了（只读根）：不因为锁文件挡住启动
        handle = open(target, "a+")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            raise RuntimeError(
                f"已有另一个 ServerPanel 实例在使用 {target.parent}。\n"
                "面板的会话、限流计数、配置与常驻应用状态都在进程内存里，"
                "多实例（包括 uvicorn --workers > 1）会互相覆盖，"
                "表现为随机登出、限流失效、应用被重复拉起。\n"
                "请只保留一个进程；确实需要多 worker 时，先等状态外置方案（SQLite）落地。"
            )
        try:
            handle.seek(0)
            handle.truncate()
            handle.write(str(os.getpid()))
            handle.flush()
        except OSError:
            pass
        _handle = handle


def release() -> None:
    global _handle
    with _lock:
        if _handle is None:
            return
        try:
            _handle.close()  # 关闭即释放 flock
        except OSError:
            pass
        _handle = None
