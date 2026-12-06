"""Day-1 加固补丁的回归测试（2.1）。

覆盖三条止血改动，任何一条回退都应让本文件变红：

1. ``shell.run`` 在任务被**取消**时也要整组回收子进程——修复前只有超时分支
   调 ``_kill_tree``，于是面板升级/关停/外层 wait_for 到期时，``du -x /``、
   ``find /`` 这类独立会话的子进程会变成孤儿继续吃 I/O；
2. ``/api/storage/overview`` 的 psutil 调用下线程池，并跳过网络挂载点的容量
   探测——修复前挂死的 NFS/CIFS 会让 statfs 卡在不可中断睡眠，整个事件循环
   （WS 终端、指标轮询、/healthz）一起冻住；
3. ``/api/files/upload`` 有单文件体积上限，超限立即中断且不留半成品——修复前
   它是唯一没有体积限制的落盘入口，一次请求就能写满根分区。
"""

from __future__ import annotations

import asyncio
import copy
import os
import time
import types

import psutil
import pytest
from fastapi.testclient import TestClient

from app import shell
from app.auth import sessions
from app.config import MODE_INTERNAL, config
from app.main import app
from app.prefs import prefs

PASSWORD = "test-password-123"
BIG_NAME = "sleep"  # 用于识别被测子进程的命令名


# ---------------------------------------------------------------- 隔离

@pytest.fixture(scope="module", autouse=True)
def _isolated_config():
    """本文件会改模式与 prefs：模块结束整体还原，不污染其它测试。"""
    snapshot = copy.deepcopy(config.data)
    yield
    config.data = snapshot
    config.save()
    prefs._invalidate()
    sessions.revoke_all()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        config.disable_totp()
        if not config.initialized:
            assert c.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 200
        config.set_mode(MODE_INTERNAL)
        if c.post("/api/auth/login", json={"password": PASSWORD}).status_code != 200:
            config.set_password(PASSWORD)
            config.set_mode(MODE_INTERNAL)
            assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        yield c


# ---------------------------------------------------------------- 1. 取消回收

def _sleep_procs(seconds: str) -> list[psutil.Process]:
    found = []
    for proc in psutil.process_iter(["cmdline"]):
        try:
            if proc.info["cmdline"] == [BIG_NAME, seconds]:
                found.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return found


def test_run_cancelled_reaps_process_tree():
    """取消 ``shell.run`` 后，子进程（整组）必须消失。"""
    if os.name != "posix":  # 进程组语义仅 POSIX
        pytest.skip("进程组回收只在 POSIX 有意义")
    arg = str(120 + os.getpid() % 30)  # 唯一参数，避免与其它 sleep 混淆

    async def scenario() -> None:
        task = asyncio.create_task(shell.run([BIG_NAME, arg], timeout=60))
        for _ in range(60):
            await asyncio.sleep(0.05)
            if _sleep_procs(arg):
                break
        assert _sleep_procs(arg), "被测子进程没有启动"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    time.sleep(0.3)  # 给内核回收进程组一点时间
    assert not _sleep_procs(arg), "取消后子进程仍在运行（孤儿进程泄漏）"


# ---------------------------------------------------------------- 2. 存储概览

def test_storage_overview_skips_network_mounts(client, monkeypatch):
    """网络挂载点不做 statfs；其余分区照常返回。"""
    local = types.SimpleNamespace(device="/dev/sda1", mountpoint="/",
                                  fstype="ext4", opts="rw,relatime")
    remote = types.SimpleNamespace(device="srv:/export", mountpoint="/mnt/nfs",
                                   fstype="nfs4", opts="rw")
    monkeypatch.setattr(psutil, "disk_partitions", lambda all=False: [local, remote])

    def fake_usage(mountpoint):
        assert mountpoint != "/mnt/nfs", "网络挂载点不应被 statfs（会阻塞事件循环）"
        return types.SimpleNamespace(total=1000, used=400, free=600, percent=40.0)

    monkeypatch.setattr(psutil, "disk_usage", fake_usage)

    res = client.get("/api/storage/overview")
    assert res.status_code == 200, res.text
    body = res.json()
    by_mount = {p["mountpoint"]: p for p in body["partitions"]}
    assert by_mount["/"]["total"] == 1000
    assert by_mount["/mnt/nfs"]["total"] is None
    assert any("网络文件系统" in note for note in body["degraded"])


# ---------------------------------------------------------------- 3. 上传上限

def test_upload_rejects_oversize_without_partial_file(client, tmp_path):
    """超过上限的单个文件被拒，目录里不留半成品。"""
    limit = 1024 ** 2  # prefs 允许的最小值 1MiB
    prefs.update({"files.upload_max_bytes": limit})
    try:
        payload = b"x" * (limit + 4096)
        res = client.post(
            "/api/files/upload",
            data={"path": str(tmp_path), "overwrite": "true"},
            files=[("files", ("big.bin", payload, "application/octet-stream"))],
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["ok"] is False
        assert body["saved"] == []
        assert "上限" in body["failed"][0]["error"]
        assert list(tmp_path.iterdir()) == [], "超限文件留下了半成品"

        # 限内的文件仍能正常上传（上限不是把功能关掉）
        small = b"y" * 1024
        res = client.post(
            "/api/files/upload",
            data={"path": str(tmp_path), "overwrite": "true"},
            files=[("files", ("small.bin", small, "application/octet-stream"))],
        )
        assert res.status_code == 200, res.text
        assert res.json()["ok"] is True
        assert (tmp_path / "small.bin").read_bytes() == small
    finally:
        prefs.update({"files.upload_max_bytes": 1024 ** 3})


def test_upload_limit_pref_is_visible():
    """上限是声明式 prefs 项（可在设置里调），不是写死的常量。"""
    assert prefs.get("files.upload_max_bytes") == 1024 ** 3
    assert any(f["key"] == "files.upload_max_bytes" for f in prefs.describe())
