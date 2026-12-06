"""系统命令执行封装。

所有命令都在独立子进程中执行，附带超时保护与输出长度限制，
避免某条命令把服务拖死：

- **超时杀整组**：``shell=True`` 时命令经 sh 执行，管道会 fork 出孙进程；
  只 kill 直接子进程会让 ``find /`` / ``du`` 之类的重活继续在后台跑。
  因此 POSIX 下用独立会话启动，超时后 ``killpg`` 整组。
- **输出有上限**：超过 ``MAX_OUTPUT`` 的部分继续读出丢弃（不缓冲），
  而不是先 ``communicate()`` 全量进内存再切片——后者遇到 ``cat`` 大文件
  或 ``yes`` 会直接把面板 OOM 掉。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shlex
import shutil
import signal
import subprocess
import threading
from dataclasses import dataclass

MAX_OUTPUT = 512 * 1024  # 单次命令最多回传 512KB
READ_CHUNK = 64 * 1024


@dataclass
class Result:
    code: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.code == 0

    @property
    def text(self) -> str:
        return self.out if self.out.strip() else self.err


def which(binary: str) -> str | None:
    return shutil.which(binary)


def available(binary: str) -> bool:
    return shutil.which(binary) is not None


def _kill_tree(proc: asyncio.subprocess.Process) -> None:
    """强杀子进程及其进程组（POSIX）；失败/已退出时静默。"""
    with contextlib.suppress(ProcessLookupError, OSError):
        if os.name == "posix":
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:  # pragma: no cover - 非 POSIX 平台没有进程组语义
            proc.kill()


async def _terminate(proc: asyncio.subprocess.Process) -> None:
    """杀整组并等它真的退出；超时与取消两条路径共用。

    取消路径上外层可能再次取消（关停超时），所以抑制列表里也含
    ``CancelledError``：这里只负责"不因为等待回收而卡住关停"，取消信号本身
    由调用方 ``raise`` 继续向上传播。
    """
    _kill_tree(proc)
    with contextlib.suppress(ProcessLookupError, OSError, asyncio.TimeoutError,
                             asyncio.CancelledError):
        await asyncio.wait_for(proc.wait(), timeout=3)


async def _read_capped(stream: asyncio.StreamReader | None) -> bytes:
    """读取流并最多保留 ``MAX_OUTPUT`` 字节。

    超限后仍继续读取到 EOF，只是不再累积：不读会把子进程堵在写管道上，
    导致它无法退出，超时保护也就失去了意义。
    """
    if stream is None:
        return b""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await stream.read(READ_CHUNK)
        if not chunk:
            break
        if total < MAX_OUTPUT:
            chunks.append(chunk[: MAX_OUTPUT - total])
        total += len(chunk)
    return b"".join(chunks)


# ---------------------------------------------------------------- 并发闸门（2.1）
# 昂贵命令（全盘扫描 / 打包 / 容器与包管理）与廉价命令分开限流：5 个标签页同时
# 打开存储页，不应该 fork 出 5 个 du 把磁盘 I/O 打满，也不该让 /healthz 跟着超时。
#
# 放在 shell.run 里而不是再加一层 exec.py：它已经是全仓唯一的命令出口，
# 多一个模块只是多一次转发（同一语义只许一处实现）。
HEAVY_BINARIES = frozenset({
    "du", "find", "tar", "zip", "unzip", "7z", "rclone", "rsync", "dd",
    "docker", "podman", "apt", "apt-get", "dpkg", "journalctl", "dmesg",
    "smartctl", "pg_dump", "mysqldump", "sqlite3",
})
CHEAP_LIMIT = 8      # systemctl status / ls / cat 这类
HEAVY_LIMIT = 2      # du / find / tar / docker
QUEUE_TIMEOUT = 15.0  # 昂贵命令排队上限：宁可明确拒绝，不要无声挂住请求


class _Gate:
    def __init__(self) -> None:
        self.cheap = asyncio.Semaphore(CHEAP_LIMIT)
        self.heavy = asyncio.Semaphore(HEAVY_LIMIT)
        self.inflight: dict[str, asyncio.Task] = {}


# Semaphore 与事件循环绑定：测试里每个 asyncio.run 都是新循环，共用会抛
# "bound to a different event loop"。按循环惰性分配；生产只有一个循环。
_GATES: dict[int, _Gate] = {}
_GATES_LOCK = threading.Lock()


def _gate() -> _Gate:
    key = id(asyncio.get_running_loop())
    with _GATES_LOCK:
        gate = _GATES.get(key)
        if gate is None:
            gate = _Gate()
            _GATES[key] = gate
        return gate


def _is_heavy(args: list[str]) -> bool:
    return bool(args) and os.path.basename(args[0]) in HEAVY_BINARIES


async def run(
    cmd: str | list[str],
    timeout: float = 30,
    shell: bool = False,
    cwd: str | None = None,
    env: dict | None = None,
    stdin: bytes | None = None,
    dedupe_key: str | None = None,
) -> Result:
    """执行命令并返回结果，超时返回 code=-1。

    ``dedupe_key`` 非空时启用 single-flight：同一个 key 的并发调用共享一次执行
    （例如 5 个标签页同时请求 ``du /srv``，只 fork 一次）。key 由调用方按语义给
    （通常是 ``f"du:{path}"``），30 秒内的重复请求直接复用结果。
    """
    if isinstance(cmd, str) and not shell:
        args: list[str] = shlex.split(cmd)
    elif isinstance(cmd, str):
        args = [cmd]
    else:
        args = list(cmd)

    if not shell and not args:
        return Result(-1, "", "空命令")
    if not shell and not shutil.which(args[0]) and not os.path.exists(args[0]):
        return Result(127, "", f"命令不存在: {args[0]}")

    gate = _gate()
    if dedupe_key:
        task = gate.inflight.get(dedupe_key)
        if task is None:
            task = asyncio.create_task(
                _guarded(args, timeout=timeout, shell=shell, cwd=cwd, env=env,
                         stdin=stdin, heavy=_is_heavy(args)))
            gate.inflight[dedupe_key] = task
            task.add_done_callback(
                lambda _task, key=dedupe_key, g=gate: g.inflight.pop(key, None))
        # shield：某个等待者断开（取消）不应连坐其他正在等同一结果的请求
        return await asyncio.shield(task)

    return await _guarded(args, timeout=timeout, shell=shell, cwd=cwd, env=env,
                          stdin=stdin, heavy=_is_heavy(args))


async def _guarded(args: list[str], *, timeout: float, shell: bool, cwd: str | None,
                   env: dict | None, stdin: bytes | None, heavy: bool) -> Result:
    """拿闸门 → 执行 → 释放。昂贵命令额外限制排队时间。"""
    gate = _gate()
    if not heavy:
        async with gate.cheap:
            return await _run_now(args, timeout=timeout, shell=shell, cwd=cwd,
                                  env=env, stdin=stdin)
    try:
        await asyncio.wait_for(gate.heavy.acquire(), QUEUE_TIMEOUT)
    except asyncio.TimeoutError:
        return Result(-1, "", f"系统繁忙：同类命令排队超过 {QUEUE_TIMEOUT:g} 秒，请稍后重试")
    try:
        return await _run_now(args, timeout=timeout, shell=shell, cwd=cwd,
                              env=env, stdin=stdin)
    finally:
        gate.heavy.release()


async def _run_now(args: list[str], *, timeout: float, shell: bool, cwd: str | None,
                   env: dict | None, stdin: bytes | None) -> Result:
    """真正的执行体（原 run() 的主体，未改动语义）。"""
    kwargs = dict(stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    if stdin is not None:
        # 必须显式建管道：不设 stdin 时子进程继承面板自身的 stdin（systemd 下是
        # /dev/null），传进来的内容会被**静默丢弃**。crontab 写入（crontab -）
        # 正是靠这条管道，缺了它等于安装空 crontab，是数据丢失级缺陷。
        kwargs["stdin"] = asyncio.subprocess.PIPE
    if os.name == "posix":
        # 独立会话 = 独立进程组，超时可以整组清理（含管道里的孙进程）
        kwargs["start_new_session"] = True
    if cwd:
        kwargs["cwd"] = cwd
    if env:
        kwargs["env"] = {**os.environ, **env}

    try:
        if shell:
            spawning = asyncio.create_subprocess_shell(args[0], **kwargs)
        else:
            spawning = asyncio.create_subprocess_exec(*args, **kwargs)
        # spawn 本身也可能挂住（多线程 fork 在 PRoot 上有持锁风险），
        # 必须一并纳入超时保护，否则 wait_for 的超时永远轮不到
        proc = await asyncio.wait_for(spawning, timeout=min(timeout, 15))
    except asyncio.TimeoutError:
        return Result(-1, "", "子进程创建超时")
    except (OSError, ValueError) as exc:
        return Result(-1, "", f"无法启动命令: {exc}")

    async def _collect() -> tuple[bytes, bytes]:
        if stdin is not None and proc.stdin is not None:
            with contextlib.suppress(BrokenPipeError, ConnectionResetError, OSError):
                proc.stdin.write(stdin)
                await proc.stdin.drain()
            with contextlib.suppress(BrokenPipeError, ConnectionResetError, OSError):
                proc.stdin.close()
        out, err = await asyncio.gather(
            _read_capped(proc.stdout), _read_capped(proc.stderr))
        await proc.wait()
        return out, err

    try:
        out, err = await asyncio.wait_for(_collect(), timeout=timeout)
    except asyncio.TimeoutError:
        await _terminate(proc)
        return Result(-1, "", f"命令执行超时（{timeout:g}s）")
    except asyncio.CancelledError:
        # 取消（面板关停 / 升级重启 / 外层 wait_for 到期 / 客户端断开）不是正常
        # 退出：子进程跑在独立会话里（start_new_session），放弃等待它**不会**死，
        # 只会变成孤儿继续吃 I/O——`du -x /`、`find /` 全盘扫描尤其明显，
        # 每次重启漏几个，长期运行就攒成 I/O 雪崩。这里必须整组回收再上抛取消。
        await _terminate(proc)
        raise

    return Result(
        proc.returncode or 0,
        out.decode("utf-8", "replace")[:MAX_OUTPUT],
        err.decode("utf-8", "replace")[:MAX_OUTPUT],
    )


def run_sync(cmd: str | list[str], timeout: float = 30) -> Result:
    """同步版本，用于启动阶段等无法 await 的场景。"""
    args = shlex.split(cmd) if isinstance(cmd, str) else list(cmd)
    if not args or not shutil.which(args[0]):
        return Result(127, "", f"命令不存在: {args[0] if args else ''}")
    try:
        # 同样用独立进程组 + 超时整组清理（subprocess.run 的超时只杀 sh 本身）
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                start_new_session=(os.name == "posix"))
    except (OSError, ValueError) as exc:
        return Result(-1, "", str(exc))
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        with contextlib.suppress(OSError, ValueError):
            out, err = proc.communicate(timeout=3)
        return Result(-1, "", f"命令执行超时（{timeout:g}s）")
    return Result(
        proc.returncode,
        out.decode("utf-8", "replace")[:MAX_OUTPUT],
        err.decode("utf-8", "replace")[:MAX_OUTPUT],
    )
