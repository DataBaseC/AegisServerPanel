"""指标分层归档（2.1 迭代 A-3）：1m / 1h rollup + 分层保留。

为什么必须做：2 秒采样 × 365 天 ≈ 1570 万行、1-1.5GB。365d 查询原来对原始表
``GROUP BY``，实测量级十几秒，还会落临时表写盘。分层之后，30d 查 1 分钟表、
365d 查 1 小时表（约 1.7 万行），成本与数据量脱钩。

rollup 存「和 + 计数」而不是平均值：平均值无法跨桶二次聚合，而求和可以
（``SUM(cpu_sum)/SUM(n)`` 天然支持任意粗粒度）。温度单独用 ``n_temp`` 计数，
避免"没有温度"被平均成 0°C。
"""

from __future__ import annotations

import time

import pytest

from app.metrics_store import MetricsStore, RANGES, RETENTION


def _snapshot(ts: int, cpu: float, mem: float = 50.0, temp: float | None = None) -> dict:
    return {
        "time": ts, "cpu": cpu,
        "mem": {"percent": mem}, "swap": {"percent": 0.0},
        "disk": {"percent": 40.0, "disk_read": 1.0, "disk_write": 2.0},
        "net": {"net_sent": 3.0, "net_recv": 4.0},
        "load": [0.5, 0.4, 0.3],
        "temps": [{"current": temp}] if temp is not None else [],
    }


@pytest.fixture()
def store(tmp_path):
    db = MetricsStore(tmp_path / "metrics.db")
    yield db
    db.close()


def test_rollup_accumulates_sum_and_count(store):
    now = int(time.time())
    for cpu in (10.0, 20.0, 30.0):  # 同一分钟内的三条
        store.append(_snapshot(now, cpu))
    row = store._conn.execute(
        "SELECT cpu_sum, n FROM rollup_1m ORDER BY ts DESC LIMIT 1").fetchone()
    assert row is not None
    assert row[1] == 3, "同分钟的三条应累加进一个桶"
    assert abs(row[0] - 60.0) < 1e-6, "rollup 存的是和"


def test_30d_query_uses_rollup(store):
    now = int(time.time())
    for cpu in (10.0, 20.0, 30.0):
        store.append(_snapshot(now, cpu))
    points = store.query("30d")
    assert len(points) == 1
    assert abs(points[0]["cpu"] - 20.0) < 0.2, "应返回平均值（和/计数）"


def test_1h_query_uses_raw_samples(store):
    now = int(time.time())
    store.append(_snapshot(now, 42.0))
    points = store.query("1h")
    assert points and abs(points[0]["cpu"] - 42.0) < 0.1


def test_temp_without_samples_is_none_not_zero(store):
    now = int(time.time())
    store.append(_snapshot(now, 10.0, temp=None))
    for row in store.query("30d"):
        assert row["temp"] is None, "没有温度数据时应为 None，而不是 0°C"


def test_temp_average_uses_temp_counter(store):
    now = int(time.time())
    store.append(_snapshot(now, 10.0, temp=40.0))
    store.append(_snapshot(now + 1, 10.0, temp=60.0))
    store.append(_snapshot(now + 2, 10.0, temp=None))
    row = store.query("30d")[0]
    assert abs(row["temp"] - 50.0) < 0.2, "缺失样本不应把平均温度拉低"


def test_prune_keeps_layers_independently(store):
    now = int(time.time())
    old = now - RETENTION["samples"] - 86400          # 31 天前
    store.append(_snapshot(old, 5.0))
    store.append(_snapshot(now, 6.0))
    with store._lock:
        store.prune_locked(now)
    raw = store._conn.execute("SELECT COUNT(*) FROM samples WHERE ts < ?", (now - 86400,)).fetchone()[0]
    rollup = store._conn.execute("SELECT COUNT(*) FROM rollup_1m WHERE ts < ?", (now - 86400,)).fetchone()[0]
    assert raw == 0, "原始表应按 30 天保留"
    assert rollup >= 1, "1 分钟层应保留更久（400 天）"


def test_365d_uses_hourly_rollup(store):
    now = int(time.time())
    store.append(_snapshot(now, 12.0))
    assert RANGES["365d"][2] == "rollup_1h"
    points = store.query("365d")
    assert points and abs(points[0]["cpu"] - 12.0) < 0.2


def test_query_falls_back_when_rollup_empty(tmp_path):
    """升级平滑：只有旧 samples 数据时，30d 查询仍要有结果。"""
    store = MetricsStore(tmp_path / "legacy.db")
    try:
        now = int(time.time())
        store.append(_snapshot(now, 77.0))
        # 模拟"升级前只有 samples"：清空 rollup
        with store._lock:
            store._conn.execute("DELETE FROM rollup_1m")
            store._conn.commit()
        points = store.query("30d")
        assert points and abs(points[0]["cpu"] - 77.0) < 0.2
    finally:
        store.close()


def test_retention_covers_every_range_window():
    """保留期必须覆盖它服务的曲线窗口——否则曲线会"开头缺一截"。

    samples 服务 1h/1d（1d 窗口正好 1 天）；rollup_1m 服务 30d；rollup_1h 服务 365d。
    """
    assert RETENTION["samples"] >= RANGES["1d"][0], "samples 保留期短于 1d 窗口"
    assert RETENTION["rollup_1m"] >= RANGES["30d"][0], "rollup_1m 保留期短于 30d 窗口"
    assert RETENTION["rollup_1h"] >= RANGES["365d"][0], "rollup_1h 保留期短于 365d 窗口"
    # 分层递减（原始最短、汇总最长）——反过来就是配置写错了
    assert RETENTION["samples"] <= RETENTION["rollup_1m"] <= RETENTION["rollup_1h"]
