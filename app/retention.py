"""统一保留策略（2.1 迭代 C-1）：每类会单调增长的数据都要有上限与清理者。

长期运行的面板最怕的不是崩溃，而是"慢慢变形"：审计文件、回收站、会话录制、
临时文件各自只增不减，最后写盘失败——而失败往往是**静默**的（审计丢弃计数、
录制停写），界面上什么都看不出来，直到某天要查日志才发现历史断在半年前。

这里把"谁的配额是多少、谁来清理"集中成一处，由后台每 6 小时跑一次：

1. 先按天数删过期（各模块自己的保留期）；
2. 仍超总量配额时，**最旧优先**删到配额的 80%（留余量，避免每轮贴着上限反复清）；
3. 只处理规则显式声明的目录/文件类型，跳过符号链接与未知内容；
4. 有实际删除时写一条审计——清理本身也要留痕，不能"悄悄发生"。

回收站与录制已有自己的天数逻辑，这里只补"运行期真的会跑"和"总量上限"；
审计原来只有天数、没有总量；临时目录原来只在启动时清一次。
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from . import recording
from .audit import AuditEvent, audit
from .config import config
from .trash import trash
from .utils import work_tmp_dir

AUDIT_MAX_BYTES = 200 * 1024 ** 2   # 审计文件总量上限（按最旧优先删）
AUDIT_MAX_AGE_DAYS = 180            # 兜底：即使没超量，也别留半年前的
TMP_MAX_AGE_DAYS = 1                # 临时目录里超过 24 小时的一律清掉


def _remove(path: Path, is_dir: bool) -> bool:
    try:
        if is_dir:
            shutil.rmtree(path, ignore_errors=False)
        else:
            path.unlink()
        return True
    except OSError:
        return False


def _tree_size(path: Path) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    continue
    except OSError:
        return 0
    return total


def _sweep(directory: Path, patterns: tuple[str, ...] = (), *,
           max_bytes: int | None = None,
           max_age_days: int | None = None) -> dict:
    """清理一个目录：先按天数、再按总量，返回 ``{removed, freed, bytes, errors}``。

    ``patterns`` 为空表示"整目录托管"（临时目录）：子目录递归计大小、整体删除。
    有 patterns 时只匹配普通文件（审计按 ``audit-*.jsonl`` 精确圈定）。
    """
    result = {"dir": str(directory), "removed": 0, "freed": 0, "errors": 0}
    try:
        entries = list(directory.iterdir())
    except OSError:
        return result

    candidates: list[tuple[Path, int, float, bool]] = []
    for path in entries:
        if path.is_symlink():  # 永不跟随链接删除
            continue
        try:
            is_dir = path.is_dir()
            if is_dir and patterns:
                continue
            if not is_dir and patterns and not any(path.match(p) for p in patterns):
                continue
            stat = path.stat()
            size = _tree_size(path) if is_dir else stat.st_size
        except OSError:
            continue
        candidates.append((path, size, stat.st_mtime, is_dir))

    if max_age_days:
        cutoff = time.time() - max_age_days * 86400
        remaining = []
        for item in candidates:
            path, size, mtime, is_dir = item
            if mtime < cutoff:
                if _remove(path, is_dir):
                    result["removed"] += 1
                    result["freed"] += size
                else:
                    result["errors"] += 1
                    remaining.append(item)  # 删不掉的留到下一轮
            else:
                remaining.append(item)
        candidates = remaining

    if max_bytes:
        total = sum(item[1] for item in candidates)
        target = int(max_bytes * 0.8)
        if total > max_bytes:
            for path, size, _mtime, is_dir in sorted(candidates, key=lambda item: item[2]):
                if total <= target:
                    break
                if _remove(path, is_dir):
                    result["removed"] += 1
                    result["freed"] += size
                    total -= size
                else:
                    result["errors"] += 1
        result["bytes"] = total
    return result


def run() -> dict:
    """执行一轮清理（后台线程调用）。单项失败不影响其它项。"""
    report: dict[str, dict] = {}

    try:
        report["audit"] = _sweep(audit.directory, ("audit-*.jsonl",),
                                 max_bytes=AUDIT_MAX_BYTES,
                                 max_age_days=AUDIT_MAX_AGE_DAYS)
    except Exception as exc:  # 单项失败不该中断整轮
        report["audit"] = {"error": repr(exc)}

    try:
        report["trash"] = trash.maintain()
    except Exception as exc:
        report["trash"] = {"error": repr(exc)}

    try:
        report["tmp"] = _sweep(Path(work_tmp_dir(config.path)), (),
                               max_age_days=TMP_MAX_AGE_DAYS)
    except Exception as exc:
        report["tmp"] = {"error": repr(exc)}

    try:
        report["recordings"] = {"removed": recording.cleanup_old()}
    except Exception as exc:
        report["recordings"] = {"error": repr(exc)}

    freed = sum(int(item.get("freed") or 0) for item in report.values()
                if isinstance(item, dict))
    removed = sum(int(item.get("removed") or 0) for item in report.values()
                  if isinstance(item, dict))
    if removed or freed:
        # 清理也要留痕：哪天"历史断档"了，能从审计里查到是谁清的、清了多少
        audit.record(AuditEvent(
            action="retention",
            summary=f"保留策略清理 {removed} 项，释放 {freed // (1024 ** 2)}MB",
            source="system",
        ))
    return report
