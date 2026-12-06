#!/usr/bin/env python3
"""i18n 覆盖率统计（2.1 迭代 F）。

i18n 是"框架已就位、文案按页补"的渐进式设计，未命中的键静默回退中文。
所以需要一个数字回答"还差多少"，否则这条待办永远是"很多"。

口径（刻意保守）：

- 先剥掉 JS 注释（注释里的中文不是界面文案）；
- 只统计**字符串字面量**里的中文（单引号 / 双引号 / 模板字符串）；
- 已经通过 ``I18N.t(...)`` 取值的、以及带 ``data-i18n`` 的 DOM 文本，算"已覆盖"；
- 其余算"硬编码"。

用法::

    python3 tools/i18n_coverage.py            # 汇总
    python3 tools/i18n_coverage.py --by-line  # 顺带列出前 20 条硬编码位置
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = ["static/app.js", "static/index.html"]
TARGETS += [str(p.relative_to(ROOT)) for p in sorted((ROOT / "static" / "core").glob("*.js"))]

CJK = re.compile(r"[\u4e00-\u9fff]")
LITERAL = re.compile(r"""'([^'\\\n]{1,400})'|"([^"\\\n]{1,400})"|`([^`]{1,400})`""")


def strip_comments(src: str) -> str:
    """去掉 // 与 /* */ 注释，保留字符串与正则（够用的近似实现）。"""
    out: list[str] = []
    i, n = 0, len(src)
    quote = ""
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in "'\"`":
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "/":
            while i < n and src[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            end = src.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def count_file(rel: str) -> tuple[int, int, list[tuple[int, str]]]:
    """返回 (硬编码条数, 已 i18n 条数, 硬编码样本[(行号, 片段)])。"""
    path = ROOT / rel
    raw = path.read_text(encoding="utf-8")
    clean = strip_comments(raw)

    if rel.endswith(".html"):
        # HTML：带 data-i18n 的元素算已覆盖，其余含中文的文本节点算硬编码
        covered = len(re.findall(r"data-i18n(?:-placeholder)?=", raw))
        hard = [m.group(0).strip() for m in re.finditer(r">([^<>]*[\u4e00-\u9fff][^<>]*)<", clean)]
        return len(hard), covered, []

    hard: list[tuple[int, str]] = []
    covered = 0
    # 逐字面量检查：包含 I18N.t( 调用的字面量算覆盖率（fallback 文案也是中文）
    offset_to_line = [0]
    for line in clean.splitlines(keepends=True):
        offset_to_line.append(offset_to_line[-1] + len(line))

    def line_of(pos: int) -> int:
        lo, hi = 0, len(offset_to_line) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if offset_to_line[mid] <= pos:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    for m in LITERAL.finditer(clean):
        text = m.group(1) or m.group(2) or m.group(3) or ""
        if not CJK.search(text):
            continue
        before = clean[max(0, m.start() - 30):m.start()]
        if "I18N.t(" in before or "I18N.t(" in clean[m.start():m.end() + 30]:
            covered += 1
        else:
            hard.append((line_of(m.start()), text.strip().replace("\n", " ")[:60]))
    return len(hard), covered, hard


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--by-line", action="store_true", help="列出前 20 条硬编码位置")
    args = parser.parse_args()

    total_hard = total_covered = 0
    rows = []
    samples: list[tuple[int, str]] = []
    for rel in TARGETS:
        hard, covered, items = count_file(rel)
        total_hard += hard
        total_covered += covered
        rows.append((rel, hard, covered))
        samples.extend(items)

    total = total_hard + total_covered
    pct = (total_covered / total * 100) if total else 100.0
    print(f"{'文件':<28}{'硬编码':>8}{'已 i18n':>10}")
    for rel, hard, covered in rows:
        print(f"{rel:<28}{hard:>8}{covered:>10}")
    print(f"{'合计':<28}{total_hard:>8}{total_covered:>10}")
    print(f"\n覆盖率 {pct:.1f}%（{total_covered}/{total} 条含中文的界面文案）")
    if args.by_line and samples:
        print("\n前 20 条硬编码（行号: 片段）")
        for line, text in sorted(samples)[:20]:
            print(f"  {line:>5}: {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
