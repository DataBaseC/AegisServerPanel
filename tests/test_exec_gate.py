"""命令执行闸门（2.1 迭代 A-2）：分级并发 + single-flight + 排队超时。

背景：全仓零并发限制时，5 个标签页打开存储页 = 5 个并发 ``du``，对 200 万
inode 的目录每个跑 30-60 秒，磁盘 I/O 被打满，``/healthz`` 跟着超时，
systemd 判定不健康 → 重启 → 更容易触发同样的风暴。

这里验证三件事：昂贵命令并发封顶、同 key 只跑一次、排队过久明确拒绝。
"""

from __future__ import annotations

import asyncio
import time

import psutil

from app import shell


def _find_pids() -> list[int]:
    """当前正在跑的 ``du -s /etc`` 子进程（用精确 cmdline 避免误匹配）。"""
    pids = []
    for proc in psutil.process_iter(["cmdline"]):
        try:
            if proc.info["cmdline"] == ["du", "-s", "/etc"]:
                pids.append(proc.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return pids


def test_heavy_commands_are_capped():
    """6 个并发 du，同时存活的不超过 HEAVY_LIMIT（2）。"""
    async def scenario():
        # 目标取 /etc 而不是 /usr：/usr 在 2 核 CI runner 上单个就能跑十几秒，
        # 6 个排队会撞上 QUEUE_TIMEOUT / 单项超时，测的是闸门而不是磁盘速度。
        tasks = [asyncio.create_task(shell.run(["du", "-s", "/etc"], timeout=20))
                 for _ in range(6)]
        peak = 0
        while not all(t.done() for t in tasks):
            peak = max(peak, len(_find_pids()))
            await asyncio.sleep(0.01)
        results = await asyncio.gather(*tasks)
        return peak, results

    peak, results = asyncio.run(scenario())
    assert peak <= shell.HEAVY_LIMIT, f"并发 du 峰值 {peak} 超过上限 {shell.HEAVY_LIMIT}"
    assert all(r.code == 0 for r in results), [r.err for r in results]


def test_single_flight_dedupes_same_key(tmp_path):
    """同一个 dedupe_key 的并发请求只执行一次。"""
    marker = tmp_path / "runs.txt"
    cmd = f"sh -c 'echo x >> {marker}'"

    async def scenario():
        return await asyncio.gather(*[
            shell.run(cmd, shell=True, dedupe_key="same-key") for _ in range(5)
        ])

    results = asyncio.run(scenario())
    assert all(r.code == 0 for r in results)
    assert marker.read_text(encoding="utf-8").count("x") == 1, "同 key 被执行了多次"


def test_different_keys_run_separately(tmp_path):
    marker = tmp_path / "runs.txt"
    cmd = f"sh -c 'echo x >> {marker}'"

    async def scenario():
        return await asyncio.gather(*[
            shell.run(cmd, shell=True, dedupe_key=f"key-{i}") for i in range(3)
        ])

    asyncio.run(scenario())
    assert marker.read_text(encoding="utf-8").count("x") == 3


def test_queue_timeout_returns_busy(monkeypatch):
    """昂贵命令排队超过上限 → 明确返回"系统繁忙"，不无声挂住请求。"""
    monkeypatch.setattr(shell, "HEAVY_BINARIES", shell.HEAVY_BINARIES | {"sleep"})
    monkeypatch.setattr(shell, "QUEUE_TIMEOUT", 0.05)
    monkeypatch.setattr(shell, "HEAVY_LIMIT", 1)
    gate = shell._Gate()
    monkeypatch.setattr(shell, "_gate", lambda: gate)

    async def scenario():
        first = asyncio.create_task(shell.run(["sleep", "0.6"], timeout=5))
        await asyncio.sleep(0.05)  # 确保第一个已经拿到闸门
        second = await shell.run(["sleep", "0.6"], timeout=5)
        await first
        return second

    second = asyncio.run(scenario())
    assert second.code == -1
    assert "系统繁忙" in second.err


def test_cheap_commands_are_not_queued(monkeypatch):
    """廉价命令走 8 个并发位，不会被昂贵命令的闸门挡住。"""
    monkeypatch.setattr(shell, "HEAVY_BINARIES", shell.HEAVY_BINARIES | {"sleep"})
    monkeypatch.setattr(shell, "QUEUE_TIMEOUT", 0.05)
    monkeypatch.setattr(shell, "HEAVY_LIMIT", 1)
    gate = shell._Gate()
    monkeypatch.setattr(shell, "_gate", lambda: gate)

    async def scenario():
        heavy = asyncio.create_task(shell.run(["sleep", "0.4"], timeout=5))
        await asyncio.sleep(0.05)
        started = time.monotonic()
        cheap = await shell.run(["true"], timeout=5)
        elapsed = time.monotonic() - started
        await heavy
        return cheap, elapsed

    cheap, elapsed = asyncio.run(scenario())
    assert cheap.code == 0
    assert elapsed < 0.4, f"廉价命令被昂贵命令挡住了（{elapsed:.2f}s）"
