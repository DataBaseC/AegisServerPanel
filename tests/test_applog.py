"""常驻应用日志读取（AppLog.read）：tail 必须返回**文件真正的末尾**。

2.1 审计发现的 bug：``tail_lines > 0`` 时先算出回看窗口 ``start``，但随后
仍用 ``limit``（默认 64KB）限制读取量——窗口比 64KB 大时，读到的是窗口**开头**
那一段，再取 ``splitlines()[-N:]``，返回的既不是末尾、行数也可能不足，
且 ``truncated`` 标志完全看不出来。日志行越长（traceback 每行几百字节）
越容易踩到。
"""

from __future__ import annotations

from app.apps import AppLog


def _write_log(tmp_path, lines: list[str]):
    path = tmp_path / "app.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_tail_returns_true_file_end(tmp_path):
    lines = [f"line {i:04d} " + "x" * 190 for i in range(2000)]  # ≈ 400KB
    path = _write_log(tmp_path, lines)
    assert path.stat().st_size > 300_000

    log = AppLog(path)
    got = log.read(tail_lines=50)

    got_lines = got["content"].splitlines()
    assert got_lines[-1] == lines[-1], "tail 的最后一行必须是文件的最后一行"
    assert got_lines[-50:] == lines[-50:]


def test_tail_count_is_satisfied_when_lines_are_long(tmp_path):
    """每行 1KB、要末尾 200 行（≈200KB）：回看窗口可能被截断，行数不能缩水。"""
    lines = [f"row {i:04d} " + "y" * 1000 for i in range(1000)]
    path = _write_log(tmp_path, lines)
    log = AppLog(path)

    got = log.read(tail_lines=200)
    got_lines = got["content"].splitlines()
    assert len(got_lines) == 200, f"应返回 200 行，实际 {len(got_lines)}"
    assert got_lines[-1] == lines[-1]
    # 文件前面还有内容被跳过 → 必须如实标注，前端才知道"前面还有"
    assert got["truncated"] is True
    assert got["next_offset"] == path.stat().st_size


def test_tail_on_small_file_returns_everything(tmp_path):
    lines = [f"only {i}" for i in range(5)]
    path = _write_log(tmp_path, lines)
    log = AppLog(path)
    got = log.read(tail_lines=100)
    assert got["content"].splitlines() == lines
    assert got["truncated"] is False
    assert got["offset"] == 0


def test_tail_respects_max_window_bytes(tmp_path, monkeypatch):
    """扩窗也不许越过 MAX_TAIL_BYTES：单行几十 MB 的日志不能整个读进内存。"""
    import app.apps as apps_mod

    monkeypatch.setattr(apps_mod, "MAX_TAIL_BYTES", 200)
    lines = [f"{i:03d}abcdefghij" for i in range(100)]  # 每行 13 字节，共 1300
    path = _write_log(tmp_path, lines)
    log = AppLog(path)

    got = log.read(tail_lines=100)  # 想要 100 行，但上限只允许 200 字节
    assert got["offset"] >= path.stat().st_size - 200, "读取窗口不得超过上限"
    assert len(got["content"].splitlines()) < 100, "上限内给不满行数是预期结果"
    assert got["truncated"] is True


def test_tail_window_landing_on_line_boundary_keeps_that_line(tmp_path, monkeypatch):
    """窗口起点恰好落在行边界时，不能把一整行当成"被截断的首行"丢掉。

    2.1 迭代 E：旧判断只看 ``start > 0``，行宽整齐的日志会少返回一行；
    窗口已到 MAX_TAIL_BYTES 上限时无处再扩，就稳定少一行。
    """
    import app.apps as apps_mod

    monkeypatch.setattr(apps_mod, "MAX_TAIL_BYTES", 200)
    lines = ["a" * 99 for _ in range(4)]  # 每行正好 100 字节（含换行）
    path = _write_log(tmp_path, lines)
    assert path.stat().st_size == 400

    log = AppLog(path)
    got = log.read(tail_lines=2)   # window=200，起点正好是第 3 行行首
    assert got["content"].splitlines() == lines[-2:]


def test_tail_window_landing_mid_line_still_drops_partial_row(tmp_path, monkeypatch):
    """起点落在行中间时，半截首行仍必须丢掉。"""
    import app.apps as apps_mod

    monkeypatch.setattr(apps_mod, "MAX_TAIL_BYTES", 205)  # 让起点落进某行中间
    lines = ["a" * 99 for _ in range(4)]
    path = _write_log(tmp_path, lines)

    got = AppLog(path).read(tail_lines=1)
    assert got["content"].splitlines() == [lines[-1]]

