"""交互式终端：基于 PTY 的 WebSocket 会话，以及一次性命令执行接口。"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, WebSocket
from pydantic import BaseModel

from .. import recording, shell
from ..audit import AuditEvent, audit
from ..auth import (ROLE_ADMIN, authenticate_ws, extract_token, require_exec_auth,
                    require_internal, session_still_valid, sessions)
from ..config import MODE_INTERNAL, config
from ..prefs import prefs
from ..utils import is_root

# 终端拥有完整 root shell，仅在内网模式开放
router = APIRouter(tags=["terminal"])

# pty/fcntl/termios 仅存在于 POSIX 平台；缺失时保持可导入（服务管理等功能不受影响），
# 终端相关接口在运行时优雅报错，而不是整个进程起不来。
try:
    import fcntl
    import pty
    import struct
    import termios

    HAS_PTY = True
except ImportError:  # pragma: no cover - Windows 开发环境
    HAS_PTY = False


def recent_execs(limit: int = 40) -> list[dict]:
    """最近命令执行记录（面板「Agent 接入」页速览）。

    1.4.0 起改读统一审计管道：重启不丢、可追溯全类型操作。
    """
    return audit.query(action="exec", limit=max(1, min(limit, 100)))


class ExecBody(BaseModel):
    command: str
    cwd: str | None = None
    timeout: float = 60


def _pick_shell() -> str:
    override = os.environ.get("SERVERPANEL_SHELL")
    if override and os.path.exists(override):
        return override
    for candidate in ("/bin/bash", "/usr/bin/bash", "/bin/sh"):
        if os.path.exists(candidate):
            return candidate
    return os.environ.get("COMSPEC", "/bin/sh")  # 非 POSIX 平台的兜底


def _set_winsize(fd: int, rows: int, cols: int) -> None:
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    except OSError:
        pass


async def _pty_write(master: int, data: bytes, timeout: float = 5.0) -> bool:
    """向非阻塞 PTY master 写入，处理缓冲区满（EAGAIN）。

    master 被设成非阻塞后，用户一次粘贴几千行（超过 PTY 输入缓冲）会让
    ``os.write`` 抛 ``BlockingIOError``；原来没有捕获 → 输入任务异常结束 →
    整个会话被收尾逻辑杀掉（正在跑的命令也被 SIGTERM）。这里分段写入并
    在缓冲区满时短暂等待，最多等 ``timeout`` 秒。
    """
    view = memoryview(data)
    deadline = time.monotonic() + timeout
    while view:
        try:
            written = os.write(master, view[:4096])
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.01)
            continue
        except OSError:
            return False
        if written <= 0:
            return False
        view = view[written:]
    return True


def _child_setup() -> None:
    """让 PTY 成为子进程的控制终端，交互式 shell 才能正常工作。"""
    try:
        os.setsid()
    except OSError:
        pass
    try:
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    except OSError:
        pass


@router.get("/api/terminal/info")
async def terminal_info(_session: dict = Depends(require_internal)):
    if not HAS_PTY:
        raise HTTPException(501, "当前平台不支持 PTY 终端")
    return {
        "shell": _pick_shell(),
        "user": os.environ.get("USER") or "root",
        "cwd": os.path.expanduser("~"),
        "cwd_exists": os.path.isdir(os.path.expanduser("~")),
        "is_root": is_root(),
        "active_sessions": sessions.active_count(),
    }


@router.post("/api/terminal/exec")
async def exec_command(body: ExecBody, auth: dict = Depends(require_exec_auth)):
    """执行单条命令并返回输出。

    面板会话与 Agent 令牌都可以调用，用于非交互场景（脚本 / AI Agent 接管）。
    1.4.0 起 Agent 令牌按作用域校验命令（readonly / custom 前缀白名单），
    见 ``app/scopes.py``。
    """
    if not body.command.strip():
        raise HTTPException(400, "命令不能为空")
    if len(body.command) > 64 * 1024:
        raise HTTPException(400, "命令过长（上限 64KB）")
    # 链式比较连 NaN 一起拒：NaN 与任何值比较都是 False，
    # 而 body.timeout <= 0 or body.timeout > 600 这种写法会让 NaN 溜过去
    if not (1 <= body.timeout <= 600):
        raise HTTPException(400, "timeout 需在 1~600 秒之间")
    # 令牌作用域校验（面板会话不限制）
    if auth.get("kind") == "agent":
        from ..scopes import command_allowed

        if not command_allowed(auth.get("scope", "full"),
                               auth.get("prefixes") or [], body.command):
            audit.record(AuditEvent(
                action="exec_denied",
                target=body.command,
                summary=f"令牌 {auth.get('token_name', '')} 作用域不足",
                source="agent",
                ip=auth.get("ip", ""),
                ok=False,
            ))
            scope = auth.get("scope", "full")
            detail = ("该令牌为只读作用域，仅允许执行查询类命令"
                      if scope == "readonly"
                      else f"该令牌仅允许执行以指定前缀开头的命令（{', '.join(auth.get('prefixes') or [])}）")
            raise HTTPException(403, detail)
    started = time.time()
    result = await shell.run(
        body.command,
        timeout=body.timeout,
        shell=True,
        cwd=body.cwd if body.cwd and os.path.isdir(body.cwd) else None,
    )
    # 统一审计管道：落盘可追溯（面板会话与 Agent 令牌共用同一通道）
    kind = "agent" if auth.get("kind") == "agent" else "web"
    audit.record(AuditEvent(
        action="exec",
        target=body.command,  # AuditEvent 内部统一截断到 2000 字符
        summary=f"cwd={body.cwd or '-'} timeout={body.timeout:g}s",
        source=kind,
        ip=auth.get("ip", ""),
        actor=auth.get("token_name", ""),
        ok=result.code == 0,
        code=result.code,
        duration=time.time() - started,
        # 兼容字段：面板「Agent 接入 → 最近执行」按 kind/command 渲染
        # （1.4.0 换成审计事件后这两列曾经变成空白/错标）
        extra={"kind": kind, "command": body.command[:2000]},
    ))
    return {"code": result.code, "stdout": result.out, "stderr": result.err}


def _start_recorder():
    """按 prefs 决定是否开录制；失败返回 None，不影响终端。"""
    if not prefs.get("terminal.record_sessions"):
        return None
    limit = int(prefs.get("terminal.record_max_mb") or 50) * 1024 * 1024
    return recording.Recorder(limit).start()


def _record(recorder, kind: str, data) -> None:
    if recorder is None:
        return
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    if not text:
        return
    if kind == "o":
        recorder.output(text)
    else:
        recorder.input(text)


def _note_resize(recorder, payload: dict) -> None:
    if recorder is None:
        return
    recorder.resize(int(payload.get("cols", 80)), int(payload.get("rows", 24)))


def _close_recorder(recorder) -> None:
    if recorder is not None:
        recorder.close()


def _idle_seconds() -> int:
    """终端空闲超时秒数；0 = 不限制（2.0 M1）。"""
    minutes = int(prefs.get("terminal.idle_timeout_minutes") or 0)
    return minutes * 60 if minutes > 0 else 0


async def _receive_with_idle(websocket: WebSocket, idle_seconds: int):
    """带空闲超时的 receive；超时返回 None（2.0 M1）。"""
    if not idle_seconds:
        return await websocket.receive()
    try:
        return await asyncio.wait_for(websocket.receive(), timeout=idle_seconds)
    except asyncio.TimeoutError:
        return None


# 终端并发上限（2.1 迭代 C）：每个会话是一个真正的 root PTY（进程 + fd + 内存），
# 脚本循环重连就能把机器拖垮（fd 耗尽、内存上涨），而面板本身不会报错——
# 只会越来越慢。超限直接拒绝（1013 = Try Again Later），让客户端走重连退避。
MAX_TERMINALS = 10
_active_terminals = 0
_terminals_lock = threading.Lock()


def _acquire_terminal() -> bool:
    global _active_terminals
    with _terminals_lock:
        if _active_terminals >= MAX_TERMINALS:
            return False
        _active_terminals += 1
        return True


def _release_terminal() -> None:
    global _active_terminals
    with _terminals_lock:
        _active_terminals = max(0, _active_terminals - 1)


def terminal_stats() -> dict:
    """终端占用情况（自检用）：当前数与上限。"""
    return {"active": _active_terminals, "max": MAX_TERMINALS}


@router.websocket("/api/terminal/ws")
async def terminal_socket(websocket: WebSocket):
    if not HAS_PTY:
        await websocket.accept()
        await websocket.send_text("\x1b[31m当前平台不支持 PTY 终端\x1b[0m")
        await websocket.close(code=1011)
        return
    # 闸门放在鉴权之前：未 accept 就 close，客户端只会看到握手失败，
    # 不会留下半个 PTY；名额用 finally 归还，任何异常路径都不泄漏。
    if not _acquire_terminal():
        await websocket.close(code=1013)
        return
    try:
        await _terminal_session(websocket)
    finally:
        _release_terminal()


async def _terminal_session(websocket: WebSocket):
    # 2.1.0：WS 不走 HTTP 中间件，RBAC 必须在这里显式做——终端 = root shell，仅 admin。
    if not await authenticate_ws(websocket, internal_only=True, min_role=ROLE_ADMIN):
        return
    # 会话令牌留着给下面的长连接复核用（握手通过 ≠ 之后一直有效）
    session_token = extract_token(websocket)
    await websocket.accept()
    # 空闲超时（2.0 M1）：按 prefs 每分钟检查，0 = 不限制
    idle_seconds = _idle_seconds()
    recorder = _start_recorder()

    shell_path = _pick_shell()
    env = os.environ.copy()
    env.update({
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "LANG": env.get("LANG", "C.UTF-8"),
        "SERVERPANEL": "1",
    })
    home = os.path.expanduser("~")
    cwd = home if os.path.isdir(home) else "/"

    master, slave = pty.openpty()
    try:
        process = await asyncio.create_subprocess_exec(
            shell_path, "-l",
            stdin=slave, stdout=slave, stderr=slave,
            cwd=cwd, env=env, preexec_fn=_child_setup, close_fds=True,
        )
    except OSError as exc:
        os.close(master)
        os.close(slave)
        await websocket.send_text(f"\r\n\x1b[31m无法启动 shell: {exc}\x1b[0m\r\n")
        await websocket.close()
        return
    os.close(slave)
    os.set_blocking(master, False)

    loop = asyncio.get_running_loop()
    # 有界队列：慢客户端（弱网、后台标签页）不能把 PTY 输出无限堆在内存里。
    # 队列满时暂停读取（remove_reader）形成反压，消费到一半后再恢复。
    queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=64)
    paused = False

    def on_readable() -> None:
        nonlocal paused
        try:
            data = os.read(master, 65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        try:
            queue.put_nowait(data if data else None)
        except asyncio.QueueFull:
            loop.remove_reader(master)
            paused = True

    loop.add_reader(master, on_readable)

    async def pump_output() -> None:
        nonlocal paused
        while True:
            chunk = await queue.get()
            if chunk is None:
                break
            await websocket.send_bytes(chunk)
            _record(recorder, "o", chunk)
            if paused and queue.qsize() <= queue.maxsize // 2:
                loop.add_reader(master, on_readable)
                paused = False

    async def pump_input() -> None:
        while True:
            message = await _receive_with_idle(websocket, idle_seconds)
            if message is None:
                with contextlib.suppress(Exception):
                    await websocket.send_text(
                        "\r\n\x1b[33m终端空闲超时，会话已断开。\x1b[0m\r\n")
                break
            if message.get("type") == "websocket.disconnect":
                break
            if message.get("bytes") is not None:
                data = message["bytes"]
                if not await _pty_write(master, data):
                    with contextlib.suppress(Exception):
                        await websocket.send_text(
                            "\r\n\x1b[33m输入过多，PTY 缓冲区长时间不可写，会话已断开。\x1b[0m\r\n")
                    break
                _record(recorder, "i", data)
                continue
            text = message.get("text")
            if text is None:
                continue
            # 控制消息为 JSON，其余按原样送入终端
            if text.startswith("{"):
                try:
                    payload = json.loads(text)
                except json.JSONDecodeError:
                    payload = None
                if isinstance(payload, dict) and payload.get("type") == "resize":
                    _set_winsize(
                        master,
                        int(payload.get("rows", 24)),
                        int(payload.get("cols", 80)),
                    )
                    _note_resize(recorder, payload)
                    continue
            data = text.encode()
            if not await _pty_write(master, data):
                with contextlib.suppress(Exception):
                    await websocket.send_text(
                        "\r\n\x1b[33m输入过多，PTY 缓冲区长时间不可写，会话已断开。\x1b[0m\r\n")
                break
            _record(recorder, "i", text)

    async def watch_mode() -> None:
        """每 2 秒复核一次：内网模式是否关闭、会话是否失效、角色是否仍是 admin。

        只在握手时校验是不够的——**踢出会话、禁用账号、角色降级对已经建立的
        root shell 全都无效**（审查 P1-3 实测：撤销 session 后继续执行命令仍成功）。
        """
        while True:
            await asyncio.sleep(2)
            if config.mode != MODE_INTERNAL:
                note = "\r\n\x1b[33m内网模式已关闭，终端会话已终止。\x1b[0m\r\n"
                break
            if not session_still_valid(session_token, ROLE_ADMIN):
                note = ("\r\n\x1b[33m会话已失效或被降权，终端会话已终止"
                        "（请重新登录）。\x1b[0m\r\n")
                break
        with contextlib.suppress(Exception):
            await websocket.send_text(note)
            # 4401/4403 让前端停止自动重连（它对"认证类关闭码"不再重试）
            await websocket.close(code=4403)

    output_task = asyncio.create_task(pump_output())
    input_task = asyncio.create_task(pump_input())
    mode_task = asyncio.create_task(watch_mode())

    try:
        await asyncio.wait(
            {output_task, input_task, mode_task}, return_when=asyncio.FIRST_COMPLETED
        )
    except Exception:
        pass
    finally:
        for task in (output_task, input_task, mode_task):
            task.cancel()
        # 收回被取消任务（否则 Python 3.12 会刷 "Task exception was never retrieved"，
        # 且 cancel 后未 await 时任务可能多活一个事件循环周期）
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.gather(output_task, input_task, mode_task, return_exceptions=True)
        try:
            loop.remove_reader(master)
        except (OSError, ValueError):
            pass
        try:
            os.close(master)
        except OSError:
            pass
        if process.returncode is None:
            try:
                # shell 已 setsid 成会话首进程：收尾要 TERM 整个进程组，
                # 否则用户在终端里跑的前台/后台程序会脱离管理继续存活。
                # killpg/getpgid 只在 POSIX 存在（同 apps.py / manage.py 的写法），
                # 缺了就退回单进程终止，别让 AttributeError 跳过下面的 websocket.close()
                if hasattr(os, "killpg") and hasattr(os, "getpgid"):
                    os.killpg(os.getpgid(process.pid), signal.SIGTERM)
                else:  # pragma: no cover - 非 POSIX 平台（PTY 门禁之外的双保险）
                    process.terminate()
                await asyncio.wait_for(process.wait(), timeout=3)
            except (ProcessLookupError, PermissionError, asyncio.TimeoutError, OSError):
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
        _close_recorder(recorder)
        try:
            await websocket.close()
        except Exception:
            pass
