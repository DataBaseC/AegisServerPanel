"""快捷设置：统一的可调参数模型（读写 ``config.json`` 的 ``prefs`` 命名空间）。

设计要点：

- **单一真相源**：所有可调参数在这里定义一次（默认值、范围、生效方式），
  消费方（``auth`` / ``apps`` / ``manage`` / 路由）通过 ``prefs.get()`` 读取，
  不在各自模块里散落常量。
- **与既有顶层键双向兼容**：``trust_proxy`` / ``allowed_origins`` / ``log_dirs``
  历史上是顶层键（``config.py`` 有对应 property，``log_routes`` / ``auth`` 直接读），
  这里读写时同步维护，避免出现"两套真相"。
- **热加载**：每次读取都走 ``config.reload_if_changed()``（mtime 判定），
  外部命令或界面改完立即生效，无需重启面板。
- **越界即拒绝**：非法值抛 ``PrefsError``（调用方翻成 HTTP 400），不做静默兜底。
"""

from __future__ import annotations

import ipaddress
import os
import re
import time
import urllib.parse
from typing import Any, Callable

from .config import config

# ---------------------------------------------------------------- 参数定义

# 生效方式：immediate 立即 / new-session 仅对新会话 / restart 需重启面板
EFFECT_IMMEDIATE = "immediate"
EFFECT_NEW_SESSION = "new-session"
EFFECT_RESTART = "restart"

ORIGIN_RE = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?$")
LOG_EXT_HINT = (".log", ".txt", ".out", ".err")

MIN_LOG_BYTES = 256 * 1024
MAX_LOG_BYTES = 256 * 1024 * 1024

# 回收站水位默认阈值（1.6.0 U3）：1 GiB。U1 的安全巡检也读这个值，
# 因此放在模块级常量里，避免两处各写一个魔数后漂移。
TRASH_MAX_BYTES_DEFAULT = 1024 ** 3


class PrefsError(ValueError):
    """参数不合法或不被允许。"""


def _int_range(low: int, high: int, unit: str = "") -> Callable[[Any], int]:
    def check(value: Any) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise PrefsError(f"必须是整数{'（单位：' + unit + '）' if unit else ''}")
        if not low <= number <= high:
            raise PrefsError(f"需要在 {low} ~ {high} 之间{'（单位：' + unit + '）' if unit else ''}")
        return number

    return check


def _float_range(low: float, high: float, unit: str = "") -> Callable[[Any], float]:
    def check(value: Any) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise PrefsError(f"必须是数字{'（单位：' + unit + '）' if unit else ''}")
        if not low <= number <= high:
            raise PrefsError(f"需要在 {low} ~ {high} 之间"
                             f"{'（单位：' + unit + '）' if unit else ''}")
        return number

    return check


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on", "是"):
            return True
        if lowered in ("0", "false", "no", "off", "否"):
            return False
    raise PrefsError("需要是 true / false")


def _origins(value: Any) -> list[str]:
    if isinstance(value, str):
        items = [line.strip() for line in value.splitlines() if line.strip()]
    elif isinstance(value, list):
        items = [str(item).strip() for item in value if str(item).strip()]
    else:
        raise PrefsError("需要是 origin 列表")
    result = []
    for item in items:
        normalized = item.rstrip("/")
        if not ORIGIN_RE.match(normalized):
            raise PrefsError(f"不是合法来源（形如 http://host:port）：{item}")
        if normalized not in result:
            result.append(normalized)
    if len(result) > 20:
        raise PrefsError("来源最多 20 条")
    return result


def _log_dirs(value: Any) -> list[str]:
    if isinstance(value, str):
        items = [line.strip() for line in value.splitlines() if line.strip()]
    elif isinstance(value, list):
        items = [str(item).strip() for item in value if str(item).strip()]
    else:
        raise PrefsError("需要是目录列表")
    result = []
    for item in items:
        if not item.startswith("/") and not os.path.isabs(item):
            raise PrefsError(f"必须是绝对路径：{item}")
        normalized = os.path.realpath(os.path.abspath(item))
        if normalized == os.path.dirname(normalized):  # 文件系统根
            raise PrefsError("不能把文件系统根目录加入日志白名单")
        if not os.path.isdir(normalized):
            # 也覆盖 /etc/shadow 这类"存在但是文件"的输入，错误信息比"目录不存在"更准确
            raise PrefsError(f"不是已存在的目录：{item}")
        if normalized not in result:
            result.append(normalized)
    if not result:
        raise PrefsError("至少保留一个日志目录")
    if len(result) > 20:
        raise PrefsError("日志目录最多 20 条")
    return result


def _roots_impl(value: Any, what: str) -> list[str]:
    """目录白名单的公共实现（2.1 抽出）：绝对路径、realpath 规范化、允许为空。

    拒绝文件系统根与超过 20 条——根目录进白名单等于把自己的护栏拆掉，
    文案由调用方给出（"文件写白名单" / "文件读白名单"），避免读根报出写根的错。
    """
    if isinstance(value, str):
        items = [line.strip() for line in value.splitlines() if line.strip()]
    elif isinstance(value, (list, tuple)):
        items = [str(item).strip() for item in value if str(item).strip()]
    else:
        raise PrefsError("需要是目录列表")
    result: list[str] = []
    for item in items:
        if not os.path.isabs(item):
            raise PrefsError(f"必须是绝对路径：{item}")
        try:
            normalized = os.path.realpath(os.path.abspath(item))
        except (OSError, ValueError) as exc:
            raise PrefsError(f"路径不合法：{item}（{exc}）")
        if normalized == os.path.dirname(normalized):  # 文件系统根
            raise PrefsError(f"不能把文件系统根目录加入{what}")
        if normalized not in result:
            result.append(normalized)
    if len(result) > 20:
        raise PrefsError(f"{what}最多 20 条")
    return result


def _write_roots(value: Any) -> list[str]:
    """文件写根白名单（2.0.1 P0）：operator 只允许写入这些根目录之内的路径。

    默认空 = operator 没有任何可写根，文件写操作全被拒（只有 admin 能写）。
    单密码模式（``config.has_users`` 为 False）下该项不参与判定。

    与 ``security.log_dirs`` 的区别：这里**不**在配置层剔除敏感目录。
    固定禁区（面板配置目录 / 面板代码根 / 路径中含 ``.ssh`` 或 ``.gnupg``）
    由 ``file_routes`` 在写盘时对**任何角色**无条件拒绝，改配置也绕不过去，
    因此没必要在保存时把管理员配的合法根误伤掉。
    """
    return _roots_impl(value, "文件写白名单")


def _read_roots(value: Any) -> list[str]:
    """文件读根白名单（2.1 P0）：与写根同构，作用于读/列表/下载/搜索/打包/解压源。"""
    return _roots_impl(value, "文件读白名单")


def _webhook_url(value: Any) -> str:
    """Webhook 地址：留空表示关闭；否则必须是 http/https 且带主机名。"""
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise PrefsError("需要是 http/https 地址（带主机名），留空表示关闭")
    return text


def _dir_path(value: Any) -> str:
    """目录型参数：留空表示用调用方默认值；否则必须是绝对路径且已存在或可创建。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if not os.path.isabs(text):
        raise PrefsError(f"必须是绝对路径：{text}")
    normalized = os.path.realpath(os.path.abspath(text))
    if normalized == os.path.dirname(normalized):
        raise PrefsError("不能使用文件系统根目录")
    if os.path.isdir(normalized):
        return normalized
    if not os.path.isdir(os.path.dirname(normalized)):
        raise PrefsError(f"目录不存在，且父目录也不存在：{text}")
    return normalized


def _host(value: Any) -> str:
    text = str(value or "").strip()
    if text in ("0.0.0.0", "::"):
        return text
    try:
        ipaddress.ip_address(text)
    except ValueError:
        raise PrefsError(f"不是合法 IP 地址：{text}（不支持域名，避免启动时解析失败）")
    return text


UI_LOCALES = ("zh-CN", "en-US")


def _locale(value: Any) -> str:
    """界面语言（2.0 M4 i18n）：只接受受支持的 locale 标识。"""
    text = str(value or "").strip()
    if text not in UI_LOCALES:
        raise PrefsError("界面语言只能是：%s" % " / ".join(UI_LOCALES))
    return text


# key -> (默认值, 校验器, 生效方式, 说明)
FIELDS: dict[str, tuple[Any, Callable[[Any], Any], str, str]] = {
    "autostart.apps_enabled": (
        True, _bool, EFFECT_IMMEDIATE,
        "面板启动时是否自动拉起标记了自启的常驻应用",
    ),
    "logs.app_max_bytes": (
        4 * 1024 * 1024, _int_range(MIN_LOG_BYTES, MAX_LOG_BYTES, "字节"),
        EFFECT_IMMEDIATE, "单个常驻应用日志文件的上限，超过后轮转为 .1",
    ),
    "logs.panel_max_bytes": (
        10 * 1024 * 1024, _int_range(MIN_LOG_BYTES, MAX_LOG_BYTES, "字节"),
        EFFECT_IMMEDIATE, "面板自身日志 panel.log 的上限，超过后轮转为 .1",
    ),
    "session.ttl_hours": (
        12, _int_range(1, 168, "小时"), EFFECT_NEW_SESSION,
        "登录会话有效期（滑动续期）；已签发的会话保留原到期时间",
    ),
    # 绝对有效期（2.1）：滑动续期只能延长到"登录时间 + 这个值"，被盗 cookie
    # 不能靠每 12 小时用一次永久续命。改完对**新签发**的会话生效。
    "session.absolute_ttl_hours": (
        168, _int_range(1, 8760, "小时"), EFFECT_NEW_SESSION,
        "会话的绝对有效期（从登录算起，滑动续期也不能越过）；默认 7 天",
    ),
    "session.max_per_user": (
        10, _int_range(1, 100, "个"), EFFECT_IMMEDIATE,
        "同一账号最多保留的并发会话数；超出时踢掉最旧的一个",
    ),
    "security.max_failures": (
        5, _int_range(3, 20, "次"), EFFECT_IMMEDIATE,
        "同一来源 IP 连续失败多少次后锁定",
    ),
    "security.lockout_seconds": (
        60, _int_range(10, 3600, "秒"), EFFECT_IMMEDIATE,
        "锁定时长",
    ),
    "security.trust_proxy": (
        False, _bool, EFFECT_IMMEDIATE,
        "位于可信反向代理之后时开启（开启后按 X-Forwarded-For 最后一跳判定来源）",
    ),
    "security.allowed_origins": (
        [], _origins, EFFECT_IMMEDIATE,
        "反向代理换了域名时的 WebSocket 握手放行来源",
    ),
    "security.log_dirs": (
        ["/var/log"], _log_dirs, EFFECT_IMMEDIATE,
        "日志接口允许读取的目录白名单",
    ),
    "security.trash_max_bytes": (
        TRASH_MAX_BYTES_DEFAULT,
        _int_range(64 * 1024 * 1024, 10 * 1024 ** 3, "字节"),
        EFFECT_IMMEDIATE,
        "回收站占用超过该值后，在安全中心与概览页显示告警",
    ),
    # 文件写根白名单（2.0.1 P0）：operator 角色允许写入的根目录前缀（绝对路径列表）；
    # 默认空 = 只有 admin 能写文件；单密码模式下该项无意义（RBAC 整体旁路）。
    "files.write_roots": (
        [], _write_roots, EFFECT_IMMEDIATE,
        "operator 角色允许写入的根目录前缀（绝对路径列表）；"
        "默认空 = 只有 admin 能写文件；单密码模式下该项无意义",
    ),
    # 单次上传的单个文件上限（2.1 P0）：上传曾是唯一没有体积上限的落盘入口，
    # 一次请求就能把根分区写满。默认 1GiB 与打包/远程拉取的口径保持一致。
    "files.upload_max_bytes": (
        1024 ** 3, _int_range(1024 ** 2, 16 * 1024 ** 3, "字节"), EFFECT_IMMEDIATE,
        "单个上传文件的体积上限（字节）；超过后中断并删除半成品",
    ),
    # 文件读根白名单（2.1 P0）：operator / viewer 允许读取的根目录前缀。
    # 默认空 = 非 admin 一律不能通过文件管理读文件（含列表、下载、搜索、打包）。
    # 修复前的缺口正好相反：写有 write_roots，读**零约束**——operator 一句
    # /api/files/read?path=/etc/shadow 就能把 root 文件带走。
    "files.read_roots": (
        [], _read_roots, EFFECT_IMMEDIATE,
        "operator / viewer 角色允许读取的根目录前缀（绝对路径列表）；"
        "默认空 = 只有 admin 能通过文件管理读文件（列表 / 下载 / 搜索 / 打包）",
    ),
    "notify.webhook_url": (
        "", _webhook_url, EFFECT_IMMEDIATE,
        "事件通知 Webhook 地址（http/https，留空关闭）",
    ),
    "notify.on_task_fail": (
        False, _bool, EFFECT_IMMEDIATE,
        "常用任务执行失败时推送通知",
    ),
    "notify.on_lockout": (
        False, _bool, EFFECT_IMMEDIATE,
        "登录失败触发锁定时推送通知",
    ),
    "terminal.idle_timeout_minutes": (
        30, _int_range(0, 1440, "分钟"), EFFECT_IMMEDIATE,
        "终端无输入多少分钟后自动断开（0 = 不限制）",
    ),
    "terminal.record_sessions": (
        False, _bool, EFFECT_IMMEDIATE,
        "录制终端会话（asciinema v2 JSONL，可在「运维 → 会话录制」回放）",
    ),
    "terminal.record_max_mb": (
        50, _int_range(1, 1024, "MB"), EFFECT_IMMEDIATE,
        "单个会话录制的体积上限，超过后停止录制",
    ),
    "power.save_mode": (
        False, _bool, EFFECT_IMMEDIATE,
        "低功耗模式：性能采样间隔由 2 秒放宽到 10 秒（历史精度相应降低）",
    ),
    "alerts.enabled": (
        False, _bool, EFFECT_IMMEDIATE,
        "阈值告警总开关（需先在通知设置里配置 Webhook）",
    ),
    "alerts.cpu_percent": (
        90, _int_range(0, 100, "%"), EFFECT_IMMEDIATE, "CPU 使用率告警阈值（0 = 关闭）",
    ),
    "alerts.mem_percent": (
        90, _int_range(0, 100, "%"), EFFECT_IMMEDIATE, "内存使用率告警阈值（0 = 关闭）",
    ),
    "alerts.disk_percent": (
        90, _int_range(0, 100, "%"), EFFECT_IMMEDIATE, "磁盘使用率告警阈值（0 = 关闭）",
    ),
    "alerts.temp_c": (
        85, _int_range(0, 150, "°C"), EFFECT_IMMEDIATE, "温度告警阈值（0 = 关闭）",
    ),
    "alerts.load1": (
        8.0, _float_range(0, 1000), EFFECT_IMMEDIATE, "1 分钟负载告警阈值（0 = 关闭）",
    ),
    "alerts.for_seconds": (
        60, _int_range(0, 3600, "秒"), EFFECT_IMMEDIATE, "超过阈值持续多少秒才告警",
    ),
    "alerts.silence_minutes": (
        30, _int_range(1, 1440, "分钟"), EFFECT_IMMEDIATE, "同一指标告警后的静默时长",
    ),
    "listen.host": (
        "0.0.0.0", _host, EFFECT_RESTART,
        "面板监听地址（重启生效）",
    ),
    "listen.port": (
        8787, _int_range(1024, 65535, "端口"), EFFECT_RESTART,
        "面板监听端口（重启生效）",
    ),
    "backup.dir": (
        "", _dir_path, EFFECT_IMMEDIATE,
        "运维备份目录（绝对路径；留空表示 <配置目录>/backups）",
    ),
    "ui.locale": (
        "zh-CN", _locale, EFFECT_IMMEDIATE,
        "界面语言（zh-CN 简体中文 / en-US English）；未翻译的文案回退中文",
    ),
}

# prefs 键 -> config.json 顶层键（历史上存在、且被其它模块直接读取）
LEGACY_KEYS = {
    "security.trust_proxy": "trust_proxy",
    "security.allowed_origins": "allowed_origins",
    "security.log_dirs": "log_dirs",
}


def _defaults() -> dict:
    return {key: (list(value) if isinstance(value, list) else value)
            for key, (value, *_rest) in FIELDS.items()}


def _dig(data: dict, key: str, default: Any) -> Any:
    node: Any = data
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def _plant(data: dict, key: str, value: Any) -> None:
    parts = key.split(".")
    node = data
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value


class Prefs:
    """``config.json`` 中 ``prefs`` 命名空间的读写与校验。"""

    def __init__(self) -> None:
        self._cache: dict[str, Any] | None = None
        self._cache_stamp: tuple[float, int] | None = None

    # ---- 读 ----
    def _stamp(self) -> tuple[float, int]:
        try:
            stat = config.path.stat()
            return (stat.st_mtime, stat.st_size)
        except OSError:
            return (0.0, 0)

    def all(self) -> dict[str, Any]:
        """当前生效值。兼容三种来源：prefs 命名空间 > 顶层 legacy 键 > 默认值。"""
        config.reload_if_changed()
        stamp = self._stamp()
        if stamp == self._cache_stamp and self._cache is not None:
            return dict(self._cache)
        data = config.data if isinstance(config.data, dict) else {}
        node = data.get("prefs") if isinstance(data.get("prefs"), dict) else {}
        values = _defaults()
        for key in FIELDS:
            found = None
            # 取值优先级：扁平顶层键（手工配置/测试更直观）> prefs 命名空间 > legacy 顶层键
            if key in data:
                found = data[key]
            if found is None:
                found = _dig(node, key, None)
            legacy = LEGACY_KEYS.get(key)
            if found is None and legacy and legacy in data:
                found = data[legacy]
            if found is None:
                continue
            check = FIELDS[key][1]
            try:
                values[key] = check(found)
            except PrefsError:
                values[key] = _defaults()[key]  # 配置被手工改坏时回落到默认值，不让面板起不来
        self._cache = values
        self._cache_stamp = stamp
        return dict(values)

    def _invalidate(self) -> None:
        """强制下次读取重新解析。

        ``config.save()`` 在多数场景下 mtime 的秒级精度不足以区分连续两次写入，
        只把缓存戳置空会被 ``stamp == self._cache_stamp`` 短路掉（实测踩过），
        因此这里显式作废缓存。
        """
        self._cache = None  # type: ignore[assignment]
        self._cache_stamp = None

    def get(self, key: str, default: Any = None) -> Any:
        if key not in FIELDS:
            raise KeyError(key)
        return self.all().get(key, default)

    def effect(self, key: str) -> str:
        return FIELDS[key][2]

    def describe(self) -> list[dict]:
        """给前端渲染用的字段说明（含范围与生效方式）。"""
        values = self.all()
        described = []
        for key, (default, _check, effect, note) in FIELDS.items():
            described.append({
                "key": key,
                "value": values[key],
                "default": default,
                "effect": effect,
                "note": note,
            })
        return described

    # ---- 写 ----
    def update(self, patch: dict[str, Any]) -> dict:
        """校验并写入。返回 ``{"changed": {...}, "pending_restart": bool, "values": {...}}``。"""
        if not isinstance(patch, dict) or not patch:
            raise PrefsError("没有需要修改的项")
        unknown = [k for k in patch if k not in FIELDS]
        if unknown:
            raise PrefsError(f"未知设置项：{', '.join(sorted(unknown))}")

        current = self.all()
        changed: dict[str, Any] = {}
        for key, raw in patch.items():
            check = FIELDS[key][1]
            try:
                value = check(raw)
            except PrefsError as exc:
                raise PrefsError(f"{key}: {exc}")
            if value != current[key]:
                changed[key] = value

        if not changed:
            return {"changed": {}, "pending_restart": False, "values": current,
                    "message": "没有变化"}

        config.reload_if_changed()
        data = config.data if isinstance(config.data, dict) else {}
        prefs_node = data.get("prefs")
        if not isinstance(prefs_node, dict):
            prefs_node = {}
            data["prefs"] = prefs_node
        for key, value in changed.items():
            _plant(prefs_node, key, value)
            legacy = LEGACY_KEYS.get(key)
            if legacy:
                data[legacy] = value  # 同步顶层键，保证旧读取路径立即看到新值
        prefs_node["updated_at"] = int(time.time())
        config.data = data
        config.save()
        self._invalidate()
        values = self.all()
        pending = any(FIELDS[key][2] == EFFECT_RESTART for key in changed)
        return {
            "changed": changed,
            "pending_restart": pending,
            "values": values,
            "message": "配置已更新" + ("，部分项需重启面板后生效" if pending else "（立即生效）"),
        }

    # ---- 便捷读取（消费方用，避免到处写 get 的字符串键） ----
    def app_log_limit(self) -> int:
        return int(self.get("logs.app_max_bytes"))

    def panel_log_limit(self) -> int:
        return int(self.get("logs.panel_max_bytes"))

    def session_ttl_seconds(self) -> int:
        return int(self.get("session.ttl_hours")) * 3600

    def session_absolute_ttl_seconds(self) -> int:
        return int(self.get("session.absolute_ttl_hours")) * 3600

    def session_max_per_user(self) -> int:
        return int(self.get("session.max_per_user"))

    def max_failures(self) -> int:
        return int(self.get("security.max_failures"))

    def backup_dir(self, default_dir: str) -> str:
        """备份目录：``backup.dir`` 有值就用它，否则用调用方给的默认目录。"""
        return str(self.get("backup.dir") or "") or default_dir

    def lockout_seconds(self) -> int:
        return int(self.get("security.lockout_seconds"))

    def apps_autostart_enabled(self) -> bool:
        return bool(self.get("autostart.apps_enabled"))


prefs = Prefs()
