"""慢请求日志（2.1 迭代 D）：access_log 关掉后，"面板变慢"要还能定位到端点。

- 超过阈值的请求记一条 warning（方法 + 路径 + 耗时）；
- 正常请求零日志（不能因为可观测性把日志盘写爆）；
- 探活路径排除（监控每几秒一次，卡了也不该刷屏）。
"""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_slow_request_is_logged(client, caplog, monkeypatch):
    monkeypatch.setattr(main_mod, "SLOW_REQUEST_SECONDS", 0.0)
    with caplog.at_level(logging.WARNING, logger="serverpanel"):
        client.get("/api/system/version")
    messages = [r.getMessage() for r in caplog.records]
    assert any("慢请求" in m and "/api/system/version" in m for m in messages), messages


def test_fast_request_is_silent(client, caplog):
    with caplog.at_level(logging.WARNING, logger="serverpanel"):
        client.get("/api/system/version")
    assert not [r for r in caplog.records if "慢请求" in r.getMessage()]


def test_healthcheck_never_logged(client, caplog, monkeypatch):
    monkeypatch.setattr(main_mod, "SLOW_REQUEST_SECONDS", 0.0)
    with caplog.at_level(logging.WARNING, logger="serverpanel"):
        client.get("/healthz")
    assert not [r for r in caplog.records if "慢请求" in r.getMessage()]
