"""指标库的健壮性：写入期间的查询、损坏文件、目录不可写。

这几条都是"错了不会崩，只会让历史曲线悄悄变空"的路径，
而历史曲线变空用户第一反应是"面板坏了"，排查成本很高。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from app.metrics_store import MetricsStore


def _snapshot(ts: int, cpu: float = 10.0) -> dict:
    return {
        "time": ts, "cpu": cpu,
        "mem": {"percent": 50.0}, "swap": {"percent": 0.0},
        "disk": {"percent": 40.0, "disk_read": 1.0, "disk_write": 2.0},
        "net": {"net_sent": 3.0, "net_recv": 4.0},
        "load": [0.5, 0.4, 0.3], "temps": [],
    }


def test_query_not_blocked_by_continuous_writes(tmp_path):
    """WAL + 独立只读连接的意义：写事务不能把历史曲线查询挡住。

    旧实现用同一个连接查询，写入持锁期间查询要排队；采样每 2 秒一次，
    前端每几秒拉一次曲线，于是曲线偶发"卡住不动"——很难复现、更难归因。
    """
    db = MetricsStore(tmp_path / "metrics.db")
    stop = threading.Event()
    written = []

    def writer():
        i = 0
        while not stop.is_set():
            db.append(_snapshot(int(time.time()) + i * 2, 10.0 + i % 5))
            written.append(1)
            i += 1
            time.sleep(0.002)

    thread = threading.Thread(target=writer, daemon=True)
    try:
        thread.start()
        started = time.monotonic()
        for _ in range(10):
            points = db._query_uncached("1h")   # 绕过缓存，直查
            assert isinstance(points, list)
        elapsed = time.monotonic() - started
        assert written, "写入线程应该已经写过数据"
        assert elapsed < 5.0, f"10 次查询耗时 {elapsed:.2f}s，说明被写锁挡住了"
    finally:
        stop.set()
        thread.join(timeout=5)
        db.close()


def test_corrupted_db_file_degrades_instead_of_raising(tmp_path):
    """库文件损坏（被截断/写了垃圾字节）时：查询回空、写入标记不可用，服务不受影响。"""
    path = tmp_path / "metrics.db"
    path.write_bytes(b"this is definitely not sqlite" * 100)

    db = MetricsStore(path)
    try:
        assert db._conn is None and not db.healthy, "坏库应立即标记不可用"
        assert db.query("1h") == [], "查询应回空（端点据此回落内存历史）"
        db.append(_snapshot(int(time.time())))   # 不应抛异常
    finally:
        db.close()


def test_truncated_db_after_open_does_not_raise(tmp_path):
    """运行中被外部截断（磁盘满/误删）也不能抛到请求里。"""
    db = MetricsStore(tmp_path / "metrics.db")
    try:
        db.append(_snapshot(int(time.time())))
        Path(db.path).write_bytes(b"")          # 模拟被截断成 0 字节
        points = db.query("1h")
        assert isinstance(points, list)
    finally:
        db.close()


def test_unopenable_path_marks_unhealthy(tmp_path):
    """库路径指向一个目录（配置写错）时：构造不抛、healthy=False，查询回空。

    注：不用 chmod 模拟只读目录——测试常以 root 运行，root 无视目录权限位。
    """
    broken = tmp_path / "not-a-file"
    broken.mkdir()
    db = MetricsStore(broken)
    try:
        assert not db.healthy
        assert db.query("1h") == []
    finally:
        db.close()
