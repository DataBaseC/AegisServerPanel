"""升级完整性校验的行解析（2.1 迭代 D）：这是供应链防线的最后一道。

`_manifest_problem` 对 SHA256SUMS 的每一行做判定。升级流程按它决定
"这份代码能不能信任"。所以四类情况必须被正确区分：

- 合法条目 → 通过；
- 文件缺失 / 哈希不符 → 失败（传输损坏或被篡改）；
- **路径逃逸**（`../`、绝对路径）→ 失败（否则清单可以引用目标目录之外的任意文件）。
"""

from __future__ import annotations

import hashlib

from app.manage import _manifest_problem


def _line(tmp_path, name, content="hello"):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(content.encode()).hexdigest()
    return f"{digest}  {name}"


def test_valid_entry_passes(tmp_path):
    assert _manifest_problem(tmp_path, _line(tmp_path, "app/a.py")) is None


def test_nested_path_passes(tmp_path):
    assert _manifest_problem(tmp_path, _line(tmp_path, "static/core/table.js")) is None


def test_missing_file_is_reported(tmp_path):
    line = "0" * 64 + "  app/missing.py"
    problem = _manifest_problem(tmp_path, line)
    assert problem and "文件缺失" in problem


def test_hash_mismatch_is_reported(tmp_path):
    good = _line(tmp_path, "app/b.py")
    (tmp_path / "app/b.py").write_text("tampered", encoding="utf-8")
    problem = _manifest_problem(tmp_path, good)
    assert problem and "哈希不符" in problem


def test_path_escape_is_rejected(tmp_path):
    line = "0" * 64 + "  ../outside.py"
    problem = _manifest_problem(tmp_path, line)
    assert problem and "非法条目" in problem


def test_absolute_path_is_rejected(tmp_path):
    line = "0" * 64 + "  /etc/passwd"
    problem = _manifest_problem(tmp_path, line)
    assert problem and "非法条目" in problem


def test_malformed_line_is_rejected(tmp_path):
    problem = _manifest_problem(tmp_path, "not-a-hash-line")
    assert problem and "非法条目" in problem
