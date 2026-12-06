"""前端核心模块的行为测试（2.1 迭代 B）。

项目没有前端测试框架（也不打算为此引入 npm），所以用 node 直跑自带断言的
脚本，再用 pytest 包装——失败会带着 node 的 stdout/stderr 一起报出来。

覆盖：
- ``live.js``：轮询总线的退避 / 单飞 / 清理 / 后台零请求；
- ``api.js``：401、断网横幅阈值、超时文案、确认令牌；
- ``table.js``：键控渲染复用 <tr>、增删、空态、事件委托、表头排序。

没有 node 的环境跳过（CI 已用 node 做语法检查，说明 node 是既有前置）。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
ROOT = Path(__file__).resolve().parent.parent
JS_TESTS = ("live", "api", "table")
JS_FILES = ("static/app.js", "static/core/live.js", "static/core/api.js",
            "static/core/table.js", "static/sw.js")


@pytest.mark.skipif(NODE is None, reason="需要 node（CI 已安装）")
@pytest.mark.parametrize("name", JS_TESTS)
def test_js_behaviour(name):
    script = ROOT / "tests" / "js" / f"{name}.test.js"
    result = subprocess.run([NODE, str(script)], cwd=str(ROOT),
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "all assertions passed" in result.stdout


@pytest.mark.skipif(NODE is None, reason="需要 node")
@pytest.mark.parametrize("name", JS_FILES)
def test_frontend_syntax(name):
    """所有前端脚本都必须能通过语法检查（CI 同款）。"""
    result = subprocess.run([NODE, "--check", str(ROOT / name)],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, f"{name}: {result.stderr}"
