"""阈值告警的文案与去抖（2.1 迭代 F）。

告警是"发到手机上的东西"，文案错了比不发更糟：把已经高位运行 40 分钟的
指标写成"已持续 60 秒"，会让人误判紧急程度。
"""

from __future__ import annotations

import types

from app import alerts as alerts_mod
from app.alerts import AlertManager


class _FakeTime:
    t = 1_000_000.0

    @classmethod
    def time(cls) -> float:
        return cls.t


def _snapshot(cpu: float = 99.0) -> dict:
    return {"cpu": cpu, "mem": {"percent": 10.0}, "disk": {"percent": 10.0},
            "load": [1.0, 1.0, 1.0], "temps": []}


def _prefs(monkeypatch, **values):
    base = {"alerts.enabled": True, "alerts.for_seconds": 10,
            "alerts.silence_minutes": 1, "alerts.cpu_percent": 90,
            "alerts.mem_percent": 0, "alerts.disk_percent": 0,
            "alerts.temp_c": 0, "alerts.load1": 0}
    base.update(values)
    monkeypatch.setattr(alerts_mod.prefs, "get", lambda key, default=None: base.get(key, default))


def test_hold_seconds_must_elapse(monkeypatch):
    monkeypatch.setattr(alerts_mod, "time", _FakeTime)
    _prefs(monkeypatch)
    manager = AlertManager()
    _FakeTime.t = 1_000_000.0
    assert manager.evaluate(_snapshot()) == [], "刚超阈值不该立刻告警"
    _FakeTime.t += 10
    assert manager.evaluate(_snapshot()), "持续满 for_seconds 应告警"


def test_message_reports_actual_duration(monkeypatch):
    """静默期过后再触发时，要报真实持续时长（旧实现固定写 for_seconds）。"""
    monkeypatch.setattr(alerts_mod, "time", _FakeTime)
    _prefs(monkeypatch)
    manager = AlertManager()
    _FakeTime.t = 1_000_000.0
    manager.evaluate(_snapshot())            # 开始计时
    _FakeTime.t += 10
    first = manager.evaluate(_snapshot())
    assert first and "已持续 10 秒" in first[0], first

    _FakeTime.t += 300                       # 静默 60 秒已过，指标仍在高位
    second = manager.evaluate(_snapshot())
    assert second and "已持续 310 秒" in second[0], second


def test_silence_window_suppresses_repeats(monkeypatch):
    monkeypatch.setattr(alerts_mod, "time", _FakeTime)
    _prefs(monkeypatch, **{"alerts.silence_minutes": 5})
    manager = AlertManager()
    _FakeTime.t = 1_000_000.0
    manager.evaluate(_snapshot())
    _FakeTime.t += 10
    assert manager.evaluate(_snapshot()), "首次应告警"
    _FakeTime.t += 20
    assert manager.evaluate(_snapshot()) == [], "静默期内不该重复"


def test_recovery_resets_breach_timer(monkeypatch):
    monkeypatch.setattr(alerts_mod, "time", _FakeTime)
    _prefs(monkeypatch, **{"alerts.silence_minutes": 1})
    manager = AlertManager()
    _FakeTime.t = 1_000_000.0
    manager.evaluate(_snapshot())
    _FakeTime.t += 10
    assert manager.evaluate(_snapshot())
    manager.evaluate(_snapshot(cpu=10.0))     # 回落 → 计时清零
    _FakeTime.t += 60
    assert manager.evaluate(_snapshot(cpu=99.0)) == [], "重新超阈值后应重新累计 for_seconds"


def test_disabled_alerts_do_nothing(monkeypatch):
    monkeypatch.setattr(alerts_mod, "time", _FakeTime)
    _prefs(monkeypatch, **{"alerts.enabled": False})
    manager = AlertManager()
    _FakeTime.t = 1_000_000.0
    assert manager.evaluate(_snapshot()) == []
    _FakeTime.t += 100
    assert manager.evaluate(_snapshot()) == []
