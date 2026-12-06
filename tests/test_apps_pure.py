"""常驻应用的纯逻辑：接管校验（_command_matches）与重启判定（_should_restart）。

这两处都是"错了不会报错、只会行为诡异"的地方：
- 接管校验过宽 → 把别人的进程认成自己的，stop/kill 打错目标；
- 重启判定算错 → 崩溃循环里无限重启，或该重启的不重启。
"""

from __future__ import annotations

import time
from collections import deque

from app.apps import ManagedRuntime, Supervisor


def _sup() -> Supervisor:
    """只测纯判定：绕过 __init__（它会建目录、绑注册表）。"""
    return Supervisor.__new__(Supervisor)


def _app(command: str) -> dict:
    return {"command": command}


# ---------------------------------------------------------------- 接管校验

def test_exact_command_matches():
    assert Supervisor._command_matches(_app("python app.py"),
                                       ["python", "app.py", "--port", "8000"])


def test_absolute_path_form_matches_by_boundary():
    assert Supervisor._command_matches(_app("python app.py"),
                                       ["/bin/sh", "-c", "python app.py --port 8000"])


def test_short_command_does_not_match_substring():
    """2.1 审计的回归点：'sh' 不该命中 'bash'、'python' 不该命中 'python3.12'。"""
    assert not Supervisor._command_matches(_app("sh"), ["bash", "-c", "echo hi"])
    assert not Supervisor._command_matches(_app("python"), ["python3.12", "app.py"])
    assert not Supervisor._command_matches(_app("py"), ["python", "app.py"])


def test_boundary_requires_word_edges():
    assert Supervisor._command_matches(_app("node server.js"), ["node", "server.js"])
    assert not Supervisor._command_matches(_app("server"), ["node", "server.js"])
    assert Supervisor._command_matches(_app("server"), ["node", "server", "--x"])


def test_empty_inputs_never_match():
    assert not Supervisor._command_matches(_app(""), ["python"])
    assert not Supervisor._command_matches(_app("python"), [])


def test_whitespace_normalized_on_both_sides():
    """2.1 迭代 E：命令里多打的空格/制表符不能让接管失败（失败会拉起第二份）。"""
    assert Supervisor._command_matches(_app("python3  app.py"),
                                       ["python3", "app.py"])
    assert Supervisor._command_matches(_app("python3\tapp.py"),
                                       ["python3", "app.py"])
    # argv 一侧也要归一化（元素内可能有多余空白）
    assert Supervisor._command_matches(_app("python app.py"),
                                       ["python", "  app.py  "])
    # 只有空白字符的命令不算命令
    assert not Supervisor._command_matches(_app("   "), ["python"])


# ---------------------------------------------------------------- 重启判定

def _runtime(stable_seconds: float = 0.0) -> ManagedRuntime:
    runtime = ManagedRuntime(app_id="x")
    runtime.started_at = time.time() - stable_seconds
    return runtime


def test_restart_policy_never():
    runtime = _runtime()
    assert not _sup()._should_restart(runtime, {"restart": "never"}, 1)


def test_on_failure_ignores_clean_exit():
    runtime = _runtime()
    assert not _sup()._should_restart(runtime, {"restart": "on-failure"}, 0)
    assert _sup()._should_restart(runtime, {"restart": "on-failure"}, 1)


def test_always_restarts_on_clean_exit():
    runtime = _runtime()
    assert _sup()._should_restart(runtime, {"restart": "always"}, 0)


def test_crash_loop_hits_limit():
    runtime = _runtime()
    now = time.time()
    runtime.fails = deque([now - 10, now - 8, now - 6], maxlen=100)
    app = {"restart": "always", "max_restarts": 3}
    assert not _sup()._should_restart(runtime, app, 1)

    app2 = {"restart": "always", "max_restarts": 4}
    assert _sup()._should_restart(runtime, app2, 1)


def test_old_failures_outside_window_do_not_count():
    """跑几天崩一次不该被历史计数判成崩溃循环。"""
    runtime = _runtime()
    runtime.fails = deque([time.time() - 3600, time.time() - 1800], maxlen=100)
    assert _sup()._should_restart(runtime, {"restart": "always", "max_restarts": 1}, 1)


def test_stable_run_clears_failures():
    runtime = _runtime(stable_seconds=10_000)  # 远超 FAIL_WINDOW/2
    runtime.fails = deque([time.time() - 5], maxlen=100)
    assert _sup()._should_restart(runtime, {"restart": "always", "max_restarts": 1}, 1)
    assert len(runtime.fails) == 0
