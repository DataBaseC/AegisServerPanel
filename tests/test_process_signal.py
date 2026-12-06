"""进程信号接口的边界（2.1 迭代 D）：这个端点能杀任意进程，边界必须被钉死。

- 信号名走白名单（不是拿用户输入拼命令/传 getattr）；
- PID 0 / 1 / 面板自身 / 父进程一律拒绝（杀自己等于自杀）；
- 不存在的 PID → 404；
- 公网模式 → 403（require_internal）。
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from app.config import MODE_INTERNAL, MODE_PUBLIC, config
from app.main import app
from app.routes import process_routes

PASSWORD = "test-password-123"


@pytest.fixture(scope="module")
def admin():
    client = TestClient(app)
    config.disable_totp()
    if not config.initialized:
        assert client.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 200
    config.set_mode(MODE_INTERNAL)
    if client.post("/api/auth/login", json={"password": PASSWORD}).status_code != 200:
        config.set_password(PASSWORD)
        config.set_mode(MODE_INTERNAL)
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
    return client


def test_signal_whitelist_rejects_arbitrary_input(admin):
    res = admin.post("/api/processes/999999/signal", json={"signal": "SIGKILL; rm -rf /"})
    assert res.status_code == 400
    assert "不支持的信号" in res.json()["detail"]


def test_panel_own_pid_cannot_be_killed(admin):
    for pid in (0, 1, os.getpid(), os.getppid()):
        res = admin.post(f"/api/processes/{pid}/signal", json={"signal": "kill"})
        assert res.status_code == 400, f"PID {pid} 应被拒绝：{res.text}"
        assert "面板自身" in res.json()["detail"]


def test_missing_process_is_404(admin):
    res = admin.post("/api/processes/999999/signal", json={"signal": "term"})
    assert res.status_code == 404


def test_public_mode_forbids_signal(admin):
    config.set_mode(MODE_PUBLIC)
    try:
        res = admin.post("/api/processes/999999/signal", json={"signal": "term"})
        assert res.status_code == 403
    finally:
        config.set_mode(MODE_INTERNAL)


def test_nice_also_guards_panel_pid(admin):
    res = admin.post(f"/api/processes/{os.getpid()}/nice", json={"nice": 5})
    assert res.status_code == 400
    assert "面板自身" in res.json()["detail"]


def test_signals_table_has_no_dangerous_defaults():
    """白名单里不该出现 SIGSEGV / SIGBUS 这类"制造崩溃"的信号。"""
    dangerous = {"SIGSEGV", "SIGBUS", "SIGFPE", "SIGILL"}
    assert not (set(process_routes.SIGNALS) & {d.lower().replace("sig", "") for d in dangerous})
