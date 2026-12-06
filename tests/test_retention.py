"""保留策略（2.1 迭代 C-1）：每类增长的数据都要有上限与清理者。

这里只测"清理决策"本身（按天数、按总量、跳过链接、回收站配额），
不测调度——调度由 main._sampler 每 6 小时触发，属于集成路径。
"""

from __future__ import annotations

import os
import time

from app import retention
from app.trash import Trash


def _age(path, days: float) -> None:
    ts = time.time() - days * 86400
    os.utime(path, (ts, ts))


def test_sweep_by_age(tmp_path):
    old = tmp_path / "old.bin"
    old.write_bytes(b"x")
    _age(old, 3)
    fresh = tmp_path / "fresh.bin"
    fresh.write_bytes(b"y")

    report = retention._sweep(tmp_path, (), max_age_days=1)
    assert report["removed"] == 1
    assert not old.exists()
    assert fresh.exists(), "新鲜文件不应被误删"


def test_sweep_by_quota_oldest_first(tmp_path):
    files = []
    for i in range(5):
        p = tmp_path / f"audit-2026010{i}.jsonl"
        p.write_bytes(b"x" * 1000)
        _age(p, 5 - i)  # i 越大越新
        files.append(p)

    # 总量 5000 > 3000 → 删到 80%（2400）→ 删 3 个最旧的
    report = retention._sweep(tmp_path, ("audit-*.jsonl",), max_bytes=3000)
    assert report["removed"] == 3
    left = sorted(p.name for p in tmp_path.glob("audit-*.jsonl"))
    assert left == ["audit-20260103.jsonl", "audit-20260104.jsonl"]


def test_sweep_only_matches_patterns(tmp_path):
    (tmp_path / "keep.txt").write_bytes(b"x" * 1000)
    audit = tmp_path / "audit-1.jsonl"
    audit.write_bytes(b"x" * 5000)
    report = retention._sweep(tmp_path, ("audit-*.jsonl",), max_bytes=1000)
    assert report["removed"] == 1
    assert (tmp_path / "keep.txt").exists(), "非匹配文件不能删"


def test_sweep_skips_symlink(tmp_path):
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"x" * 1000)
    work = tmp_path / "work"
    work.mkdir()
    (work / "link.bin").symlink_to(outside)
    _age(outside, 5)

    retention._sweep(work, (), max_age_days=1)
    assert outside.exists(), "符号链接不能被跟随删除"


def test_trash_maintain_enforces_quota(tmp_path, monkeypatch):
    store = Trash(tmp_path / "trash")
    for i in range(3):
        src = tmp_path / f"f{i}.txt"
        src.write_bytes(b"x" * 1000)
        store.move(str(src), "test")

    from app.prefs import prefs
    monkeypatch.setattr(
        prefs, "get",
        lambda key, default=None: 1000 if key == "security.trash_max_bytes" else default,
    )
    report = store.maintain()
    assert report["removed"] >= 2, "超配额时应按最旧优先清理"
    assert report["bytes"] <= 1000


def test_report_shape(tmp_path, monkeypatch):
    """run() 的报告结构稳定（前端/诊断包会读这些 key）。"""
    monkeypatch.setenv("SERVERPANEL_TMP", str(tmp_path / "tmp"))
    report = retention.run()
    for key in ("audit", "trash", "tmp", "recordings"):
        assert key in report, f"report 缺少 {key}"
        assert isinstance(report[key], dict)
