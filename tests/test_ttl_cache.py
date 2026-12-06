"""TTL 缓存（2.1）：只读、无参取数的去重。

守住三件事：命中不重复取数、过期会重取、**失败不缓存**（否则一次瞬时故障
会让接口在缓存窗口里持续报错）。
"""

from __future__ import annotations

import asyncio

from app.cache import ttl_cache


def test_cache_hits_and_expires():
    calls = {"n": 0}

    @ttl_cache(0.05)
    async def load():
        calls["n"] += 1
        return {"n": calls["n"]}

    async def scenario():
        first = await load()
        second = await load()
        assert first is second, "窗口内应返回同一对象（不重复取数）"
        await asyncio.sleep(0.08)
        third = await load()
        assert third["n"] == 2, "过期后应重新取数"

    asyncio.run(scenario())
    assert calls["n"] == 2


def test_failure_is_not_cached():
    calls = {"n": 0}

    @ttl_cache(60)
    async def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return "ok"

    async def scenario():
        try:
            await flaky()
        except RuntimeError:
            pass
        assert await flaky() == "ok", "失败不能被缓存"
        assert calls["n"] == 2

    asyncio.run(scenario())


def test_invalidate():
    calls = {"n": 0}

    @ttl_cache(60)
    async def load():
        calls["n"] += 1
        return calls["n"]

    async def scenario():
        assert await load() == 1
        assert await load() == 1
        load.invalidate()
        assert await load() == 2

    asyncio.run(scenario())
