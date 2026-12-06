"""i18n 字典一致性（2.1 迭代 E）。

i18n 是"框架已就位、文案按页逐步补"的渐进式设计：未命中的键静默回退中文，
所以**缺键不会报错**——英文界面只是悄悄混进中文，没有测试就永远发现不了。

这里锁四件事：
1. zh-CN 与 en-US 键集合必须完全一致（一边新增一边忘 == 沉默回退）；
2. 代码里静态引用的每个键都必须存在于两份字典；
3. NAV 里的每个视图 id 都要有 ``nav.<id>``（新增视图忘加翻译是最常见的漏）；
4. 翻译值不能为空、不能等于键本身。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"
APP_JS = STATIC / "app.js"
INDEX = STATIC / "index.html"


def _flat(node, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in node.items():
        full = f"{prefix}{key}"
        if isinstance(value, dict):
            out.update(_flat(value, full + "."))
        else:
            out[full] = value
    return out


def _dicts() -> tuple[dict[str, str], dict[str, str]]:
    zh = _flat(json.loads((STATIC / "i18n" / "zh-CN.json").read_text("utf-8")))
    en = _flat(json.loads((STATIC / "i18n" / "en-US.json").read_text("utf-8")))
    return zh, en


def _static_keys() -> set[str]:
    text = APP_JS.read_text("utf-8") + INDEX.read_text("utf-8")
    keys = set(re.findall(r"""I18N\.t\(\s*['"]([^'"`$]+)['"]""", text))
    keys |= set(re.findall(r"""data-i18n(?:-placeholder)?=["']([^"'$]+)["']""", text))
    return keys


def _nav_ids() -> list[str]:
    src = APP_JS.read_text("utf-8")
    block = re.search(r"const NAV = \[(.*?)\n\];", src, re.S)
    assert block, "没找到 NAV 数组"
    return re.findall(r"\{\s*id:\s*'([a-z0-9_-]+)'", block.group(1))


def test_both_locales_have_same_keys():
    zh, en = _dicts()
    assert zh, "zh-CN 字典为空"
    only_zh = sorted(set(zh) - set(en))
    only_en = sorted(set(en) - set(zh))
    assert not only_zh, f"en-US 缺少这些键（英文界面会回退中文）：{only_zh}"
    assert not only_en, f"zh-CN 缺少这些键（中文界面会显示 key）：{only_en}"


def test_static_references_exist():
    zh, en = _dicts()
    missing_zh = sorted(k for k in _static_keys() if k not in zh)
    missing_en = sorted(k for k in _static_keys() if k not in en)
    assert not missing_zh, f"代码引用了 zh-CN 里不存在的键：{missing_zh}"
    assert not missing_en, f"代码引用了 en-US 里不存在的键：{missing_en}"


def test_every_nav_view_is_translated():
    """新增一个导航视图却忘了加 nav.<id>：英文界面里它会显示中文标签。"""
    zh, en = _dicts()
    ids = _nav_ids()
    assert len(ids) >= 10, f"NAV 解析异常，只拿到 {len(ids)} 个 id"
    for view_id in ids:
        assert f"nav.{view_id}" in zh, f"zh-CN 缺 nav.{view_id}"
        assert f"nav.{view_id}" in en, f"en-US 缺 nav.{view_id}"


def test_values_are_meaningful():
    zh, en = _dicts()
    for locale, table in (("zh-CN", zh), ("en-US", en)):
        for key, value in table.items():
            assert isinstance(value, str) and value.strip(), f"{locale}: {key} 的翻译为空"
            assert value.strip() != key, f"{locale}: {key} 的翻译值与键相同（占位未填）"
