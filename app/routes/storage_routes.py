"""存储：分区概览、目录占用分析、挂载/卸载。"""

from __future__ import annotations

import asyncio
import json
import os
import shutil

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import shell
from ..audit import AuditEvent, audit
from ..auth import client_ip, require_auth, require_internal
from ..utils import is_root
# 读根守卫与文件页共用同一实现（2.1 审计）：storage/dirsize 原先只要求登录，
# 能对任意路径跑 du 并把体积/子项名回显——与 files/list、files/usage 属同一信息面，
# 必须走同一条守卫，否则"改了一处漏了另一处"。
from .file_routes import _authorize_read

router = APIRouter(prefix="/api/storage", tags=["storage"], dependencies=[Depends(require_auth)])

# 网络文件系统：容量探测（statfs）要走网络，对端失联时内核会卡在不可中断睡眠，
# 单次数十秒。概览接口只报挂载关系，不探测它们的容量（前端显示 “—”）。
NETWORK_FSTYPES = frozenset({
    "nfs", "nfs4", "cifs", "smbfs", "smb3", "afs", "ceph", "glusterfs",
    "fuse.sshfs", "fuse.rclone", "davfs", "9p",
})


class MountBody(BaseModel):
    device: str
    mountpoint: str
    fstype: str | None = None
    options: str | None = None


class UnmountBody(BaseModel):
    path: str
    force: bool = False


@router.get("/overview")
async def overview():
    import psutil

    partitions = []
    degraded: list[str] = []
    # Android / PRoot 屏蔽 /proc/filesystems 并抛裸 PermissionError（不是 psutil.Error）：
    # 原来会让整个「存储」视图 500。拿不到分区表就退化成"只报盘使用率"。
    # psutil 的读取与 statfs 一律下线程池：它们会读 /proc、走磁盘，在慢盘 /
    # PRoot / 挂死的网络挂载点上都是**不可中断**的阻塞——跑在事件循环上会把
    # WS 终端、指标轮询、/healthz 一起冻住，表现是"整个面板假死"。
    try:
        parts = await asyncio.to_thread(psutil.disk_partitions, all=False)
    except (psutil.Error, OSError) as exc:
        parts = []
        degraded.append(f"disk_partitions: {exc}")
    for part in parts:
        if (part.fstype or "").lower() in NETWORK_FSTYPES:
            # 网络挂载点的容量探测要等对端回包，对端失联时线程会长时间挂住；
            # 这里直接跳过（线程池也有上限，不能让几个死挂载点占满它）。
            usage = None
            degraded.append(f"{part.mountpoint}: 网络文件系统（{part.fstype}），已跳过容量探测")
        else:
            try:
                usage = await asyncio.to_thread(psutil.disk_usage, part.mountpoint)
            except (PermissionError, OSError):
                usage = None
        partitions.append({
            "device": part.device,
            "mountpoint": part.mountpoint,
            "fstype": part.fstype,
            "options": part.opts,
            "total": usage.total if usage else None,
            "used": usage.used if usage else None,
            "free": usage.free if usage else None,
            "percent": round(usage.percent, 1) if usage else None,
        })
    partitions.sort(key=lambda p: p["mountpoint"])

    try:
        io = psutil.disk_io_counters(perdisk=True) or {}
    except (psutil.Error, OSError):
        # Android / PRoot 屏蔽 /sys/block 并抛裸 PermissionError（不是 psutil.Error）：
        # 拿不到块设备计数就给空列表，别让整个「存储」视图 500
        io = {}
    disks = [
        {
            "name": name,
            "read_bytes": c.read_bytes,
            "write_bytes": c.write_bytes,
            "read_count": c.read_count,
            "write_count": c.write_count,
        }
        for name, c in sorted(io.items())
    ]

    block = []
    if shell.available("lsblk"):
        result = await shell.run(["lsblk", "-J", "-b", "-o",
                                  "NAME,KNAME,TYPE,SIZE,FSTYPE,MOUNTPOINT,MODEL,RO,LABEL,UUID"], timeout=10)
        if result.ok:
            try:
                block = json.loads(result.out).get("blockdevices", [])
            except json.JSONDecodeError:
                block = []
    return {"partitions": partitions, "disks": disks, "blockdevices": block,
            "degraded": degraded}


@router.get("/dirsize")
async def dirsize(path: str, depth: int = 1, _session: dict = Depends(require_internal)):
    """分析目录占用（子目录大小），按大小倒序。

    ``path`` 必填：原先默认 ``/``，一个不带参数的请求就会触发全盘 du
    （60 秒超时、heavy 闸只允许 2 个并发）——这不该是"手滑就能做到"的事。
    """
    path = os.path.abspath(path)
    _authorize_read(_session, path)  # du 回显子项名与体积，与列目录同级
    if not os.path.isdir(path):
        raise HTTPException(400, "路径不存在或不是目录")
    if not shell.available("du"):
        raise HTTPException(400, "本机缺少 du 命令")
    depth = max(1, min(depth, 3))
    result = await shell.run(
        ["du", "-x", "-B1", f"-d{depth}", path], timeout=60,
        # 同一目录 + 同一深度在多个标签页间复用一次 du（single-flight）
        dedupe_key=f"du:{path}:{depth}",
    )
    entries = []
    total = 0  # du 自身行 = 该目录（含全部子项）总占用
    for line in result.out.splitlines():
        size_str, _, item = line.partition("\t")
        if not item:
            continue
        try:
            size = int(size_str)
        except ValueError:
            continue
        if os.path.abspath(item) == path:
            total = size
            continue
        entries.append({"path": item, "name": os.path.basename(item.rstrip("/")) or item,
                        "size": size, "isdir": os.path.isdir(item)})
    entries.sort(key=lambda e: e["size"], reverse=True)
    usage = shutil.disk_usage(path)
    return {
        "path": path,
        "total": total,
        "entries": entries[:200],
        "mount_total": usage.total,
        "mount_used": usage.used,
        "mount_free": usage.free,
        "truncated": result.code == -1,
    }


@router.get("/mounts")
async def mounts():
    entries = []
    try:
        with open("/proc/mounts", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 4:
                    entries.append({
                        "device": parts[0], "mountpoint": parts[1],
                        "fstype": parts[2], "options": parts[3],
                    })
    except OSError as exc:
        raise HTTPException(500, f"读取 /proc/mounts 失败: {exc}")
    return {"mounts": entries}


@router.post("/mount", dependencies=[Depends(require_internal)])
async def mount(body: MountBody, request: Request):
    if not os.path.isabs(body.mountpoint):
        raise HTTPException(400, "挂载点必须是绝对路径")
    # 挂载会"遮挡"挂载点以下的内容：挂到 /etc 或 /root 上，系统配置与凭据
    # 就被整个盖住了（下次重启还可能起不来）。这几个目录不允许做挂载点。
    # 路径守卫放在 root 检查之前：非 root 部署也要能拒绝，而不是先报权限。
    mountpoint = os.path.normpath(os.path.abspath(body.mountpoint))
    for blocked_dir in ("/etc", "/root", "/boot", "/proc", "/sys", "/dev"):
        if mountpoint == blocked_dir or mountpoint.startswith(blocked_dir + "/"):
            raise HTTPException(400, f"不允许把 {blocked_dir} 及其子路径作为挂载点")
    if not is_root():
        raise HTTPException(403, "挂载需要以 root 运行本服务")
    os.makedirs(body.mountpoint, exist_ok=True)
    cmd = ["mount"]
    if body.fstype:
        cmd += ["-t", body.fstype]
    if body.options:
        cmd += ["-o", body.options]
    cmd += ["--", body.device, body.mountpoint]
    result = await shell.run(cmd, timeout=30)
    if not result.ok:
        raise HTTPException(500, result.text or "挂载失败")
    audit.record(AuditEvent(action="mount", target=body.mountpoint,
                            summary=f"{body.device} type={body.fstype or '-'} opts={body.options or '-'}",
                            source="web", ip=client_ip(request)))
    return {"ok": True, "message": f"已挂载 {body.device} 到 {body.mountpoint}"}


# 卸载这些挂载点（或是它们的祖先）会让系统当场失去关键路径：
# 卸掉 /var 会连带 /var/log、/var/lib；卸掉 / 更不用说了。
# 反过来 "/var/log 单独一块盘" 是合法的运维操作，所以判定是
# "目标是关键路径本身，或关键路径在它下面"，而不是"路径里有 var"。
CRITICAL_MOUNTS = ("/", "/boot", "/usr", "/var", "/etc", "/bin", "/sbin",
                   "/lib", "/lib64", "/root", "/home", "/opt", "/srv",
                   "/dev", "/proc", "/sys", "/run", "/tmp")


def _unmount_block_reason(path: str) -> str | None:
    norm = os.path.normpath(os.path.abspath(path))
    for crit in CRITICAL_MOUNTS:
        if norm == crit or crit.startswith(norm.rstrip("/") + "/"):
            return (f"不能卸载系统关键路径 {norm}（会让 {crit} 失去挂载）。"
                    "如确需维护，请直接在服务器上操作。")
    return None


@router.post("/unmount", dependencies=[Depends(require_internal)])
async def unmount(body: UnmountBody, request: Request):
    blocked = _unmount_block_reason(body.path)
    if blocked:
        raise HTTPException(400, blocked)
    if not is_root():
        raise HTTPException(403, "卸载需要以 root 运行本服务")
    cmd = ["umount"] + (["-f"] if body.force else []) + ["--", body.path]
    result = await shell.run(cmd, timeout=30)
    if not result.ok:
        raise HTTPException(500, result.text or "卸载失败")
    audit.record(AuditEvent(action="umount", target=body.path,
                            summary=f"force={body.force}", source="web",
                            ip=client_ip(request)))
    return {"ok": True, "message": f"已卸载 {body.path}"}


@router.get("/smart")
async def smart(device: str):
    if not shell.available("smartctl"):
        raise HTTPException(400, "未安装 smartctl（apt install smartmontools）")
    # realpath 归一化后再校验，拒绝 /dev/../etc/passwd 这类绕过写法
    real = os.path.realpath(os.path.abspath(device))
    if not real.startswith("/dev/"):
        raise HTTPException(400, "设备路径不合法")
    result = await shell.run(["smartctl", "-H", "-A", "-i", real], timeout=30)
    return {"device": device, "ok": result.ok, "output": result.text}
