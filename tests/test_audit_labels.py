"""审计事件的中文名覆盖（2.1 迭代 D）。

后端 ``AuditEvent(action="...")`` 是给机器看的英文标识，前端审计页靠
``AUDIT_LABELS`` 翻成中文。新增一个事件类型却忘了加标签，用户看到的就是
``self_health`` 这种生硬的英文——这条测试把它变成红灯。

做法：直接从源码里提取两边的事实（后端 action 集合、前端 label 键集合），
断言后端 ⊆ 前端。不做运行期导入，避免测试与实现细节耦合。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# argparse 的 action= 值（不是审计事件类型）
_ARGPARSE_ACTIONS = {
    "store_true", "store_false", "store", "append", "count", "extend",
    "store_const", "append_const", "help", "version",
}


def backend_actions() -> set[str]:
    found: set[str] = set()
    for path in (ROOT / "app").rglob("*.py"):
        text = path.read_text("utf-8", errors="ignore")
        # 不限定在 AuditEvent(...) 内部：多行调用、以及 audit.query(action=...)
        # 引用的类型同样是"会出现在审计页里的值"
        for action in re.findall(r'action="([a-z_]+)"', text):
            if action not in _ARGPARSE_ACTIONS:
                found.add(action)
    return found


def frontend_labels() -> set[str]:
    text = (ROOT / "static" / "app.js").read_text("utf-8")
    start = text.index("const AUDIT_LABELS = {")
    end = text.index("};", start)
    block = text[start:end]
    # 一行可能写多个键（login: '登录', logout: '登出', ...），不能按行首匹配
    return set(re.findall(r"([a-z_]+):\s*'", block))


def test_every_backend_action_has_a_label():
    missing = backend_actions() - frontend_labels()
    assert not missing, (
        "以下审计事件在前端 AUDIT_LABELS 里没有中文名（审计页会显示英文）：\n  "
        + "\n  ".join(sorted(missing))
    )


def test_labels_are_not_stale():
    """反向也查一次：label 里留着已不存在的 action，说明改名后没清理。"""
    orphans = frontend_labels() - backend_actions()
    assert not orphans, "AUDIT_LABELS 里有后端已不再使用的 action：" + ", ".join(sorted(orphans))
