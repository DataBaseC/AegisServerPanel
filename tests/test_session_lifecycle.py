"""会话生命周期加固（2.1 S5）：绝对有效期 + 单账号并发上限。

修复前的两个口子：

- 只有滑动续期（``expires`` 每次请求续满），**从来没有检查 ``created``**：
  被盗 cookie 只要每 12 小时被用一次，就永久有效，禁用/改密之外的场景收不回来；
- 签发不设上限：同一个账号可以无限堆积会话令牌（脚本循环登录即可），
  ``sessions.json`` 只增不减，磁盘上的有效凭据面持续扩大。

单密码模式（``username`` 为空）不参与并发上限，保持"一个密码、多设备随便登"
的历史行为——这次只收紧多用户模式。
"""

from __future__ import annotations

import time

import pytest

from app.auth import sessions, token_digest
from app.prefs import prefs


@pytest.fixture()
def restore_prefs():
    before = {
        "session.absolute_ttl_hours": prefs.get("session.absolute_ttl_hours"),
        "session.max_per_user": prefs.get("session.max_per_user"),
    }
    yield
    prefs.update(before)


def test_fresh_session_is_valid():
    token = sessions.create("127.0.0.1", username="alice")
    try:
        assert sessions.validate(token, renew=False) is not None
    finally:
        sessions.revoke(token)


def test_absolute_ttl_revokes_even_with_sliding_renew(restore_prefs):
    """created 超过绝对上限 → 即使 expires 还有效，也必须作废。"""
    prefs.update({"session.absolute_ttl_hours": 1})
    token = sessions.create("127.0.0.1", username="alice")
    digest = token_digest(token)
    try:
        # 模拟"每 12 小时用一次、一直在续期"的老会话：created 在 2 小时前
        with sessions._lock:
            sessions._sessions[digest]["created"] = time.time() - 2 * 3600
            sessions._sessions[digest]["expires"] = time.time() + 3600
        assert sessions.validate(token, renew=False) is None, "绝对有效期没有生效"
        assert digest not in sessions._sessions, "过期会话应从存储中移除"
    finally:
        sessions.revoke(token)


def test_absolute_ttl_keeps_young_session(restore_prefs):
    prefs.update({"session.absolute_ttl_hours": 1})
    token = sessions.create("127.0.0.1", username="alice")
    try:
        assert sessions.validate(token, renew=False) is not None
    finally:
        sessions.revoke(token)


def test_max_sessions_per_user_kicks_oldest(restore_prefs):
    prefs.update({"session.max_per_user": 3})
    tokens = [sessions.create("127.0.0.1", username="carol") for _ in range(5)]
    try:
        alive = [t for t in tokens if sessions.validate(t, renew=False) is not None]
        assert len(alive) == 3, f"应只保留 3 个会话，实际 {len(alive)}"
        assert tokens[0] not in alive and tokens[1] not in alive, "最旧的会话应被踢掉"
        assert tokens[-1] in alive, "最新会话必须保留"
    finally:
        for token in tokens:
            sessions.revoke(token)


def test_session_cap_is_per_user(restore_prefs):
    prefs.update({"session.max_per_user": 2})
    alice = [sessions.create("127.0.0.1", username="alice") for _ in range(3)]
    bob = sessions.create("127.0.0.1", username="bob")
    try:
        assert sessions.validate(bob, renew=False) is not None, "其他账号的会话被误伤"
        assert sum(1 for t in alice if sessions.validate(t, renew=False) is not None) == 2
    finally:
        for token in alice + [bob]:
            sessions.revoke(token)


def test_anonymous_sessions_are_not_capped(restore_prefs):
    """单密码模式（没有用户名）保持多设备登录，不参与并发上限。"""
    prefs.update({"session.max_per_user": 2})
    tokens = [sessions.create("127.0.0.1") for _ in range(4)]
    try:
        assert all(sessions.validate(t, renew=False) is not None for t in tokens)
    finally:
        for token in tokens:
            sessions.revoke(token)
