"""crontab 自启行的剥离（2.1 迭代 D）：`--install/--remove` 反复执行必须幂等。

`_strip_supervisor_lines` 是"重复安装不叠加、卸载能清干净"的核心：
- 只删带我们脚本名/标记的行；
- 用户自己的 cron 行一条都不能少；
- 剥离后再次剥离应为 0 条（幂等）。
"""

from __future__ import annotations

from app.boot import CRON_TAG, SUPERVISOR_NAME, _strip_supervisor_lines

USER_LINE = "0 3 * * * /home/me/backup.sh >> /var/log/backup.log 2>&1"
MAILTO = "MAILTO=root"


def test_removes_our_line_and_tag_keeps_user_lines():
    content = "\n".join([
        MAILTO,
        USER_LINE,
        f"@reboot /opt/serverpanel/{SUPERVISOR_NAME}",
        f"# {CRON_TAG}",
        "*/5 * * * * /usr/bin/uptime > /dev/null",
        "",
    ])
    text, removed = _strip_supervisor_lines(content)
    assert removed == 2
    assert USER_LINE in text
    assert "*/5 * * * * /usr/bin/uptime" in text
    assert MAILTO in text
    assert SUPERVISOR_NAME not in text
    assert CRON_TAG not in text


def test_strip_is_idempotent():
    content = f"{USER_LINE}\n@reboot /opt/x/{SUPERVISOR_NAME}\n"
    once, removed = _strip_supervisor_lines(content)
    assert removed == 1
    twice, removed_again = _strip_supervisor_lines(once)
    assert removed_again == 0
    assert twice == once


def test_empty_content():
    assert _strip_supervisor_lines("") == ("", 0)
    assert _strip_supervisor_lines("\n\n") == ("", 0)


def test_output_ends_with_single_newline():
    text, _ = _strip_supervisor_lines(f"{USER_LINE}\n@reboot /x/{SUPERVISOR_NAME}\n")
    assert text.endswith("\n") and not text.endswith("\n\n")
