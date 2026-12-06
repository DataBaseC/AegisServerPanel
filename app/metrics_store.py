"""指标持久化（2.0 M2 / 2.1 分层）：SQLite 存采样，按范围降采样查询。

设计要点：

- **零新增依赖**：sqlite3 是标准库；单文件落在配置目录旁（``metrics.db``），
  可用 ``SERVERPANEL_METRICS_DB`` 覆盖（测试/多实例）。
- **分层归档（2.1）**：2 秒原始样本 + 1 分钟 / 1 小时两级 rollup（存**和**与
  计数，查询时再除）。365 天窗口原来要对千万行 ``GROUP BY``（十几秒、临时表
  落盘），现在只查 1 小时表（约 1.7 万行）。
- **保留策略分层**：原始 30 天、1 分钟 400 天、1 小时 2 年；删除后
  ``incremental_vacuum``，文件不再只增不减。
- **升级平滑**：rollup 表从升级时刻开始积累；对应窗口没有 rollup 数据时
  ``query`` 会回落查原始表，历史曲线不会在升级后突然断掉。
- **可降级**：任何 SQLite 错误都只让"历史持久化"失效，采样与实时接口不受影响。
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import threading
import time
from pathlib import Path

# range 键 -> (窗口秒数, 聚合桶秒数, 数据源表)
RANGES = {
    "1h": (3600, 10, "samples"),
    "1d": (86400, 60, "samples"),
    "30d": (30 * 86400, 3600, "rollup_1m"),
    "365d": (365 * 86400, 86400, "rollup_1h"),
}

# 分层保留：原始 7 天；1 分钟 400 天；1 小时 2 年。
#
# 原始采样从 30 天改为 7 天（2.1 迭代 D 实测）：86400 行/2天 ≈ 12.8MB，
# 30 天就是约 190MB——对一个装在 /etc 旁边的面板来说太重了。而原始采样
# 只服务 "1h" 与 "1d" 两条曲线（1d 窗口正好 1 天），30d/365d 早就走
# rollup_1m / rollup_1h，所以 7 天足够，库里省下约 145MB。
RETENTION = {
    "samples": 7 * 86400,
    "rollup_1m": 400 * 86400,
    "rollup_1h": 2 * 365 * 86400,
}

# 指标列（顺序与 INSERT 一致）；temp 额外用 n_temp 计数，避免"没有温度"被平均成 0°C
METRIC_COLUMNS = (
    "cpu", "mem", "swap", "disk", "disk_read", "disk_write",
    "net_sent", "net_recv", "load1", "temp",
)

# 查询结果缓存 TTL（秒）。键只有 4 个，缓存的是「一次聚合查询的结果」。
#
# 为什么需要（2.1 迭代 E 实测）：90MB / 30 万行原始 + 57 万行 rollup 的真实库上，
# 单次 30d 查询 37ms 尚可，但 8 个标签页同时切到 30d 时实测最慢 705ms——
# 每个并发各开一个只读连接扫 4.3 万行，CPU 互相抢。历史曲线以秒级刷新，
# 同一范围几百毫秒内重复计算纯属浪费。
# 1h 桶只有 10 秒，缓存不能超过半桶；长窗口数据变化慢，60 秒足够。
_QUERY_CACHE_TTL = {"1h": 5, "1d": 30, "30d": 60, "365d": 60}


class MetricsStore:
    """单连接 + 互斥锁的轻量 SQLite 存储（写少读少，够用）。"""

    def __init__(self, path: str | Path | None = None) -> None:
        env = os.environ.get("SERVERPANEL_METRICS_DB")
        if path is None and env:
            path = env
        if path is None:
            from .config import config

            path = Path(config.path).parent / "metrics.db"
        self.path = Path(path)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._broken = False
        self._broken_at = 0.0
        self._last_prune = 0.0
        # 查询缓存：range_key -> (monotonic 时间戳, 结果列表)。结果按约定只读，
        # 调用方（/api/system/history）只做序列化，不改列表内容。
        self._cache: dict[str, tuple[float, list[dict]]] = {}
        self._key_locks: dict[str, threading.Lock] = {}
        self._cache_lock = threading.Lock()
        # 只读连接的 URI（2.1 迭代 E）：不能手拼 ``file:{path}?mode=ro``——
        # 路径里有 ``#`` 或 ``?`` 时 SQLite 会把它当 URI 分隔符截断，于是查询
        # 打开的是另一个（不存在的）文件，拿不到表就直接回落成「无数据」，
        # 历史曲线永久空白且没有任何报错。as_uri() 会做百分号编码。
        try:
            self._ro_uri = self.path.resolve().as_uri() + "?mode=ro"
        except (OSError, ValueError):
            self._ro_uri = f"file:{self.path}?mode=ro"
        self._open()

    def _open(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=5)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            # 增量回收：删除历史后把空闲页还给文件系统（旧库需要 VACUUM 才切换，
            # 但不设这个 PRAGMA 就永远不会生效）
            conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS samples ("
                " ts INTEGER PRIMARY KEY,"
                " cpu REAL, mem REAL, swap REAL, disk REAL,"
                " disk_read REAL, disk_write REAL,"
                " net_sent REAL, net_recv REAL,"
                " load1 REAL, temp REAL)"
            )
            for table in ("rollup_1m", "rollup_1h"):
                conn.execute(
                    f"CREATE TABLE IF NOT EXISTS {table} ("
                    " ts INTEGER PRIMARY KEY,"
                    " cpu_sum REAL, mem_sum REAL, swap_sum REAL, disk_sum REAL,"
                    " disk_read_sum REAL, disk_write_sum REAL,"
                    " net_sent_sum REAL, net_recv_sum REAL,"
                    " load1_sum REAL, temp_sum REAL,"
                    " n INTEGER NOT NULL DEFAULT 0,"
                    " n_temp INTEGER NOT NULL DEFAULT 0)"
                )
            self._conn = conn
        except (sqlite3.Error, OSError):
            self._broken = True
            self._broken_at = time.time()
            self._conn = None

    def _retry_open(self) -> None:
        """磁盘满/临时锁不是永久故障：标记 broken 后每 5 分钟重试一次打开。

        原实现一次错误就永久停写，直到进程重启，用户只能看到历史曲线断在某一刻。
        """
        if not self._broken:
            return
        if time.time() - self._broken_at < 300:
            return
        self._broken = False
        self._open()

    def append(self, snapshot: dict) -> None:
        """写入一条采样（同时更新两级 rollup）；失败只标记存储不可用，不抛异常。"""
        if self._conn is None:
            if not self._broken:
                self._open()      # close() 之后（lifespan 重启/测试复用）重新打开
            self._retry_open()
        if self._broken or self._conn is None:
            return
        mem = snapshot.get("mem") or {}
        swap = snapshot.get("swap") or {}
        disk = snapshot.get("disk") or {}
        net = snapshot.get("net") or {}
        temps = snapshot.get("temps") or []
        temp = max((t.get("current") or 0) for t in temps) if temps else None
        load = snapshot.get("load") or [0, 0, 0]
        ts = int(snapshot.get("time") or time.time())
        values = {
            "cpu": snapshot.get("cpu"), "mem": mem.get("percent"),
            "swap": swap.get("percent"), "disk": disk.get("percent"),
            "disk_read": disk.get("disk_read"), "disk_write": disk.get("disk_write"),
            "net_sent": net.get("net_sent"), "net_recv": net.get("net_recv"),
            "load1": load[0] if load else 0, "temp": temp,
        }
        try:
            with self._lock:
                self._conn.execute(
                    "INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (ts, values["cpu"], values["mem"], values["swap"], values["disk"],
                     values["disk_read"], values["disk_write"],
                     values["net_sent"], values["net_recv"],
                     values["load1"], values["temp"]),
                )
                self._bump("rollup_1m", ts - ts % 60, values)
                self._bump("rollup_1h", ts - ts % 3600, values)
                self._conn.commit()
                now = time.time()
                if now - self._last_prune > 3600:
                    self._last_prune = now
                    self.prune_locked(int(now))
        except sqlite3.Error:
            self._broken = True
            self._broken_at = time.time()
            with self._lock:
                with contextlib.suppress(Exception):
                    if self._conn is not None:
                        self._conn.close()
            self._conn = None

    def _bump(self, table: str, bucket: int, values: dict) -> None:
        """把一条样本累加进 rollup 桶（存和与计数；调用方持锁且已提交前）。"""
        sums = ", ".join(f"{column}_sum" for column in METRIC_COLUMNS)
        placeholders = ", ".join("?" for _ in METRIC_COLUMNS)
        updates = ", ".join(
            f"{column}_sum = COALESCE({column}_sum, 0) + COALESCE(excluded.{column}_sum, 0)"
            for column in METRIC_COLUMNS
        )
        n_temp = 1 if values.get("temp") is not None else 0
        sql = (
            f"INSERT INTO {table} (ts, {sums}, n, n_temp) VALUES (?, {placeholders}, 1, ?)"
            f" ON CONFLICT(ts) DO UPDATE SET {updates},"
            f" n = n + 1, n_temp = n_temp + excluded.n_temp"
        )
        params = [bucket] + [values.get(column) for column in METRIC_COLUMNS] + [n_temp]
        self._conn.execute(sql, params)

    def prune_locked(self, now: int) -> None:
        """按分层保留策略删除过期行，并做一次增量回收（调用方持锁）。"""
        self._conn.execute("DELETE FROM samples WHERE ts < ?",
                           (now - RETENTION["samples"],))
        for table in ("rollup_1m", "rollup_1h"):
            self._conn.execute(f"DELETE FROM {table} WHERE ts < ?",
                               (now - RETENTION[table],))
        self._conn.commit()
        with contextlib.suppress(sqlite3.Error):
            self._conn.execute("PRAGMA incremental_vacuum(500)")

    def _range_lock(self, key: str) -> threading.Lock:
        """每个范围一把锁，用来把「同时进来的同一个查询」合并成一次（single-flight）。"""
        with self._cache_lock:
            lock = self._key_locks.get(key)
            if lock is None:
                lock = self._key_locks[key] = threading.Lock()
            return lock

    def query(self, range_key: str) -> list[dict]:
        """按范围返回降采样点；失败/无数据返回空列表（调用方回落到内存历史）。

        带 TTL 缓存与 single-flight：多个标签页同时请求同一范围时只算一次。
        只缓存非空结果——空结果意味着「库里还没有数据」，一旦有数据必须立刻可见。
        """
        key = range_key if range_key in RANGES else "1h"
        ttl = _QUERY_CACHE_TTL.get(key, 5)
        hit = self._cache.get(key)  # 无锁读取安全：dict.get 在 GIL 下是原子的
        if hit is not None and time.monotonic() - hit[0] < ttl:
            return hit[1]
        with self._range_lock(key):
            hit = self._cache.get(key)  # 二次检查：等锁期间别人可能已经算完
            if hit is not None and time.monotonic() - hit[0] < ttl:
                return hit[1]
            points = self._query_uncached(key)
            if points:
                self._cache[key] = (time.monotonic(), points)
            return points

    def _query_uncached(self, range_key: str) -> list[dict]:
        """真正的聚合查询（不做缓存，供 query 与测试直接调用）。"""
        window, bucket, source = RANGES.get(range_key, RANGES["1h"])
        if not self.path.exists():
            return []
        since = int(time.time()) - window

        if source == "samples":
            rows = self._query_samples(bucket, since)
        else:
            # 升级平滑：rollup 还没积累到该窗口时回落原始表（旧库历史不丢）
            rows = self._query_rollup(source, bucket, since) or \
                self._query_samples(bucket, since)

        points = []
        for row in rows:
            if row[0] is None:
                continue
            points.append({
                "time": row[0],
                "cpu": _round(row[1]),
                "mem": _round(row[2]),
                "swap": _round(row[3]),
                "disk": _round(row[4]),
                "disk_read": _round(row[5]),
                "disk_write": _round(row[6]),
                "net_sent": _round(row[7]),
                "net_recv": _round(row[8]),
                "load1": _round(row[9]),
                "temp": _round(row[10]),
            })
        return points

    def _read_only(self, sql: str, params: tuple):
        """只读连接 + 独立连接：聚合不能被写入锁挡住（否则采样出现空洞）。"""
        try:
            conn = sqlite3.connect(self._ro_uri, uri=True, timeout=2)
            try:
                return conn.execute(sql, params).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            return []

    def _query_samples(self, bucket: int, since: int) -> list:
        sql = (
            "SELECT (ts / ?) * ? AS t, AVG(cpu), AVG(mem), AVG(swap), AVG(disk),"
            " AVG(disk_read), AVG(disk_write), AVG(net_sent), AVG(net_recv),"
            " AVG(load1), AVG(temp)"
            " FROM samples WHERE ts >= ? GROUP BY t ORDER BY t"
        )
        return self._read_only(sql, (bucket, bucket, since))

    def _query_rollup(self, table: str, bucket: int, since: int) -> list:
        """rollup 存的是"和"，查询时除以计数；温度按 n_temp 单独平均。"""
        sql = (
            "SELECT (ts / ?) * ? AS t,"
            " SUM(cpu_sum) / NULLIF(SUM(n), 0),"
            " SUM(mem_sum) / NULLIF(SUM(n), 0),"
            " SUM(swap_sum) / NULLIF(SUM(n), 0),"
            " SUM(disk_sum) / NULLIF(SUM(n), 0),"
            " SUM(disk_read_sum) / NULLIF(SUM(n), 0),"
            " SUM(disk_write_sum) / NULLIF(SUM(n), 0),"
            " SUM(net_sent_sum) / NULLIF(SUM(n), 0),"
            " SUM(net_recv_sum) / NULLIF(SUM(n), 0),"
            " SUM(load1_sum) / NULLIF(SUM(n), 0),"
            " SUM(temp_sum) / NULLIF(SUM(n_temp), 0)"
            f" FROM {table} WHERE ts >= ? GROUP BY t ORDER BY t"
        )
        return self._read_only(sql, (bucket, bucket, since))

    @property
    def healthy(self) -> bool:
        """存储是否可用（`/readyz` 用）：打不开/写坏时为 False，但服务照常跑。"""
        return self._conn is not None and not self._broken

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                with contextlib.suppress(Exception):
                    self._conn.close()
                self._conn = None
        # 关库后缓存必须作废：同一对象再 reopen（测试复用 / lifespan 重启）时
        # 旧结果会让新库看起来"有数据但其实没有"
        with self._cache_lock:
            self._cache.clear()


def _round(value) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None


store = MetricsStore()
