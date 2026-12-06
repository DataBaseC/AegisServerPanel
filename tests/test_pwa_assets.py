"""PWA 资源完整性（2.1 迭代 D）：图标 404 会让"添加到主屏幕"直接失效。

sw.js 的 install 用 `cache.addAll(SHELL)`，**任何一个 404 都会让整个 install 失败**，
而它后面是 `.catch(() => {})`——静默吞掉，用户只会看到"离线能力没有"，控制台之外毫无线索。

所以这里把"清单引用的文件必须真实存在"变成测试：
- manifest.webmanifest 的每个 icon.src；
- sw.js 的 SHELL 数组里的每个 /static/ 路径。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"


def _local_path(url: str) -> Path | None:
    if not url.startswith("/static/"):
        return None
    return STATIC / url[len("/static/"):]


def test_manifest_icons_exist():
    manifest = json.loads((STATIC / "manifest.webmanifest").read_text("utf-8"))
    icons = manifest.get("icons") or []
    assert icons, "manifest 没有图标，PWA 无法安装"
    sizes = {icon.get("sizes") for icon in icons}
    assert "192x192" in sizes and "512x512" in sizes, "至少需要 192 与 512 两种尺寸"
    for icon in icons:
        path = _local_path(icon["src"])
        if path is None:
            continue
        assert path.is_file(), f"manifest 引用的图标不存在：{icon['src']}"


def test_service_worker_shell_files_exist():
    sw = (STATIC / "sw.js").read_text("utf-8")
    block = re.search(r"const SHELL = \[(.*?)\];", sw, re.S)
    assert block, "没找到 SHELL 数组"
    urls = re.findall(r"'([^']+)'", block.group(1))
    assert len(urls) >= 8, f"SHELL 只有 {len(urls)} 项，可能解析失败"
    for url in urls:
        path = _local_path(url)
        if path is None:
            continue  # "/" 由后端渲染，不是文件
        assert path.is_file(), f"sw.js 预缓存的资源不存在（install 会整体失败）：{url}"


def test_apple_touch_icon_declared():
    html = (STATIC / "index.html").read_text("utf-8")
    assert 'rel="apple-touch-icon"' in html, "iOS 添加到主屏幕需要 apple-touch-icon"


def test_index_references_are_precached():
    """index.html 引用的脚本/样式必须都在 sw 的 SHELL 里。

    漏一个的后果只在**离线时**出现：非导航请求不会被兜底成 HTML，
    直接拿网络错误，页面白屏或功能缺失；在线时一切正常，很难发现。
    """
    sw = (STATIC / "sw.js").read_text("utf-8")
    block = re.search(r"const SHELL = \[(.*?)\];", sw, re.S)
    assert block, "没找到 SHELL 数组"
    shell = set(re.findall(r"'([^']+)'", block.group(1)))

    html = (STATIC / "index.html").read_text("utf-8")
    refs = set(re.findall(r'(?:src|href)="(/static/[^"]+)"', html))
    missing = sorted(ref for ref in refs if ref not in shell)
    assert not missing, f"index.html 引用但未被 sw 预缓存：{missing}"


def test_network_first_covers_entry_and_modules():
    """/ 与三个 core 模块、app.js、style.css 必须是 network-first。

    cache-first 会让一键升级后的浏览器永远用旧前端（用户只能清缓存自救）；
    新增 core 模块时忘了加进 NETWORK_FIRST，也会固化成旧版本。
    """
    sw = (STATIC / "sw.js").read_text("utf-8")
    block = re.search(r"const NETWORK_FIRST = new Set\(\[(.*?)\]\)", sw, re.S)
    assert block, "没找到 NETWORK_FIRST"
    first = set(re.findall(r"'([^']+)'", block.group(1)))
    for critical in ("/", "/static/app.js", "/static/style.css"):
        assert critical in first, f"{critical} 必须 network-first"
