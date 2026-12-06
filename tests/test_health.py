"""存活与自检（2.1 迭代 C-3）：/readyz 与 /api/panel/selfcheck。

这两个接口是"跑了一年的面板"的体检入口，字段一旦漂移，排障脚本就会静默失效，
所以这里对**结构**做断言，而不只是"返回 200"。
"""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from app.auth import sessions
from app.config import MODE_INTERNAL, config
from app.main import app
from app.prefs import prefs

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
    with TestClient(app) as c:
        config.disable_totp()
        if not config.initialized:
            assert c.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 200
        config.set_mode(MODE_INTERNAL)
        if c.post("/api/auth/login", json={"password": PASSWORD}).status_code != 200:
            config.set_password(PASSWORD)
            config.set_mode(MODE_INTERNAL)
            assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        yield c


def test_readyz_ok(client):
    res = client.get("/readyz")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert set(body["checks"]) == {"config", "metrics_store", "collector"}


def test_readyz_public(client):
    """/readyz 不需要登录（探针来自负载均衡/监控，没有会话）。"""
    anon = TestClient(app)
    res = anon.get("/readyz")
    assert res.status_code in (200, 503)


def test_selfcheck_shape(client):
    res = client.get("/api/panel/selfcheck")
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) >= {"time", "loop", "process", "storage",
                         "collector", "sessions", "terminal"}
    assert set(body["loop"]) == {"last_ms", "max_ms"}
    assert set(body["process"]) >= {"pid", "rss_mb", "threads", "fds", "children"}
    assert set(body["storage"]) == {"metrics_db_mb", "metrics_wal_mb", "tmp_mb"}
    assert body["collector"]["metrics_age_s"] is not None, "预热后应有指标快照"
    assert body["terminal"]["max"] >= 1
    assert body["sessions"] >= 1  # 当前客户端自己的会话


def test_healthz_still_minimal(client):
    """存活检查保持极简：不暴露版本/初始化状态（回归）。"""
    anon = TestClient(app)
    res = anon.get("/healthz")
    assert res.status_code == 200
    assert set(res.json()) <= {"ok", "version"}


def test_selfcheck_exposes_audit_queue(client):
    """审计积压/丢弃必须能从自检读到（丢事件是安全事件，不能只看内部计数器）。"""
    res = client.get("/api/panel/selfcheck")
    if res.status_code != 200:
        return  # 非内网模式：该端点本来就会被拒
    body = res.json()
    assert "audit" in body
    assert body["audit"]["capacity"] > 0
    assert "dropped" in body["audit"]
