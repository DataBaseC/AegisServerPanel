"""采集与查询分离（性能迭代 A）：读接口只读快照，绝不现场采集。

这条约束是性能地基的核心：一旦某个读接口偷偷跑一遍 psutil 或两轮 /proc，
"轮询越密 → 机器越忙、数据越乱"就会悄悄回来。所以这里用"把采集器打断"
的方式验证——如果端点还在现场采样，测试会失败。
"""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from app import metrics as metrics_mod
from app.auth import sessions
from app.config import MODE_INTERNAL, config
from app.main import app
from app.prefs import prefs
from app.snapshot import snapshots

PASSWORD = "test-password-123"


@pytest.fixture(scope="module", autouse=True)
def _isolated_config():
    snapshot = copy.deepcopy(config.data)
    yield
    config.data = snapshot
    config.save()
    prefs._invalidate()
    sessions.revoke_all()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:  # 进入上下文会触发 lifespan（含首轮采集预热）
        config.disable_totp()
        if not config.initialized:
            assert c.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 200
        config.set_mode(MODE_INTERNAL)
        if c.post("/api/auth/login", json={"password": PASSWORD}).status_code != 200:
            config.set_password(PASSWORD)
            config.set_mode(MODE_INTERNAL)
            assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        yield c


def test_lifespan_publishes_snapshot(client):
    """预热：服务开始接收请求时就该有快照（否则首屏 503）。"""
    assert snapshots.metrics() is not None
    assert snapshots.processes() is not None


def test_metrics_endpoint_does_not_sample(client, monkeypatch):
    """把采样器打断，端点仍应返回快照 —— 证明请求路径没有触发采集。"""
    def boom(*_args, **_kwargs):
        raise AssertionError("HTTP 请求触发了 metrics.sample（采集与查询没有分离）")

    monkeypatch.setattr(metrics_mod.metrics, "sample", boom)
    res = client.get("/api/system/metrics")
    assert res.status_code == 200, res.text
    body = res.json()
    assert "cpu" in body and "time" in body
    assert body["stale"] is False


def test_metrics_stale_flag(client, monkeypatch):
    """快照超过 3 个采样周期没更新 → stale=True（collector 卡住时前端要能看出来）。"""
    got = metrics_mod.metrics.latest()
    assert got is not None
    stale_snapshot = copy.deepcopy(got[0])
    stale_snapshot["time"] = stale_snapshot["time"] - 60  # 一分钟前
    monkeypatch.setattr(metrics_mod.metrics, "_latest", stale_snapshot)
    res = client.get("/api/system/metrics")
    assert res.status_code == 200
    body = res.json()
    assert body["stale"] is True
    # age 必须一起给出：前端顶栏要显示"数据延迟 Ns"，只说 stale 不知道该等多久
    assert body["age"] >= 55


def test_processes_without_snapshot_is_503_not_rescan(client):
    """没有快照时返回 503，而不是回退到"现场扫一遍"。"""
    saved = snapshots.processes()
    try:
        snapshots._processes = None
        res = client.get("/api/processes")
        assert res.status_code == 503, res.text
    finally:
        if saved is not None:
            snapshots.publish_processes(saved[0])


def test_processes_filter_sort_limit(client):
    rows = [
        {"pid": 1, "ppid": 0, "name": "alpha", "user": "root", "status": "sleeping",
         "cpu": 0.1, "mem": 0.2, "rss": 100, "vms": 200, "threads": 1, "nice": 0,
         "create_time": 1, "cmdline": "alpha --serve"},
        {"pid": 2, "ppid": 0, "name": "beta", "user": "www-data", "status": "running",
         "cpu": 9.5, "mem": 3.0, "rss": 900, "vms": 2000, "threads": 4, "nice": 0,
         "create_time": 2, "cmdline": "beta --worker"},
    ]
    snapshots.publish_processes(rows)

    body = client.get("/api/processes", params={"sort": "cpu", "limit": 1}).json()
    assert body["total"] == 2
    assert len(body["processes"]) == 1
    assert body["processes"][0]["pid"] == 2  # CPU 高的在前

    body = client.get("/api/processes", params={"q": "alpha"}).json()
    assert [r["pid"] for r in body["processes"]] == [1]

    body = client.get("/api/processes", params={"user": "www-data"}).json()
    assert [r["pid"] for r in body["processes"]] == [2]

    body = client.get("/api/processes", params={"sort": "pid"}).json()
    assert [r["pid"] for r in body["processes"]] == [1, 2]
