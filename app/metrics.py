"""性能数据采集：CPU / 内存 / 磁盘 / 网络 / 负载 / 温度。"""

from __future__ import annotations

import platform
import socket
import threading
import time
from collections import deque

import psutil

HISTORY_SIZE = 120


class MetricsSampler:
    """周期性采样并维护一段历史，供前端图表初始化时回填。"""

    def __init__(self) -> None:
        # RLock：sample() 串行化后内部还要写 history（同一把锁）
        self._lock = threading.RLock()
        self._last: tuple[float, object, object] | None = None
        self._sample_count = 0
        self._cached_threads = 0
        self._cached_processes = 0
        self._cached_boot = 0.0
        # Android / PRoot 等环境可能屏蔽 /sys/block、/proc/net/dev，
        # 对应计数器读不到时降级为 0 并在快照里标记 io_limited
        self._io_limited = False
        self._last_energy: tuple[float, float] | None = None
        self._power_w: float | None = None
        self.history: deque[dict] = deque(maxlen=HISTORY_SIZE)
        # 最近一次采样（采集与查询分离：HTTP 读它，不再自己采）
        self._latest: dict | None = None
        # 首次调用只用于初始化基线
        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None, percpu=True)

    @staticmethod
    def _safe(fn, default=None):
        """读系统计数器：Android / PRoot 可能屏蔽对应 /proc、/sys 文件。"""
        try:
            return fn()
        except (OSError, psutil.Error):
            return default

    def _rates(self, now: float) -> dict:
        disk = self._safe(psutil.disk_io_counters)
        net = self._safe(psutil.net_io_counters)
        self._io_limited = disk is None or net is None
        rates = {"disk_read": 0.0, "disk_write": 0.0, "net_sent": 0.0, "net_recv": 0.0}
        last = self._last
        self._last = (now, disk, net)
        if last is None:
            return rates  # 首次采样没有基线
        ts, last_disk, last_net = last
        delta = max(now - ts, 1e-6)
        if disk is not None and last_disk is not None:
            rates["disk_read"] = max(0.0, (disk.read_bytes - last_disk.read_bytes) / delta)
            rates["disk_write"] = max(0.0, (disk.write_bytes - last_disk.write_bytes) / delta)
        if net is not None and last_net is not None:
            rates["net_sent"] = max(0.0, (net.bytes_sent - last_net.bytes_sent) / delta)
            rates["net_recv"] = max(0.0, (net.bytes_recv - last_net.bytes_recv) / delta)
        return rates

    def _power_watts(self, now: float) -> float | None:
        """读 Intel RAPL 能量计数器估算整机功耗（2.0 M2）；读不到返回 None。"""
        try:
            with open("/sys/class/powercap/intel-rapl:0/energy_uj", encoding="ascii") as fh:
                micro = float(fh.read().strip())
        except (OSError, ValueError):
            return None
        last = self._last_energy
        self._last_energy = (now, micro)
        if last is None:
            return self._power_w
        seconds = now - last[0]
        delta = micro - last[1]
        if seconds <= 0 or delta < 0:
            return self._power_w          # 计数器回绕/抖动：保留上一次读数
        self._power_w = round(delta / 1_000_000 / seconds, 1)
        return self._power_w

    def _refresh_slow(self) -> None:
        """刷新代价高的系统级数据（进程表 / 线程数 / 开机时间）。

        进程表遍历在 PRoot/Android 上每个 /proc 访问都是慢调用（实测数秒），
        因此只在第一次和每 10 次采样时刷新；其余采样复用上次结果。
        """
        self._sample_count += 1
        first = self._sample_count == 1
        if not (first or self._sample_count % 10 == 1):
            return
        if self._io_limited and not first:
            return
        try:
            self._cached_processes = len(psutil.pids())
        except (OSError, psutil.Error):
            pass
        boot = self._safe(psutil.boot_time, None)
        if boot:
            self._cached_boot = boot      # 开机时间在进程生命周期内恒定，缓存即可
        try:
            self._cached_threads = sum(
                p.info["num_threads"]
                for p in psutil.process_iter(["num_threads"])
                if p.info["num_threads"]
            )
        except (OSError, psutil.Error):
            pass

    def sample(self, persist: bool = False) -> dict:
        # 采样线程与 HTTP 路由（to_thread）会并发调用：``_last`` 速率基线、
        # psutil.cpu_percent 的进程级状态、能量计数器都会被同时改写，
        # 表现为速率 0/翻倍、CPU 读数跳变。在 to_thread 里串行化成本可忽略。
        with self._lock:
            return self._sample_locked(persist)

    def _sample_locked(self, persist: bool) -> dict:
        now = time.time()
        cpu_total = psutil.cpu_percent(interval=None)
        cpu_per_core = psutil.cpu_percent(interval=None, percpu=True)
        memory = self._safe(psutil.virtual_memory)
        swap = self._safe(psutil.swap_memory)
        rates = self._rates(now)

        # 线程总数需要遍历整个进程表：在 PRoot 上每个 /proc 访问都是 ptrace 慢速
        # 调用，300 进程要数秒——io 受限（Android/PRoot）或首次采样直接跳过，
        # 否则采样线程会饿死整个事件循环（实测教训）。
        self._refresh_slow()

        try:
            load = list(psutil.getloadavg())
        except (AttributeError, OSError):
            load = [0.0, 0.0, 0.0]

        try:
            freq = psutil.cpu_freq()
            cpu_mhz = round(freq.current) if freq else None
        except (AttributeError, OSError):
            cpu_mhz = None

        temps = []
        try:
            for name, entries in (psutil.sensors_temperatures() or {}).items():
                for entry in entries:
                    if entry.current is None:
                        continue
                    temps.append(
                        {"label": entry.label or name, "current": round(entry.current, 1),
                         "high": entry.high, "critical": entry.critical}
                    )
        except (AttributeError, OSError):
            temps = []

        disk_usage = self._safe(lambda: psutil.disk_usage("/"))
        boot = self._cached_boot          # 开机时间已缓存（见 _refresh_slow）
        snapshot = {
            "time": now,
            "io_limited": self._io_limited,
            "cpu": round(cpu_total, 1),
            "cpu_per_core": [round(v, 1) for v in cpu_per_core],
            "cpu_mhz": cpu_mhz,
            "mem": {
                "total": memory.total if memory else 0,
                "used": (memory.total - memory.available) if memory else 0,
                "available": memory.available if memory else 0,
                "percent": round(memory.percent, 1) if memory else 0.0,
                "cached": getattr(memory, "cached", 0) if memory else 0,
            },
            "swap": {
                "total": swap.total if swap else 0,
                "used": swap.used if swap else 0,
                "percent": round(swap.percent, 1) if swap else 0.0,
            },
            "disk": {
                **{k: round(v) for k, v in rates.items() if k.startswith("disk")},
                "total": disk_usage.total if disk_usage else 0,
                "used": disk_usage.used if disk_usage else 0,
                "percent": round(disk_usage.percent, 1) if disk_usage else 0.0,
            },
            "net": {k: round(v) for k, v in rates.items() if k.startswith("net")},
            "load": [round(v, 2) for v in load],
            "uptime": int(now - boot) if boot else 0,
            "processes": self._cached_processes,
            "threads": self._cached_threads,
            "temps": temps,
            "power_w": self._power_watts(now),
        }
        with self._lock:
            self.history.append({
                "t": round(now),
                "cpu": snapshot["cpu"],
                "mem": snapshot["mem"]["percent"],
                "net_recv": snapshot["net"]["net_recv"],
                "net_sent": snapshot["net"]["net_sent"],
                "disk_read": snapshot["disk"]["disk_read"],
                "disk_write": snapshot["disk"]["disk_write"],
            })
        if persist:
            from .metrics_store import store

            store.append(snapshot)
        # 供 HTTP 读接口直接取（采集与查询分离，见 app/snapshot.py 的说明）：
        # 请求不再触发采样，历史与速率基线只由后台采集器写。
        self._latest = snapshot
        return snapshot

    def latest(self) -> tuple[dict, float] | None:
        """最近一次采样快照（**不触发采样**）。返回 ``(快照, 距今秒数)``。"""
        with self._lock:
            if self._latest is None:
                return None
            sampled_at = float(self._latest.get("time") or 0)
            return self._latest, max(0.0, time.time() - sampled_at)

    def history_list(self) -> list[dict]:
        with self._lock:
            return list(self.history)


metrics = MetricsSampler()


_FQDN_CACHE: str | None = None


def _fqdn() -> str:
    """socket.getfqdn 带缓存：它是同步反向 DNS 查询，坏 DNS 环境下能挂数秒，
    而 FQDN 在进程生命周期内基本不变，查一次就够。"""
    global _FQDN_CACHE
    if _FQDN_CACHE is None:
        try:
            _FQDN_CACHE = socket.getfqdn()
        except OSError:
            _FQDN_CACHE = socket.gethostname()
    return _FQDN_CACHE


def basic_info() -> dict:
    """静态系统信息。"""
    uname = platform.uname()
    os_release = {}
    try:
        with open("/etc/os-release", encoding="utf-8") as fh:
            for line in fh:
                if "=" in line:
                    key, _, value = line.strip().partition("=")
                    os_release[key] = value.strip('"')
    except OSError:
        pass

    cpu_model = uname.processor or ""
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as fh:
            for line in fh:
                if line.lower().startswith("model name"):
                    cpu_model = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass

    addresses = []
    try:
        for name, addrs in psutil.net_if_addrs().items():
            for addr in addrs:
                if addr.family == socket.AF_INET and not addr.address.startswith("127."):
                    addresses.append({"interface": name, "address": addr.address})
    except (psutil.Error, OSError):
        pass

    def _safe(fn, default):
        # Android / PRoot 会把内核 PermissionError 直接抛出来（不是 psutil.Error）：
        # basic_info 是首屏依赖，任何一项读不到都不该让整页崩掉
        try:
            return fn()
        except (psutil.Error, OSError):
            return default

    boot = _safe(psutil.boot_time, time.time())
    return {
        "hostname": socket.gethostname(),
        "fqdn": _fqdn(),
        "distro": os_release.get("PRETTY_NAME", uname.system),
        "distro_id": os_release.get("ID", ""),
        "kernel": uname.release,
        "arch": uname.machine,
        "cpu_model": cpu_model or "未知",
        "cpu_cores_physical": _safe(lambda: psutil.cpu_count(logical=False), None),
        "cpu_cores_logical": _safe(lambda: psutil.cpu_count(logical=True), None),
        "mem_total": _safe(lambda: psutil.virtual_memory().total, 0),
        "swap_total": _safe(lambda: psutil.swap_memory().total, 0),
        "boot_time": int(boot),
        "uptime": int(time.time() - boot),
        "user": _safe(lambda: psutil.Process().username(), "-"),
        "python": platform.python_version(),
        "addresses": addresses,
        "is_root": psutil.Process().username() == "root",
    }


def top_processes(limit: int = 15, sort: str = "cpu") -> list[dict]:
    """概览页的 Top N 进程：从后台快照取，不再自己扫一遍进程表（2.1）。

    原实现每次请求都 ``process_iter`` 全表——它和「进程」页的列表接口是同一份
    数据、同一种开销，只是字段少一点。现在两者共用后台快照，概览页多一个
    标签页不再多一份系统调用。
    """
    from .snapshot import snapshots

    got = snapshots.processes()
    if got is None:
        return []
    rows, _age = got
    key = {"cpu": "cpu", "mem": "mem", "rss": "rss", "pid": "pid"}.get(sort, "cpu")
    selected = sorted(rows, key=lambda row: row.get(key, 0), reverse=(key != "pid"))
    fields = ("pid", "name", "user", "cpu", "mem", "rss", "status", "create_time", "cmdline")
    return [{field: row.get(field) for field in fields} for row in selected[:limit]]
