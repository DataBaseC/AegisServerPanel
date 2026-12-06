"""``/api/system/history`` 两个分支的返回契约（2.1 迭代 E）。

前端只读 ``points``，但脚本/自动化会按 ``source`` 分支取字段。
原来内存回落分支没有 ``range``、``interval`` 还硬编码 2 秒（低功耗模式
采样是 10 秒）——字段集合不一致，按 sqlite 分支写的人会拿到 undefined。
"""

from __future__ import annotations

import asyncio

from app import metrics_store
from app.routes import system_routes

SQLITE_KEYS = {"points", "interval", "source", "range"}


def _call(period: str) -> dict:
    return asyncio.run(system_routes.history(period))


def test_sqlite_branch_contract(monkeypatch):
    monkeypatch.setattr(metrics_store.store, "query",
                        lambda period: [{"time": 1, "cpu": 1.0, "mem": 2.0}])
    out = _call("30d")
    assert out["source"] == "sqlite"
    assert set(out) == SQLITE_KEYS
    assert out["interval"] == 3600 and out["range"] == "30d"


def test_memory_fallback_has_identical_fields(monkeypatch):
    monkeypatch.setattr(metrics_store.store, "query", lambda period: [])
    out = _call("1d")
    assert out["source"] == "memory"
    assert set(out) == SQLITE_KEYS, f"内存分支字段与 sqlite 分支不一致：{sorted(out)}"
    assert out["range"] == "1d"
    assert out["interval"] in (2, 10)


def test_memory_interval_follows_low_power_mode(monkeypatch):
    """低功耗模式下内存历史是 10 秒一个点，interval 必须跟着变。"""
    from app.prefs import prefs

    monkeypatch.setattr(metrics_store.store, "query", lambda period: [])
    monkeypatch.setattr(prefs, "get", lambda key, default=None: key == "power.save_mode")
    out = _call("1h")
    assert out["interval"] == 10


def test_unknown_period_normalizes_to_1h(monkeypatch):
    monkeypatch.setattr(metrics_store.store, "query", lambda period: [])
    out = _call("42d")
    assert out["range"] == "1h"


def test_frontend_window_constants_match_backend_ranges():
    """前端的 HIST_WINDOW_SECONDS 必须与后端 RANGES 的窗口一致（2.1 迭代 F）。

    前端用这张表判断"数据覆盖是否不足"（提示"仅 3 天数据"）。后端改了窗口
    （例如把 30d 变 90d）而前端没跟，提示就会撒谎——跨语言常量只能靠测试锁。
    """
    import re
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "static" / "app.js").read_text("utf-8")
    block = re.search(r"const HIST_WINDOW_SECONDS = \{(.*?)\};", src, re.S)
    assert block, "没找到 HIST_WINDOW_SECONDS"
    front: dict[str, int] = {}
    for key, expr in re.findall(r"'([\w]+)':\s*([0-9* ]+)", block.group(1)):
        assert re.fullmatch(r"[0-9* ]+", expr), expr
        front[key] = int(eval(expr, {"__builtins__": {}}, {}))  # 只含数字与 *，安全
    back = {key: window for key, (window, _bucket, _src) in metrics_store.RANGES.items()}
    assert front == back, f"前端 {front} 与后端 {back} 的窗口不一致"
