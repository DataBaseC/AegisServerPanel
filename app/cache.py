"""只读取数的小型 TTL 缓存（2.1 性能迭代）。

针对的是一类具体浪费：**前端每几秒轮询、数据本身变化很慢，但取数要 fork
子进程或遍历 /proc**。

- 服务列表：每次请求 `systemctl list-units` + `list-unit-files` 两个进程；
  5 秒轮询 = 每分钟二十多次 fork，只为拿一份几秒内不会变的清单；
- 应用与端口：每次请求遍历一遍 `/proc/net/tcp*` 并反查进程 fd。

这些接口的共同点是"无参或参数固定"，缓存的是**取数结果**（不是连接、不是句柄），
过期自然重取、失败不缓存（下次立即重试）。过滤/排序仍由端点每次做，
所以搜索框与状态筛选不会受缓存影响。

只用于只读数据。任何会被调用方修改的返回值都不应该进这里——缓存对象按约定只读。
"""

from __future__ import annotations

import functools
import threading
import time
from typing import Any, Callable


def ttl_cache(seconds: float) -> Callable:
    """给 async 取数函数加 TTL 缓存（按参数不区分，只用于无参/固定参函数）。"""

    def decorator(fn: Callable) -> Callable:
        state: dict[str, Any] = {"at": 0.0, "value": None}
        lock = threading.Lock()

        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            now = time.monotonic()
            with lock:
                if state["value"] is not None and now - state["at"] < seconds:
                    return state["value"]
            value = await fn(*args, **kwargs)
            with lock:
                state["at"] = time.monotonic()
                state["value"] = value
            return value

        def invalidate() -> None:
            with lock:
                state["at"] = 0.0
                state["value"] = None

        wrapper.invalidate = invalidate  # type: ignore[attr-defined]
        return wrapper

    return decorator
