"""存储危险操作的边界（2.1 迭代 D）：卸载/挂载能一键把系统弄坏。

判定规则（`_unmount_block_reason`）：
- 目标是关键路径本身，或关键路径在它**下面** → 拒绝（卸 /var 会连带 /var/log）；
- "/var/log 单独一块盘" 这类合法子挂载 → 放行。

挂载点是 /etc、/root、/boot、/proc、/sys、/dev → 拒绝：挂上去等于把系统
配置/凭据整个盖住，重启还可能起不来。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import MODE_INTERNAL, config
from app.main import app
from app.routes.storage_routes import _unmount_block_reason

PASSWORD = "test-password-123"


@pytest.fixture(scope="module")
def admin():
    client = TestClient(app)
    config.disable_totp()
    if not config.initialized:
        assert client.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 200
    config.set_mode(MODE_INTERNAL)
    if client.post("/api/auth/login", json={"password": PASSWORD}).status_code != 200:
        config.set_password(PASSWORD)
        config.set_mode(MODE_INTERNAL)
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
    return client


@pytest.mark.parametrize("path", ["/", "/var", "/usr", "/etc", "/boot", "/root", "/tmp"])
def test_critical_mounts_are_refused(path):
    assert _unmount_block_reason(path), f"{path} 应被拒绝"


@pytest.mark.parametrize("path", ["/var/log", "/usr/local", "/mnt/data", "/srv/app"])
def test_normal_submounts_are_allowed(path):
    """子挂载是合法运维（比如 /var/log 单独一块盘）。"""
    assert _unmount_block_reason(path) is None, f"{path} 不该被拒"


def test_unmount_endpoint_rejects_root(admin):
    res = admin.post("/api/storage/unmount", json={"path": "/"})
    assert res.status_code == 400
    assert "关键路径" in res.json()["detail"]


def test_mount_point_cannot_shadow_etc(admin):
    res = admin.post("/api/storage/mount",
                     json={"device": "/dev/sdb1", "mountpoint": "/etc/nginx"})
    assert res.status_code == 400
    assert "挂载点" in res.json()["detail"]
