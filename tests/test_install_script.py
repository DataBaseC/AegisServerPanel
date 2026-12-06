"""安装脚本的可用性（2.1 迭代 E）。

首次安装最容易卡在两处：下载依赖时屏幕上几分钟没输出（像卡死）、
失败后没有下一步。这里用静态断言把这两条锁住，并用 ``bash -n`` 保证语法。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ["install.sh", "run.sh"]


@pytest.mark.parametrize("name", SCRIPTS)
def test_shell_syntax(name):
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("没有 bash")
    result = subprocess.run([bash, "-n", str(ROOT / name)],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name", SCRIPTS)
def test_dependency_install_is_not_silent(name):
    """``pip install --quiet`` 会让首次安装几分钟无输出，看起来像卡死。"""
    text = (ROOT / name).read_text("utf-8")
    install_lines = [line for line in text.splitlines()
                     if "pip" in line and "install" in line and "upgrade pip" not in line]
    assert install_lines, f"{name} 里没找到依赖安装命令"
    for line in install_lines:
        # 允许 PIP_ARGS 里带 -r；不允许 install 行本身带 --quiet
        assert "--quiet" not in line.split("#")[0] or "PIP_ARGS=(" in line, \
            f"{name} 的依赖安装仍在使用 --quiet：{line.strip()}"


@pytest.mark.parametrize("name", SCRIPTS)
def test_install_failure_prints_next_steps(name):
    """失败分支必须给"换镜像 / 用 wheels 离线包"这类可执行提示。"""
    text = (ROOT / name).read_text("utf-8")
    assert "依赖安装失败" in text, f"{name} 没有安装失败分支"
    assert "tsinghua" in text or "镜像" in text, f"{name} 的失败提示没说怎么办"
