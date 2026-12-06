"""采集与查询分离（性能迭代 A）：后台 collector 是唯一写入者，HTTP 只读。

为什么要有这一层：原来 ``/api/system/metrics`` 自己跑一遍全量 ``psutil``，
还把结果 append 进 ``history``、更新速率基线——而同一个进程里已经有一个
2 秒周期的后台采样器。后果有两层：

1. **成本叠加**：5 个标签页 × 2 秒 = 每秒 2.5 次全量采样（真机 20-60ms，
   PRoot 上百毫秒），全是重复劳动；
2. **数据失真**：速率基线被 HTTP 采样重置成"几十毫秒的窗口"，曲线出现 0 或
   翻倍；``history`` 的 120 点窗口被请求挤占，变成"最近 40 次真实采样"。

读接口现在只做两件事：取快照、判新鲜度。快照超过 3 个采样周期没更新时
（collector 崩了或事件循环卡住），响应里带 ``stale: true``，由前端显示
"数据可能过期"——而不是让页面空着，也不是让每个请求都去补一次采集。

参考 Netdata 的 collector/daemon 分离：**查询永远不触发采集**。
"""

from __future__ import annotations

import threading
import time


class Snapshot:
    """内存快照总线：一个写者（后台 collector），多个读者（HTTP）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._metrics: dict | None = None
        self._metrics_at = 0.0
        self._processes: list[dict] | None = None
        self._processes_at = 0.0

    # ---- 写 ----
    def publish_metrics(self, data: dict) -> None:
        with self._lock:
            self._metrics = data
            self._metrics_at = time.time()

    def publish_processes(self, rows: list[dict]) -> None:
        with self._lock:
            self._processes = rows
            self._processes_at = time.time()

    # ---- 读 ----
    def metrics(self) -> tuple[dict, float] | None:
        """返回 ``(快照, 距今秒数)``；从未采集过时返回 None。"""
        with self._lock:
            if self._metrics is None:
                return None
            return self._metrics, max(0.0, time.time() - self._metrics_at)

    def processes(self) -> tuple[list[dict], float] | None:
        with self._lock:
            if self._processes is None:
                return None
            return self._processes, max(0.0, time.time() - self._processes_at)

    def reset(self) -> None:
        """测试与"重开采集器"用：清空快照。"""
        with self._lock:
            self._metrics = None
            self._metrics_at = 0.0
            self._processes = None
            self._processes_at = 0.0


snapshots = Snapshot()


def stale(age: float, interval: float) -> bool:
    """超过 3 个采样周期没更新就算过期（容忍偶发的一两次迟到）。"""
    return age > max(6.0, interval * 3)


def ready_payload(snapshot: dict, interval: float, age: float) -> dict:
    """把快照包装成响应体：补运行期字段，且**不修改缓存的快照本身**。"""
    payload = dict(snapshot)
    payload["stale"] = stale(age, interval)
    payload["age"] = round(age, 1)
    return payload
