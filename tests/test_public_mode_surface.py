"""公网模式的对外暴露面（2.1 迭代 D）：声明说 internal，就必须真的拦得住。

能力矩阵声明的是"这个端点属于哪个模式"，但真正拦请求的是路由上的
``require_internal`` 依赖——两件事是**两套机制**。矩阵写对了、依赖忘了挂，
端点照样在公网裸奔，而 ``rbac_denial`` 只管角色、不会兜底模式。

这里把矩阵声明的 GET 面在公网模式下逐个打一遍（只测无路径参数的 GET，
避免触发写操作），断言非 PUBLIC 声明的一律 4xx。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import capabilities
from app.capabilities import resolve, walk_app_routes
from app.config import MODE_INTERNAL, MODE_PUBLIC, config
from app.main import app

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


def _internal_gets() -> list[str]:
    paths = set()
    for method, path in walk_app_routes(app.routes):
        if method != "GET" or "{" in path:
            continue
        declared = resolve(method, path)
        # 只有 internal（要内网模式）的端点才必须在公网下被拒；
        # auth 模式（只要登录）在公网只读模式里本来就该正常返回。
        if declared is not None and declared.mode == capabilities.INTERNAL:
            paths.add(path)
    return sorted(paths)


def test_there_is_something_to_check():
    routes = _internal_gets()
    assert len(routes) >= 30, f"只收集到 {len(routes)} 个内部 GET 端点，收集逻辑可能失效"


@pytest.mark.parametrize("path", _internal_gets())
def test_internal_gets_rejected_in_public_mode(admin, path):
    config.set_mode(MODE_PUBLIC)
    try:
        res = admin.get(path)
    finally:
        config.set_mode(MODE_INTERNAL)
    # 403 = 模式拦截；401 = 会话失效（也不该泄露数据）；404/400 = 端点自身拒绝
    assert res.status_code in (400, 401, 403, 404, 501), (
        f"{path} 声明为内部端点，但公网模式下返回 {res.status_code}"
        f"（矩阵说 INTERNAL，路由可能漏挂 require_internal）"
    )


# ---------------------------------------------------------------- 静态：所有方法
def _iter_api_routes(routes):
    from fastapi.routing import APIRoute

    for route in routes:
        sub = getattr(route, "original_router", None)
        if sub is not None:
            yield from _iter_api_routes(sub.routes)
            continue
        if isinstance(route, APIRoute):
            yield route


def _dep_names(route) -> set[str]:
    """展开 dependant 树拿依赖函数名：router 级依赖不在 route.dependencies 上。"""
    names: set[str] = set()
    stack = [route.dependant]
    while stack:
        node = stack.pop()
        fn = getattr(node, "call", None)
        if fn is not None:
            names.add(getattr(fn, "__name__", ""))
        stack.extend(getattr(node, "dependencies", None) or [])
    return names


def test_every_internal_declaration_has_the_dependency():
    """矩阵说 internal 的路由，必须真的挂了 require_internal（静态检查，覆盖 POST）。

    GET 已经用真实请求验过；POST 不能真发（会执行），所以从路由对象上
    读依赖表：矩阵与依赖是两套机制，这一条把它们钉在一起。
    """
    missing = []
    for route in _iter_api_routes(app.routes):
        for method in sorted(set(route.methods or ()) - {"HEAD", "OPTIONS"}):
            declared = resolve(method, route.path)
            if declared is None or declared.mode != capabilities.INTERNAL:
                continue
            names = _dep_names(route)
            # require_exec_auth 是终端/Agent 的等价门禁：函数体第一行就判
            # config.mode != MODE_INTERNAL（exec 不做交互登录，需要自己的入口）
            if not (names & {"require_internal", "require_exec_auth"}):
                missing.append(f"{method} {route.path}")
    assert not missing, (
        "以下端点声明为 internal，但路由上没有 require_internal 依赖"
        "（公网模式下会裸奔）：\n  " + "\n  ".join(sorted(set(missing)))
    )
