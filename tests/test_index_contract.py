"""静态壳的 DOM 契约（2.1 迭代 F）。

`app.js` 靠一批固定 id 落地：登录表单、导航、页标题、模式徽章、模态与 toast 容器。
任何一个被改名/删掉，前端就是白屏或"登录按钮没反应"，而这类问题在无浏览器
环境里的测试中完全看不出来——只有真机才发现。

这里锁住"骨架必须有这些 id"，并保证脚本顺序正确（core 模块先于 app.js）。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = (ROOT / "static" / "index.html").read_text("utf-8")

REQUIRED_IDS = [
    "app",            # 主容器
    "nav",            # 侧边导航
    "page-title",     # 视图标题
    "view",           # 视图挂载点（app.js 用 #view 渲染）
    "login-screen", "login-form", "login-password", "login-submit", "login-error",
    "modal-root", "toast-wrap",
    "mode-badge", "user-badge",
]


def test_required_ids_present():
    ids = set(re.findall(r'id="([^"]+)"', INDEX))
    missing = [item for item in REQUIRED_IDS if item not in ids]
    assert not missing, f"index.html 缺少 app.js 依赖的容器：{missing}"


def test_core_modules_load_before_app():
    """core/*.js 必须排在 app.js 之前：app.js 直接用 window.SPLive / SPApi 等全局。"""
    order = re.findall(r'<script[^>]+src="(/static/[^"]+)"', INDEX)
    assert order, "没找到任何 script"
    assert "/static/app.js" in order, "index.html 没有加载 app.js"
    app_at = order.index("/static/app.js")
    for core in ("/static/core/live.js", "/static/core/api.js", "/static/core/table.js"):
        assert core in order, f"缺少 {core}"
        assert order.index(core) < app_at, f"{core} 必须在 app.js 之前加载"


def test_manifest_and_theme_meta_declared():
    assert 'name="theme-color"' in INDEX, "缺 theme-color（安卓地址栏配色）"
    assert 'rel="manifest"' in INDEX, "缺 manifest 声明（PWA 装不上）"
    assert 'lang="zh-CN"' in INDEX, "html lang 未声明（读屏/断词）"
