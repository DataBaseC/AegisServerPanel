"""进程管理：列表、详情、结束/暂停/继续、调整优先级。"""

from __future__ import annotations

import asyncio
import os
import signal as signal_module

import psutil
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..audit import AuditEvent, audit
from ..auth import ROLE_ADMIN, client_ip, require_auth, require_internal
from ..config import MODE_INTERNAL, config
from ..prefs import prefs
from ..processes import process_row
from ..snapshot import snapshots

router = APIRouter(prefix="/api/processes", tags=["processes"], dependencies=[Depends(require_auth)])

# 信号表按平台可用性构建：POSIX 全量可用，Windows 等平台缺 SIGKILL/SIGSTOP 时自动剔除
SIGNALS = {
    name: getattr(signal_module, attr)
    for name, attr in (
        ("term", "SIGTERM"),
        ("kill", "SIGKILL"),
        ("int", "SIGINT"),
        ("hup", "SIGHUP"),
        ("stop", "SIGSTOP"),
        ("cont", "SIGCONT"),
    )
    if hasattr(signal_module, attr)
}


class SignalBody(BaseModel):
    signal: str = "term"


class NiceBody(BaseModel):
    nice: int


def _guard_pid(pid: int) -> None:
    """拒绝对面板自身与关键进程动手：杀掉自己/守护进程会让面板直接消失。"""
    if pid in (0, 1, os.getpid(), os.getppid()):
        raise HTTPException(400, f"拒绝操作面板自身与关键系统进程（PID {pid}）")


@router.get("")
async def list_processes(sort: str = "cpu", limit: int = 60, q: str = "", user: str = ""):
    """进程列表：读后台快照 + 纯内存过滤/排序（采集与查询分离，2.1）。

    此前每个请求都要两轮 ``process_iter``（第一轮建 CPU 基线、第二轮取字段），
    5-6 秒轮询一次、多标签页就是多倍开销，PRoot 上单次可达秒级。现在采集在
    后台按周期跑，这里只做过滤、排序、截断。
    """
    got = snapshots.processes()
    if got is None:
        raise HTTPException(503, "进程快照尚未就绪，请稍后刷新")
    rows, age = got

    needle = (q or "").lower()
    selected = [
        row for row in rows
        if (not needle or needle in row["cmdline"].lower() or needle in row["name"].lower())
        and (not user or row["user"] == user)
    ]
    key = {"cpu": "cpu", "mem": "mem", "rss": "rss", "pid": "pid", "name": "name"}.get(sort, "cpu")
    selected.sort(key=lambda r: r[key], reverse=(key not in ("pid", "name")))
    return {
        "total": len(selected),
        "processes": selected[: max(1, min(limit, 500))],
        # 进程快照每 2 个采样周期刷新；超过 12 秒未更新说明采集器卡住了
        # 进程快照每 2 个采样周期采集（正常 4s / 低功耗 20s），阈值要跟着放宽，
        # 否则低功耗模式下进程页会长期显示"数据可能过期"（2.1 审计修复）。
        "stale": age > (60.0 if prefs.get("power.save_mode") else 12.0),
        "age": round(age, 1),
    }


@router.get("/{pid}")
async def process_detail(pid: int, session: dict = Depends(require_auth)):
    def _detail() -> dict:
        try:
            proc = psutil.Process(pid)
            detail = process_row(proc)
            try:
                detail["cwd"] = proc.cwd()
            except (psutil.Error, OSError):
                detail["cwd"] = None
            try:
                detail["exe"] = proc.exe()
            except (psutil.Error, OSError):
                detail["exe"] = None
            try:
                detail["open_files"] = [f.path for f in proc.open_files()][:50]
            except (psutil.Error, OSError):
                detail["open_files"] = []
            try:
                detail["connections"] = [
                    {"fd": c.fd, "family": str(c.family), "type": str(c.type),
                     "laddr": f"{c.laddr.ip}:{c.laddr.port}" if c.laddr else None,
                     "raddr": f"{c.raddr.ip}:{c.raddr.port}" if c.raddr else None,
                     "status": c.status}
                    for c in proc.net_connections()
                ][:50]
            except (psutil.Error, OSError):
                detail["connections"] = []
            # 进程环境变量里常见 DATABASE_URL、API key 之类密钥：
            # 除内网模式外还要求 **admin**——viewer / operator 即使在内网模式
            # 也不该从这里摸到 root 进程的密钥（审查 P1-1）
            if config.mode == MODE_INTERNAL and session.get("role") == ROLE_ADMIN:
                try:
                    detail["environ"] = dict(list(proc.environ().items())[:40])
                except (psutil.Error, OSError):
                    detail["environ"] = {}
            return detail
        except psutil.NoSuchProcess:
            raise HTTPException(404, "进程不存在")
        except psutil.AccessDenied:
            raise HTTPException(403, "权限不足，无法查看该进程")

    # net_connections / open_files 都是重调用，放线程池不阻塞事件循环
    return await asyncio.to_thread(_detail)


@router.post("/{pid}/signal", dependencies=[Depends(require_internal)])
async def send_signal(pid: int, body: SignalBody, request: Request):
    if body.signal not in SIGNALS:
        raise HTTPException(400, f"不支持的信号，可选：{', '.join(SIGNALS)}")
    _guard_pid(pid)
    try:
        proc = psutil.Process(pid)
        name = proc.name()
        proc.send_signal(SIGNALS[body.signal])
    except psutil.NoSuchProcess:
        raise HTTPException(404, "进程不存在")
    except psutil.AccessDenied:
        raise HTTPException(403, "权限不足")
    audit.record(AuditEvent(action="process_signal", target=f"{name}({pid})",
                            summary=body.signal.upper(), source="web",
                            ip=client_ip(request)))
    return {"ok": True, "message": f"已向 {name}({pid}) 发送 {body.signal.upper()}"}


@router.post("/{pid}/nice", dependencies=[Depends(require_internal)])
async def set_nice(pid: int, body: NiceBody, request: Request):
    if not -20 <= body.nice <= 19:
        raise HTTPException(400, "nice 值需在 -20 ~ 19 之间")
    _guard_pid(pid)  # 与 signal 一致：PID 0/1 与面板自身进程一律不碰
    try:
        proc = psutil.Process(pid)
        proc.nice(body.nice)
    except psutil.NoSuchProcess:
        raise HTTPException(404, "进程不存在")
    except psutil.AccessDenied:
        raise HTTPException(403, "权限不足（降低 nice 值需要 root）")
    audit.record(AuditEvent(action="process_nice", target=f"PID {pid}",
                            summary=f"nice={body.nice}", source="web",
                            ip=client_ip(request)))
    return {"ok": True, "message": f"PID {pid} 优先级已设为 {body.nice}"}
