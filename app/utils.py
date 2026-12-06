"""跨平台小工具：权限判断等。

面板的主要运行环境是 Linux（含 PRoot / 容器），但保留对非 POSIX
平台的可导入性，便于开发与测试。
"""

from __future__ import annotations

import os


def is_root() -> bool:
    """当前进程是否以 root 运行。非 POSIX 平台（如 Windows）返回 False。"""
    return hasattr(os, "geteuid") and os.geteuid() == 0


def password_is_weak(password: str) -> bool:
    """密码强度评估（1.6.0 U1）：长度 < 12 或字符类别少于 3 类记弱。

    纯函数，便于单测。与 ``config._validate_password_strength`` 的"准入门槛"
    互补：那道门槛只拦长度下限、常见弱口令与键盘序；这里给出可写进巡检报告的
    强度判断（例如 12 位纯小写能通过门槛，但只有 1 类字符，仍算弱）。
    字符类别：大写 / 小写 / 数字 / 符号（非字母数字）。
    """
    text = password or ""
    classes = sum((
        any(ch.islower() for ch in text),
        any(ch.isupper() for ch in text),
        any(ch.isdigit() for ch in text),
        any(not ch.isalnum() for ch in text),
    ))
    return len(text) < 12 or classes < 3


# 日志白名单永远不能落的敏感目录：与这些目录存在任意包含关系都拒绝。
SENSITIVE_LOG_DIRS = (
    "/etc", "/root", "/proc", "/sys", "/dev", "/run", "/boot",
    "/var/lib", "/var/backups",
)

# 只允许精确相等的系统关键目录（/usr 下的常规日志目录仍可用）
SYSTEM_LOG_DIRS = ("/", "/usr")


def log_dir_reason(path: str) -> str | None:
    """把 ``path`` 当日志白名单目录是否安全；不安全时返回中文原因，安全返回 None。

    日志接口只要求登录（公网只读模式也可用），所以白名单本身就是读取边界：
    一旦把 /etc/ssh、/root/.ssh、面板配置目录放进去，只读用户就能读到私钥、
    密码哈希与 Agent 令牌。判定基于 realpath，尾随斜杠、``..``、符号链接都绕不过。

    这个函数是**唯一判定处**：写配置时（``boot.set_pref_with_check``）与配置
    导入时（``/api/panel/config/import``）都要调用，日志读取时还要再兜一层，
    避免任何一条写入路径漏掉。
    """
    real = os.path.realpath(os.path.abspath(path))
    if any(part.startswith(".") for part in real.split(os.sep) if part):
        return f"不能把隐藏目录加入日志白名单：{real}"
    for probe in SENSITIVE_LOG_DIRS:
        sensitive = os.path.realpath(probe)
        if (real == sensitive or real.startswith(sensitive + os.sep)
                or sensitive.startswith(real + os.sep)):
            return f"不能把 {real} 加入日志白名单：它与敏感目录 {probe} 存在包含关系"
    for probe in SYSTEM_LOG_DIRS:
        if real == os.path.realpath(probe):
            return f"不能把系统关键目录加入日志白名单：{probe}"
    return None


def work_tmp_dir(config_path: str) -> str:
    """进程级临时目录的选址：优先数据盘，避免 /tmp 是 tmpfs 时吃内存。

    ``SERVERPANEL_TMP`` 可显式覆盖（容器里把它指到挂载卷即可）。
    """
    override = os.environ.get("SERVERPANEL_TMP")
    if override:
        return override
    root_base = "/var/lib/serverpanel"
    try:
        if os.geteuid() == 0 or os.access(root_base, os.W_OK):
            return os.path.join(root_base, "tmp")
    except AttributeError:  # pragma: no cover - 非 POSIX
        pass
    return os.path.join(os.path.dirname(os.path.abspath(config_path)), "tmp")


def ensure_workdir(config_path: str, max_age_seconds: int = 24 * 3600) -> str:
    """把 ``tempfile`` 的默认目录挪到数据盘，并清掉上次进程被杀留下的残留。

    为什么不是小事：Starlette 解析 multipart 时会把超过 1MB 的上传落到
    ``tempfile``；容器 / 云镜像的 ``/tmp`` 常常是 tmpfs（内存）。一次 2GB 的
    上传先在内存盘落一份、再写到目标盘，直接把内存打满并被 OOM-kill——
    而被杀掉的恰恰是面板自己。挪到数据盘后，最坏结果是 ENOSPC（有明确报错），
    而不是整机失稳。

    失败时保持系统默认目录并如实返回——不因为临时目录建不出来就拒绝启动。
    """
    import shutil
    import tempfile
    import time

    base = work_tmp_dir(config_path)
    try:
        os.makedirs(base, mode=0o700, exist_ok=True)
    except OSError:
        return tempfile.gettempdir()
    tempfile.tempdir = base

    cutoff = time.time() - max_age_seconds
    try:
        for name in os.listdir(base):
            path = os.path.join(base, name)
            try:
                if os.path.getmtime(path) >= cutoff:
                    continue
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    os.unlink(path)
            except OSError:
                continue
    except OSError:
        pass
    return base
