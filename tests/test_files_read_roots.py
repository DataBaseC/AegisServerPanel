"""文件读根白名单（2.1 P0）：非 admin 只能读 ``files.read_roots`` 之内的路径。

修复前的缺口：写操作有 ``_authorize_write``（写根 + 固定禁区），读操作
（``/read``、``/download``、``/list``、``/search``、``/usage``、``/archive``、
``/extract`` 的源）**零约束**——operator 一句
``GET /api/files/read?path=/etc/shadow`` 就能把 root 文件带走，
而 RBAC 把"能把 root 文件带出去"明确划给了 admin（备份打包就是按这条划走的）。

本文件覆盖：

- 单密码模式回归：users 为空时读完全放行（不改变现网行为）；
- 多用户模式默认拒绝：read_roots 为空 → operator 读/列/下载/搜索/体积/打包全 403；
- 配置读根后：根内 200、根外 403（含 ``/tmp/x`` 与 ``/tmp/x-outside`` 的前缀边界）；
- 固定禁区：``.ssh`` 即使被配进读根，非 admin 也 403；
- admin 不受读根限制；
- 回收站只给 admin（里面可能是 root 文件的副本）；
- 解压的**源**也过读守卫（否则解到自己可写目录就完成越权读取）。
"""

from __future__ import annotations

import copy
import io
import tarfile

import pytest
from fastapi.testclient import TestClient

from app.auth import sessions
from app.config import MODE_INTERNAL, MODE_PUBLIC, ROLE_OPERATOR, config
from app.main import app
from app.prefs import prefs

PASSWORD = "test-password-123"
OPERATOR_PASSWORD = "operator-password-123"


# ---------------------------------------------------------------- 身份 / 隔离

def _identity(username: str, password: str) -> TestClient:
    client = TestClient(app)
    res = client.post("/api/auth/login",
                      json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return client


@pytest.fixture(scope="module", autouse=True)
def _isolated_config():
    snapshot = copy.deepcopy(config.data)
    yield
    config.data = snapshot
    config.save()
    prefs._invalidate()
    sessions.revoke_all()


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


@pytest.fixture(scope="module")
def multi_user(admin):
    """进入多用户模式并建好 operator（模块内只建一次）。"""
    config.set_mode(MODE_INTERNAL)
    if not any(u.get("username") == "bob" for u in config.users):
        config.create_user("bob", OPERATOR_PASSWORD, ROLE_OPERATOR)
    assert config.has_users is True
    return admin


@pytest.fixture()
def single_mode():
    """临时清空 users（回到单密码模式），用例结束还原。

    注意不要 revoke_all：旧会话在 has_users=False 时本来就被当作 admin，
    清空会话只会把同一模块里其它用例的登录态一起打掉（实测踩过）。
    """
    snapshot = [dict(u) for u in config.users]
    config.data["users"] = []
    config.save()
    prefs._invalidate()
    yield
    config.data["users"] = snapshot
    config.save()
    prefs._invalidate()


@pytest.fixture()
def internal_mode():
    config.set_mode(MODE_INTERNAL)
    yield
    config.set_mode(MODE_PUBLIC)


@pytest.fixture()
def read_roots():
    def apply(roots):
        prefs.update({"files.read_roots": roots})

    yield apply
    prefs.update({"files.read_roots": []})


@pytest.fixture()
def outside(tmp_path):
    """tmp_path 的兄弟目录：验证 ``/x`` 与 ``/x-outside`` 的前缀边界。"""
    path = tmp_path.parent / f"{tmp_path.name}-outside"
    path.mkdir(exist_ok=True)
    return path


# ---------------------------------------------------------------- 单密码回归

def test_single_password_mode_read_unrestricted(admin, single_mode, internal_mode):
    """users 为空时 RBAC 旁路：任意路径仍可读（不破坏既有部署）。"""
    assert config.has_users is False
    res = admin.get("/api/files/read", params={"path": "/etc/hostname"})
    assert res.status_code == 200, res.text
    assert "content" in res.json()


# ---------------------------------------------------------------- operator 读根

def test_operator_read_default_deny(multi_user, internal_mode, read_roots):
    """默认读根为空：operator 连列目录都拿不到。"""
    operator = _identity("bob", OPERATOR_PASSWORD)
    read_roots([])

    checks = [
        ("/api/files/read", {"path": "/etc/hostname"}),
        ("/api/files/list", {"path": "/etc"}),
        ("/api/files/stat", {"path": "/etc/hostname"}),
        ("/api/files/download", {"path": "/etc/hostname"}),
        ("/api/files/search", {"path": "/etc", "q": "host"}),
        ("/api/files/usage", {"path": "/etc"}),
    ]
    for url, params in checks:
        res = operator.get(url, params=params)
        assert res.status_code == 403, f"{url} 应被读根拦下：{res.status_code} {res.text}"
        assert "可读范围" in res.json()["detail"], res.text


def test_operator_read_roots_scope(multi_user, internal_mode, tmp_path, outside, read_roots):
    """配置读根后：根内放行、根外仍拒；admin 不受限。"""
    operator = _identity("bob", OPERATOR_PASSWORD)
    target = tmp_path / "inside.txt"
    target.write_text("ok", encoding="utf-8")
    (outside / "secret.txt").write_text("no", encoding="utf-8")

    read_roots([str(tmp_path)])

    assert operator.get("/api/files/read", params={"path": str(target)}).status_code == 200
    assert operator.get("/api/files/list", params={"path": str(tmp_path)}).status_code == 200
    assert operator.get("/api/files/usage",
                        params={"path": str(tmp_path)}).status_code == 200

    for path in (str(outside / "secret.txt"), str(outside)):
        for url in ("/api/files/read", "/api/files/list", "/api/files/download"):
            res = operator.get(url, params={"path": path})
            assert res.status_code == 403, f"{url} {path} 应被拒：{res.text}"
            assert "可读范围" in res.json()["detail"]

    # admin 不受读根限制（即使在 operator 被拒的路径上）
    res = multi_user.get("/api/files/read", params={"path": str(outside / "secret.txt")})
    assert res.status_code == 200, res.text


def test_storage_dirsize_follows_read_roots(multi_user, internal_mode, tmp_path, outside,
                                            read_roots):
    """/api/storage/dirsize 与文件页同一条读守卫（2.1 审计补齐的遗漏点）。

    修复前它只要求登录、且 path 默认 ``/``：operator 一句
    ``GET /api/storage/dirsize`` 就能让面板对全盘跑 du，并按体积/子项名回显。
    """
    operator = _identity("bob", OPERATOR_PASSWORD)
    read_roots([str(tmp_path)])

    inside = operator.get("/api/storage/dirsize", params={"path": str(tmp_path)})
    assert inside.status_code == 200, inside.text

    blocked = operator.get("/api/storage/dirsize", params={"path": str(outside)})
    assert blocked.status_code == 403, blocked.text
    assert "可读范围" in blocked.json()["detail"]

    # path 必填：不带参数不再退化成"扫 /"
    assert operator.get("/api/storage/dirsize").status_code == 422


def test_storage_dirsize_internal_only(multi_user, tmp_path, read_roots):
    """公网（只读）模式下目录分析不可用：它会触发一次 heavy du。"""
    operator = _identity("bob", OPERATOR_PASSWORD)
    read_roots([str(tmp_path)])
    config.set_mode(MODE_PUBLIC)
    try:
        res = operator.get("/api/storage/dirsize", params={"path": str(tmp_path)})
        assert res.status_code == 403, res.text
    finally:
        config.set_mode(MODE_INTERNAL)


def test_ssh_zone_denied_even_when_read_root_covers_it(multi_user, internal_mode, tmp_path,
                                                       read_roots):
    """`.ssh` 固定禁区：配进读根也读不到（非 admin）。"""
    operator = _identity("bob", OPERATOR_PASSWORD)
    ssh_dir = tmp_path / "home" / ".ssh"
    ssh_dir.mkdir(parents=True)
    (ssh_dir / "id_rsa").write_text("PRIVATE", encoding="utf-8")
    read_roots([str(tmp_path)])

    res = operator.get("/api/files/read", params={"path": str(ssh_dir / "id_rsa")})
    assert res.status_code == 403, res.text
    assert ".ssh" in res.json()["detail"]


def test_archive_follows_read_roots(multi_user, internal_mode, tmp_path, outside, read_roots):
    """批量打包 = 带走内容，必须与 /read 同一条链。"""
    operator = _identity("bob", OPERATOR_PASSWORD)
    secret = outside / "secret.txt"
    secret.write_text("no", encoding="utf-8")
    read_roots([str(tmp_path)])

    res = operator.post("/api/files/archive", json={"paths": [str(secret)]})
    assert res.status_code == 403, res.text
    assert "可读范围" in res.json()["detail"]


def test_extract_source_follows_read_roots(multi_user, internal_mode, tmp_path, outside,
                                           read_roots):
    """解压的**源**也过读守卫：否则解到自己可写目录就完成越权读取。"""
    operator = _identity("bob", OPERATOR_PASSWORD)
    # 源在 outside（operator 读不到），目标是 tmp_path（operator 可写）
    archive = outside / "secret.tar.gz"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = b"top-secret"
        info = tarfile.TarInfo("secret.txt")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    archive.write_bytes(buf.getvalue())

    read_roots([str(tmp_path)])
    prefs.update({"files.write_roots": [str(tmp_path)]})
    try:
        res = operator.post("/api/files/extract", json={"path": str(archive)})
        assert res.status_code == 403, res.text
        assert "可读范围" in res.json()["detail"]
        assert not (tmp_path / "secret").exists(), "被拒绝的解压不能落盘"
    finally:
        prefs.update({"files.write_roots": []})


def test_trash_list_admin_only(multi_user, internal_mode, read_roots):
    """回收站可能含 root 文件副本：非 admin 连列表都不给。"""
    operator = _identity("bob", OPERATOR_PASSWORD)
    read_roots(["/etc"])  # 读根开到很大也仍然不给回收站（根目录本身被 prefs 拒绝）
    res = operator.get("/api/files/trash")
    assert res.status_code == 403, res.text
    # 文案由能力矩阵生成（"运维账号不能执行：回收站…"），不再硬编码"仅限管理员"
    assert "回收站" in res.json()["detail"]
