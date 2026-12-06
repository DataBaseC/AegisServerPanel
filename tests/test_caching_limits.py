"""轮询接口的缓存与长连接上限（2.1 性能/可靠性迭代）。

两件事：

1. 服务列表每次请求会 fork 两个 systemctl——缓存命中时不应该再 fork；
2. 日志跟随每个连接一个 ``tail -F``，必须有上限，且名额要能归还。
"""

from __future__ import annotations

import asyncio

from app import shell
from app.routes import log_routes, service_routes


def test_services_cache_avoids_respawn(monkeypatch):
    calls = {"n": 0}

    async def fake_run(cmd, **kwargs):
        calls["n"] += 1
        if "list-units" in cmd:
            return shell.Result(0, "a.service loaded active running 服务 A\n", "")
        return shell.Result(0, "a.service enabled\n", "")

    monkeypatch.setattr(service_routes.shell, "run", fake_run)
    service_routes._load_services.invalidate()

    first = asyncio.run(service_routes._load_services())
    second = asyncio.run(service_routes._load_services())

    assert first and second, "应解析出服务"
    assert calls["n"] == 2, f"两次调用只应 fork 两个命令（实际 {calls['n']}）"
    assert first is second, "缓存命中应返回同一对象"


def test_services_filter_still_works(monkeypatch):
    """缓存的是原始清单，过滤必须在端点里做（搜索框不能失效）。"""

    async def fake_run(cmd, **kwargs):
        if "list-units" in cmd:
            return shell.Result(0, "a.service loaded active running 甲\n"
                                   "b.service loaded inactive dead 乙\n", "")
        return shell.Result(0, "", "")

    monkeypatch.setattr(service_routes.shell, "run", fake_run)
    monkeypatch.setattr(service_routes, "_require_systemd", lambda: None)
    service_routes._load_services.invalidate()

    body = asyncio.run(service_routes.list_services(q="甲", state="all"))
    assert body["total"] == 1 and body["services"][0]["unit"] == "a.service"

    body = asyncio.run(service_routes.list_services(state="running"))
    assert body["total"] == 1


def test_log_stream_slots_are_bounded_and_returned():
    log_routes._active_streams = 0
    acquired = 0
    try:
        for _ in range(log_routes.MAX_LOG_STREAMS):
            assert log_routes._acquire_stream()
            acquired += 1
        assert not log_routes._acquire_stream(), "超过上限后应拒绝"
        for _ in range(acquired):
            log_routes._release_stream()
        acquired = 0
        assert log_routes._acquire_stream(), "归还后应能再次获取"
        acquired = 1
    finally:
        for _ in range(acquired):
            log_routes._release_stream()
        log_routes._active_streams = 0


def test_terminal_slots_are_bounded():
    from app.routes import terminal_routes

    terminal_routes._active_terminals = 0
    try:
        for _ in range(terminal_routes.MAX_TERMINALS):
            assert terminal_routes._acquire_terminal()
        assert not terminal_routes._acquire_terminal()
        for _ in range(terminal_routes.MAX_TERMINALS):
            terminal_routes._release_terminal()
        assert terminal_routes._acquire_terminal()
        terminal_routes._release_terminal()
        assert terminal_routes.terminal_stats()["active"] == 0
    finally:
        terminal_routes._active_terminals = 0


def test_dmesg_cached_between_polls(monkeypatch):
    """dmesg 全量输出一次约 180ms，3 秒轮询不该每次都重新 fork。"""
    calls = {"n": 0}
    raw = "\n".join(f"line {i}" for i in range(1000))

    async def fake_run(cmd, **kwargs):
        calls["n"] += 1
        return shell.Result(0, raw, "")

    monkeypatch.setattr(log_routes.shell, "run", fake_run)
    monkeypatch.setattr(log_routes.shell, "available", lambda name: True)
    log_routes._dmesg_raw.invalidate()

    first = asyncio.run(log_routes.dmesg(lines=10))
    second = asyncio.run(log_routes.dmesg(lines=50))

    assert calls["n"] == 1, f"两次请求应只跑一次 dmesg（实际 {calls['n']}）"
    assert first["lines"] == [f"line {i}" for i in range(990, 1000)]
    assert second["lines"][-1] == "line 999" and len(second["lines"]) == 50
    log_routes._dmesg_raw.invalidate()
