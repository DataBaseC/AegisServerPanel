"""禁用 / 删除账号必须真正收回权限（2.1 P1）。

修复前有两条"收不回来"的路：

1. ``auth_routes._password_ok`` 在多用户模式下会回退到顶层 ``password_hash``。
   admin 被禁用或删除后 ``_login_user`` 返回 None，于是回退到顶层哈希——而
   顶层哈希正是 ``set_password`` 写下的同一份密码，用 ``username=admin`` +
   原密码照样能登录成 admin。结果：凭据一旦泄露，禁用/删号只是装饰。
2. ``auth.resolve_role`` 对 ``username=admin`` 保留无条件救援。users 里 admin
   记录消失（被删除、或被外部工具重写）时，旧 cookie 仍然是 admin。

两条都收口到"用户记录是唯一凭据/角色来源"，救援改走本机 CLI。
"""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.auth import sessions
from app.config import MODE_INTERNAL, MODE_PUBLIC, ROLE_ADMIN, config
from app.main import app
from app.prefs import prefs

PASSWORD = "test-password-123"
BOSS_PASSWORD = "boss-password-123"


@pytest.fixture(scope="module", autouse=True)
def _isolated_config():
    snapshot = copy.deepcopy(config.data)
    yield
    config.data = snapshot
    config.save()
    prefs._invalidate()
    sessions.revoke_all()


@pytest.fixture()
def env():
    """单密码 → 建第二个 admin → 拿到内置 admin 记录；每个用例从干净状态开始。"""
    config.disable_totp()
    if not config.initialized:
        config.set_password(PASSWORD)
    config.data["users"] = []
    config.save()
    config.set_mode(MODE_INTERNAL)
    sessions.revoke_all()
    config.create_user("boss", BOSS_PASSWORD, ROLE_ADMIN)  # 触发 admin 记录迁移
    admin_rec = config.find_user("admin")
    assert admin_rec is not None and admin_rec["role"] == ROLE_ADMIN
    yield admin_rec
    config.set_mode(MODE_PUBLIC)
    sessions.revoke_all()


def test_disabled_admin_cannot_login_with_legacy_password(env):
    """禁用 admin 后，用 username=admin + 原密码必须登录失败。"""
    config.update_user(env["id"], {"disabled": True})
    client = TestClient(app)
    res = client.post("/api/auth/login", json={"username": "admin", "password": PASSWORD})
    assert res.status_code in (401, 403), f"禁用后的 admin 仍能登录：{res.text}"

    # 另一个管理员仍能登录（没有把面板锁死）
    res = client.post("/api/auth/login", json={"username": "boss", "password": BOSS_PASSWORD})
    assert res.status_code == 200, res.text


def test_deleted_admin_session_is_revoked(env):
    """删除 admin 记录后，已签发的旧会话必须失效。"""
    client = TestClient(app)
    assert client.post("/api/auth/login",
                       json={"username": "admin", "password": PASSWORD}).status_code == 200
    assert client.get("/api/panel/users").status_code == 200

    config.delete_user(env["id"])

    res = client.get("/api/panel/users")
    assert res.status_code in (401, 403), f"已删除账号的会话仍可用：{res.text}"

    # 显式确认底层判定：users 里没有记录 → 没有角色
    assert auth.resolve_role({"username": "admin", "role": ROLE_ADMIN}) is None


def test_single_password_login_regression(env):
    """users 为空时（单密码模式）原登录方式完全不变。"""
    config.update_user(env["id"], {"disabled": True})  # 先让记录处于禁用态
    config.data["users"] = []
    config.save()
    sessions.revoke_all()

    client = TestClient(app)
    res = client.post("/api/auth/login", json={"password": PASSWORD})
    assert res.status_code == 200, res.text
    assert config.has_users is False
