"""自我看门狗（2.1 迭代 D）：进程活着但己经不干活时，要有人记账。

覆盖三类"healthz 仍绿"的故障：采集器停转、进程快照停转、事件循环卡顿。
"""

from __future__ import annotations


import pytest

from app import health
from app.audit import AuditEvent, audit
from app.snapshot import snapshots


@pytest.fixture(autouse=True)
def _clean():
    health._reset_alerts()
    yield
    health._reset_alerts()


@pytest.fixture()
def events(monkeypatch):
    captured: list[AuditEvent] = []
    monkeypatch.setattr(audit, "record", captured.append)
    return captured


def _stub_metrics(monkeypatch, age: float | None):
    monkeypatch.setattr(
        snapshots, "metrics",
        lambda: None if age is None else ({"cpu": 1.0}, age),
    )


def _stub_processes(monkeypatch, age: float | None):
    monkeypatch.setattr(
        snapshots, "processes",
        lambda: None if age is None else ([], age),
    )


def test_healthy_panel_reports_nothing(monkeypatch, events):
    _stub_metrics(monkeypatch, 1.0)
    _stub_processes(monkeypatch, 1.0)
    monkeypatch.setitem(health._lag, "max", 0.0)
    assert health.check_health() == []
    assert events == []


def test_stalled_metrics_is_reported_and_audited(monkeypatch, events):
    _stub_metrics(monkeypatch, 999.0)
    _stub_processes(monkeypatch, 1.0)
    monkeypatch.setitem(health._lag, "max", 0.0)

    problems = health.check_health()
    assert any("指标采集停滞" in p for p in problems)
    assert len(events) == 1
    assert events[0].action == "self_health"
    assert events[0].ok is False


def test_alert_cooldown_prevents_spam(monkeypatch, events):
    _stub_metrics(monkeypatch, 999.0)
    _stub_processes(monkeypatch, 1.0)
    monkeypatch.setitem(health._lag, "max", 0.0)

    health.check_health()
    health.check_health()
    health.check_health()
    assert len(events) == 1, "同类问题 10 分钟内只应记一条"


def test_missing_metrics_is_flagged(monkeypatch, events):
    _stub_metrics(monkeypatch, None)
    _stub_processes(monkeypatch, None)
    monkeypatch.setitem(health._lag, "max", 0.0)

    problems = health.check_health()
    assert any("尚未就绪" in p for p in problems)
    assert events[0].target == "metrics_missing"


def test_loop_lag_is_flagged(monkeypatch, events):
    _stub_metrics(monkeypatch, 1.0)
    _stub_processes(monkeypatch, 1.0)
    monkeypatch.setitem(health._lag, "max", 3.5)

    problems = health.check_health()
    assert any("事件循环卡顿" in p for p in problems)
    assert events[0].target == "loop_lag"


def test_alert_failure_never_raises(monkeypatch):
    """记账自己炸了也不能让看门狗把服务拖下水。"""
    _stub_metrics(monkeypatch, 999.0)
    _stub_processes(monkeypatch, 1.0)

    def boom(_event):
        raise RuntimeError("磁盘满")

    monkeypatch.setattr(audit, "record", boom)
    problems = health.check_health()  # 不应抛
    assert problems


def test_watchdog_loop_survives_check_errors(monkeypatch):
    """看门狗自己抛异常也必须继续下一轮——否则一次故障就永久静默失效。"""
    import asyncio
    import contextlib

    calls = {"n": 0}

    def boom():
        calls["n"] += 1
        raise RuntimeError("模拟巡检失败")

    monkeypatch.setattr(health, "check_health", boom)

    async def run():
        # 等到至少两轮再取消：固定 sleep 在负载高时可能只跑到一轮（全量跑时踩过）
        task = asyncio.create_task(health.watchdog(interval=0.005))
        for _ in range(200):          # 最多等 2 秒
            if calls["n"] >= 2:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert calls["n"] >= 2, f"异常后应继续巡检（实际 {calls['n']} 次）"
