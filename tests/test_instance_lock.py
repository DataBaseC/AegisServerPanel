"""单实例锁（app/instance.py）：多 worker / 多实例必须被拒，同进程幂等。"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from app import instance


@pytest.fixture(autouse=True)
def _clean_handle():
    instance.release()
    yield
    instance.release()


def test_acquire_writes_pid_and_is_idempotent(tmp_path):
    lock = tmp_path / "serverpanel.lock"
    instance.acquire(str(lock))
    instance.acquire(str(lock))  # 同进程第二次：不抛、不重复拿锁
    assert lock.read_text().strip() == str(os.getpid())


def test_second_process_is_rejected(tmp_path):
    lock = tmp_path / "serverpanel.lock"
    instance.acquire(str(lock))
    root = Path(__file__).resolve().parents[1]
    code = (
        "import sys\n"
        "from app.instance import acquire\n"
        "try:\n"
        "    acquire(sys.argv[1])\n"
        "except RuntimeError as exc:\n"
        "    print(exc); raise SystemExit(3)\n"
        "print('acquired'); raise SystemExit(0)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(lock)],
        cwd=str(root),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert "已有另一个 ServerPanel 实例" in proc.stdout


def test_release_allows_next_owner(tmp_path):
    lock = tmp_path / "serverpanel.lock"
    instance.acquire(str(lock))
    instance.release()
    root = Path(__file__).resolve().parents[1]
    code = (
        "import sys\n"
        "from app.instance import acquire\n"
        "acquire(sys.argv[1]); print('acquired')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(lock)],
        cwd=str(root),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "acquired" in proc.stdout
