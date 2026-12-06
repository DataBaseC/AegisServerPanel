"""临时目录选址（2.1）：tempfile 必须落在数据盘，而不是可能是 tmpfs 的 /tmp。

理由不是洁癖：Starlette 解析 multipart 时会把 >1MB 的上传落到 ``tempfile``，
容器 / 云镜像的 ``/tmp`` 常是内存盘——一次 2GB 上传会先在内存里落一份，
把整机打到 OOM，而被杀的正是面板自己。
"""

from __future__ import annotations

import os
import tempfile
import time

from app.utils import ensure_workdir, work_tmp_dir


def test_work_tmp_dir_env_override(tmp_path, monkeypatch):
    target = tmp_path / "custom"
    monkeypatch.setenv("SERVERPANEL_TMP", str(target))
    assert work_tmp_dir(str(tmp_path / "config.json")) == str(target)


def test_ensure_workdir_moves_and_cleans(tmp_path, monkeypatch):
    target = tmp_path / "tmp"
    monkeypatch.setenv("SERVERPANEL_TMP", str(target))
    old = tempfile.tempdir
    try:
        got = ensure_workdir(str(tmp_path / "config.json"))
        assert got == str(target)
        assert tempfile.gettempdir() == str(target), "tempfile 没有切到数据盘"
        assert target.is_dir()
        assert oct(target.stat().st_mode & 0o777) == "0o700", "临时目录权限过宽"

        # 残留：超过 24 小时的（上次进程被 kill 留下的 spool）应被清掉
        stale = target / "stale.part"
        stale.write_bytes(b"x")
        os.utime(stale, (time.time() - 25 * 3600, time.time() - 25 * 3600))
        fresh = target / "fresh.part"
        fresh.write_bytes(b"y")

        ensure_workdir(str(tmp_path / "config.json"))
        assert not stale.exists(), "过期残留没有清理"
        assert fresh.exists(), "新鲜文件不应被误删"
    finally:
        tempfile.tempdir = old


def test_ensure_workdir_survives_unwritable_path(tmp_path, monkeypatch):
    """建不出目录时保持系统默认，不抛异常（不能因为临时目录拒绝启动）。"""
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")  # 同名文件，makedirs 必失败
    monkeypatch.setenv("SERVERPANEL_TMP", str(blocker / "tmp"))
    old = tempfile.tempdir
    try:
        got = ensure_workdir(str(tmp_path / "config.json"))
        assert got  # 返回一个可用的目录，而不是抛异常
    finally:
        tempfile.tempdir = old
