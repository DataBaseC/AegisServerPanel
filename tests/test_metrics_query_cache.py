"""历史查询缓存与 single-flight（2.1 迭代 E）。

实测背景（90MB 库：7 天原始 30 万行 + 400 天 1 分钟 rollup 57 万行 + 2 年 1 小时表）：

    1h    361 点   2.8 ms
    1d   1441 点  37-47 ms
    30d   721 点   ~37 ms
    365d  366 点   7.7 ms
    8 并发同查 30d：单次 37ms → 最慢 705ms（各自扫 4.3 万行）

多标签页同时切范围是完全正常的用法，所以要有缓存 + 同一范围的并发只算一次。
"""

from __future__ import annotations

import threading
import time

import pytest

from app.metrics_store import MetricsStore


@pytest.fixture()
def store(tmp_path):
    db = MetricsStore(tmp_path / "metrics.db")
    now = int(time.time())
    for i in range(5):
        db.append({
            "time": now - i * 10, "cpu": 10.0 + i,
            "mem": {"percent": 50.0}, "swap": {"percent": 0.0},
            "disk": {"percent": 40.0, "disk_read": 1.0, "disk_write": 2.0},
            "net": {"net_sent": 3.0, "net_recv": 4.0},
            "load": [0.5, 0.4, 0.3], "temps": [],
        })
    yield db
    db.close()


def test_second_query_hits_cache(store):
    calls = []
    real = store._query_uncached
    store._query_uncached = lambda key: (calls.append(key), real(key))[1]

    first = store.query("1h")
    second = store.query("1h")
    assert first == second
    assert calls == ["1h"], "TTL 内第二次查询不应再扫表"


def test_expired_cache_is_recomputed(store):
    store.query("1h")
    # 把缓存时间戳推到 TTL 之外（1h 的 TTL 是 5 秒）
    stamp, points = store._cache["1h"]
    store._cache["1h"] = (stamp - 60, points)
    calls = []
    real = store._query_uncached
    store._query_uncached = lambda key: (calls.append(key), real(key))[1]
    store.query("1h")
    assert calls == ["1h"]


def test_concurrent_queries_run_once(store):
    """8 个线程同时要同一范围：只允许一次真实聚合（single-flight）。"""
    calls = []
    real = store._query_uncached
    barrier = threading.Barrier(8)

    def slow(key):
        calls.append(key)
        time.sleep(0.08)  # 保证 8 个线程全部进来后才算完
        return real(key)

    store._query_uncached = slow
    results, errors = [], []

    def worker():
        try:
            barrier.wait(timeout=5)
            results.append(store.query("30d"))
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not errors
    assert len(results) == 8
    assert all(r == results[0] for r in results), "所有并发请求应拿到同一份结果"
    assert len(calls) == 1, f"应只算一次，实际 {len(calls)} 次"


def test_empty_result_is_not_cached(tmp_path):
    """空库结果不缓存：采集器写入第一条数据后前端必须立刻看到，而不是等 TTL。"""
    db = MetricsStore(tmp_path / "empty.db")
    try:
        calls = []
        real = db._query_uncached
        db._query_uncached = lambda key: (calls.append(key), real(key))[1]
        assert db.query("1h") == []
        assert db.query("1h") == []
        assert calls == ["1h", "1h"]
    finally:
        db.close()


def test_close_clears_cache(store):
    store.query("1h")
    assert store._cache
    store.close()
    assert store._cache == {}, "关闭后缓存必须作废"


def test_unknown_range_falls_back_to_1h_and_shares_cache(store):
    """非法 period 归一到 1h——缓存键也必须归一，否则 N 个非法值就是 N 份缓存。"""
    store.query("bogus")
    assert list(store._cache) == ["1h"]


@pytest.mark.parametrize("dirname", ["a#b", "a?b", "中文 空格"])
def test_query_works_when_db_path_contains_uri_special_chars(tmp_path, dirname):
    """库路径带 ``#``/``?``/空格时查询仍要能读到数据（2.1 迭代 E）。

    原来手拼 ``file:{path}?mode=ro``：SQLite 按 URI 解析，``#``/``?`` 会被当
    分隔符截断，实际打开的是另一个文件 → 查不到表 → 回落成"无数据"，
    历史曲线永久空白且不报错。改用 ``Path.as_uri()`` 做百分号编码。
    """
    folder = tmp_path / dirname
    folder.mkdir()
    db = MetricsStore(folder / "metrics.db")
    try:
        now = int(time.time())
        db.append({
            "time": now, "cpu": 55.0,
            "mem": {"percent": 50.0}, "swap": {"percent": 0.0},
            "disk": {"percent": 40.0, "disk_read": 1.0, "disk_write": 2.0},
            "net": {"net_sent": 3.0, "net_recv": 4.0},
            "load": [0.5, 0.4, 0.3], "temps": [],
        })
        points = db.query("1h")
        assert points, "路径含 URI 特殊字符时查询不应静默返回空"
        assert abs(points[0]["cpu"] - 55.0) < 0.1
    finally:
        db.close()

