"""前端启动契约（2.1 迭代 D）：脚本加载方式不能被随手改回去。

- 四个脚本都带 defer：并行下载、按序执行（原来串行等 3 个 RTT）；
- 不出现内联 `<script>`：内联脚本会在 defer 脚本之前执行，一加就破坏顺序——
  真要加，得先想清楚依赖方向；
- core 三个模块必须按顺序引用（app.js 依赖它们挂在 window 上）。
"""

from __future__ import annotations

import re
from pathlib import Path

INDEX = Path(__file__).resolve().parents[1] / "static" / "index.html"


def _scripts() -> list[str]:
    return re.findall(r"<script[^>]*>", INDEX.read_text("utf-8"))


def test_all_scripts_are_deferred():
    tags = _scripts()
    assert len(tags) >= 4
    for tag in tags:
        assert ' src="' in tag, f"出现了内联脚本：{tag}"
        assert " defer" in tag, f"脚本没有 defer：{tag}"


def test_core_modules_loaded_in_order():
    text = INDEX.read_text("utf-8")
    order = [text.index(p) for p in (
        "/static/core/live.js", "/static/core/api.js", "/static/core/table.js",
        "/static/app.js",
    )]
    assert order == sorted(order), "core 模块与 app.js 的加载顺序被人改乱了"


def test_mobile_viewport_present():
    text = INDEX.read_text("utf-8")
    assert "width=device-width" in text
    assert "viewport-fit=cover" in text  # 刘海屏安全区
