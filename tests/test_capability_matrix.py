"""能力矩阵的覆盖与等价性测试（2.1 M1）。

两件事必须同时成立，否则矩阵就是"看起来整洁但没人用"的文档：

1. **覆盖**：每个真实端点都能在 ``app/capabilities.py`` 找到声明。新增端点忘
   登记时，这里变红——这是"四处各自表态、漏一处即裸奔"的结构性修复。
2. **等价**：矩阵推导出的角色判定与运行时 ``auth.rbac_denial`` 完全一致。
   运行时暂未切到矩阵（M2 再切），所以用对照测试保证两者不漂移；一旦有人
   只改一边，测试立刻发现。
"""

from __future__ import annotations

import pytest

from app import capabilities
from app.auth import rbac_denial
from app.capabilities import ADMIN, OPERATOR, VIEWER, denial, resolve, uncovered, walk_app_routes
from app.main import app


def _routes() -> list[tuple[str, str]]:
    return sorted(set(walk_app_routes(app.routes)))


def test_routes_are_discovered():
    """自检本身要能看见端点（防止 walk 返回空列表导致"永远通过"）。"""
    routes = _routes()
    assert len(routes) >= 150, f"只发现 {len(routes)} 个端点，walk_app_routes 可能没展开 include_router"


def test_every_route_has_declaration():
    missing = uncovered(app)
    assert missing == [], "以下端点没有能力声明，请补 app/capabilities.py：\n" + "\n".join(missing)


def test_matrix_matches_runtime_rbac():
    """运行时入口与矩阵一致（rbac_denial 已改为查矩阵，这里防止被改回去）。"""
    diffs = []
    for method, path in _routes():
        declared = resolve(method, path)
        if declared is not None and declared.mode == capabilities.PUBLIC:
            continue
        for role in (VIEWER, OPERATOR):
            runtime = bool(rbac_denial(method, path, role))
            matrix = bool(denial(method, path, role))
            if runtime != matrix:
                diffs.append(f"{method} {path} [{role}] 运行时={runtime} 矩阵={matrix}")
    assert not diffs, "rbac_denial 与能力矩阵不一致：\n" + "\n".join(diffs)


# 2.0 的旧口径（viewer 白名单 / operator 黑名单）逐条固化：矩阵迁移后行为必须不变。
# 这些是"迁移等价性"的黄金清单——比"再跑一遍旧实现"更持久，因为旧代码已删。
LEGACY_OPERATOR_DENIED = [
    ("GET", "/api/panel/users"), ("POST", "/api/panel/users"),
    ("GET", "/api/panel/config/export"),
    # 2.1 迭代 D 有意收紧：诊断包含配置全貌（已脱敏但仍有用户名/地址/读根/白名单），
    # operator 的职责是"能干活、带不走东西"
    ("GET", "/api/panel/diagnostics"), ("POST", "/api/panel/config/import"),
    ("GET", "/api/panel/prefs"), ("PUT", "/api/panel/prefs"),
    ("GET", "/api/panel/listen"), ("GET", "/api/panel/timezone"),
    ("GET", "/api/panel/sessions"), ("POST", "/api/panel/audit/export"),
    ("POST", "/api/panel/logs/trim"), ("GET", "/api/agent/tokens"),
    ("POST", "/api/system/power"), ("POST", "/api/system/self-update"),
    ("GET", "/api/terminal/info"), ("POST", "/api/terminal/exec"),
    ("POST", "/api/panel/maintenance/cron"), ("GET", "/api/panel/maintenance/updates"),
    ("GET", "/api/panel/recordings"), ("GET", "/api/panel/recordings/x"),
    ("DELETE", "/api/panel/infra/docker/containers/x"),
    ("POST", "/api/panel/infra/firewall/allow"),
    ("POST", "/api/panel/infra/proxy/reload"),
    ("POST", "/api/panel/apps"), ("DELETE", "/api/panel/apps/x"),
    ("POST", "/api/panel/apps/x/start"), ("DELETE", "/api/panel/apps/x/logs"),
    ("POST", "/api/panel/market/m/install"),
    ("POST", "/api/panel/infra/ssh/keys"),
    ("POST", "/api/panel/boot/cron"),
    ("POST", "/api/panel/maintenance/backups"),
    ("GET", "/api/files/trash"), ("POST", "/api/storage/mount"),
]

LEGACY_OPERATOR_ALLOWED = [
    ("GET", "/api/files/read"), ("GET", "/api/files/list"),
    ("GET", "/api/panel/apps"), ("GET", "/api/panel/apps/x"),
    ("GET", "/api/panel/apps/x/logs"),
    ("GET", "/api/panel/audit"),
    ("POST", "/api/services/nginx/action"),
    ("POST", "/api/processes/1/signal"), ("POST", "/api/processes/1/nice"),
    ("POST", "/api/panel/tasks/t/run"),
    ("GET", "/api/panel/infra/docker/containers"),
    ("POST", "/api/panel/infra/net/tool"),
    ("GET", "/api/docs"),
]

LEGACY_VIEWER_READ = [
    ("GET", "/api/system/metrics"), ("GET", "/api/processes"),
    ("GET", "/api/processes/1"), ("GET", "/api/services"),
    ("GET", "/api/logs/journal"), ("GET", "/api/apps"),
    ("GET", "/api/storage/overview"), ("GET", "/api/snippets"),
    ("GET", "/api/panel/market"),
]

LEGACY_VIEWER_DENIED = [
    ("GET", "/api/files/read"), ("GET", "/api/files/list"),
    ("GET", "/api/panel/users"), ("GET", "/api/panel/config/export"),
    ("GET", "/api/panel/audit"), ("GET", "/api/terminal/info"),
    ("GET", "/api/panel/recordings"), ("POST", "/api/files/write"),
    ("POST", "/api/processes/1/signal"),
]


@pytest.mark.parametrize("method,path", LEGACY_OPERATOR_DENIED)
def test_legacy_operator_denied(method, path):
    assert denial(method, path, OPERATOR), f"{method} {path} 应被 operator 拒绝"


@pytest.mark.parametrize("method,path", LEGACY_OPERATOR_ALLOWED)
def test_legacy_operator_allowed(method, path):
    assert denial(method, path, OPERATOR) == "", f"{method} {path} 不应拒绝 operator"


@pytest.mark.parametrize("method,path", LEGACY_VIEWER_READ)
def test_legacy_viewer_read_allowed(method, path):
    assert denial(method, path, VIEWER) == "", f"{method} {path} 应对 viewer 放行"


@pytest.mark.parametrize("method,path", LEGACY_VIEWER_DENIED)
def test_legacy_viewer_denied(method, path):
    assert denial(method, path, VIEWER), f"{method} {path} 应被 viewer 拒绝"


CONFIRM_CASES = [
    ("POST", "/api/system/power", "power"),
    ("POST", "/api/system/self-update", "update"),
    ("DELETE", "/api/agent/tokens", "tokens"),
    ("POST", "/api/panel/config/import", "config"),
    ("POST", "/api/panel/maintenance/updates/apply", "update"),
    ("POST", "/api/panel/infra/proxy/reload", "proxy"),
    ("POST", "/api/services/nginx/action", "service"),
    ("DELETE", "/api/panel/apps/abc", "apps"),
    ("DELETE", "/api/panel/infra/docker/containers/abc", "docker"),
    ("POST", "/api/panel/infra/firewall/allow", "firewall"),
]


@pytest.mark.parametrize("method,path,action", CONFIRM_CASES)
def test_confirm_actions_come_from_matrix(method, path, action):
    from app.confirm import ACTIONS, action_for

    assert action_for(method, path) == action
    assert action in ACTIONS, f"矩阵里的确认动作 {action} 不在 ACTIONS 集合里（拼写错误？）"


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/system/power"),
    ("POST", "/api/panel/apps"),
    ("PUT", "/api/panel/apps/abc"),
    ("POST", "/api/files/write"),
    ("POST", "/api/processes/1/signal"),
])
def test_non_confirm_paths(method, path):
    from app.confirm import action_for

    assert action_for(method, path) is None


def test_admin_never_denied_by_matrix():
    for method, path in _routes():
        assert denial(method, path, ADMIN) == "", f"admin 被矩阵拒绝：{method} {path}"


@pytest.mark.parametrize("method,path,role,expect_denied", [
    # 文件管理：角色门槛是 operator（路径范围由 read_roots/write_roots 另管）
    ("GET", "/api/files/read", OPERATOR, False),
    ("GET", "/api/files/list", VIEWER, True),
    ("GET", "/api/files/trash", OPERATOR, True),
    # 终端与 Agent：等同 root，只有 admin
    ("GET", "/api/terminal/info", OPERATOR, True),
    ("POST", "/api/terminal/exec", OPERATOR, True),
    ("GET", "/api/agent/tokens", OPERATOR, True),
    # 面板设置：凭据与面板级参数只有 admin
    ("GET", "/api/panel/users", OPERATOR, True),
    ("GET", "/api/panel/config/export", OPERATOR, True),
    ("GET", "/api/panel/prefs", OPERATOR, True),
    # 运维动作：operator 的职责，放行；危险变更仍只给 admin
    ("POST", "/api/services/nginx/action", OPERATOR, False),
    ("POST", "/api/processes/1234/signal", OPERATOR, False),
    ("POST", "/api/panel/infra/proxy/reload", OPERATOR, True),
    ("DELETE", "/api/panel/infra/docker/containers/abc", OPERATOR, True),
    ("POST", "/api/panel/apps", OPERATOR, True),
    ("GET", "/api/panel/apps", OPERATOR, False),
    # 只读观测面
    ("GET", "/api/system/metrics", VIEWER, False),
    ("GET", "/api/storage/overview", VIEWER, False),
    ("GET", "/api/panel/market", VIEWER, False),
    ("GET", "/api/panel/diagnostics", VIEWER, True),
    ("POST", "/api/storage/mount", OPERATOR, True),
    # 文档：内网 + operator 起
    ("GET", "/api/docs", OPERATOR, False),
])
def test_key_capabilities(method, path, role, expect_denied):
    assert bool(denial(method, path, role)) is expect_denied


def test_declarations_are_ordered_specific_first():
    """宽泛规则不能挡住具体规则：resolve 必须取第一条命中。"""
    assert resolve("GET", "/api/files/trash") is not None
    assert "回收站" in resolve("GET", "/api/files/trash").what
    assert "常驻应用启停" in resolve("POST", "/api/panel/apps/abc/start").what
    assert "备份" in resolve("POST", "/api/panel/maintenance/backups").what


def test_summary_is_serializable():
    items = capabilities.summary()
    assert len(items) == len(capabilities.CAPS)
    for item in items:
        assert set(item) == {"what", "mode", "role", "methods", "pattern"}
