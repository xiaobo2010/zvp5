"""运维观测读工具：监听端口 / 进程列表 / 磁盘占用。

只读、有界、不执行 shell。所有工具经 ``tools._register`` 统一放开权限，写工具
不在这里。读取来源是 Linux 的 ``/proc`` 与标准库，不引入新依赖；测试可替换
``PROC_ROOT`` 或直接 monkeypatch 同步函数。
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import shutil
from pathlib import Path
from typing import Any

from .ops_tools import _cap, _params, parse_fields, project_items
from .tool_impl import AgentError
from .tools import READ, ToolDef, _always, _register

PROC_ROOT = "/proc"

MAX_PORTS = 2000
PORTS_DEFAULT = 100
MAX_PROCESSES = 500
PROCESSES_DEFAULT = 20
CMDLINE_MAX = 1000
CMDLINE_DEFAULT = 200
MAX_DISK_PATHS = 16

PORT_FIELDS = ("protocol", "address", "port", "uid", "inode")
PROCESS_FIELDS = ("pid", "name", "rss_kb", "rss_mb", "cmdline")


def _decode_proc_endpoint(text: str) -> tuple[str, int]:
    addr, port = text.split(":")
    port_num = int(port, 16)
    if len(addr) == 8:
        raw = bytes.fromhex(addr)[::-1]
        return str(ipaddress.IPv4Address(raw)), port_num
    if len(addr) == 32:
        raw = b"".join(
            bytes.fromhex(addr[index : index + 8])[::-1]
            for index in range(0, 32, 8)
        )
        return str(ipaddress.IPv6Address(raw)), port_num
    raise ValueError("unsupported address length")


def _listening_ports_sync() -> list[dict[str, Any]]:
    entries: dict[tuple[str, str, int], dict[str, Any]] = {}
    for protocol, filename in (("tcp", "tcp"), ("tcp6", "tcp6")):
        try:
            lines = Path(PROC_ROOT, "net", filename).read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) < 10 or parts[3] != "0A":
                continue
            try:
                address, port = _decode_proc_endpoint(parts[1])
                uid = int(parts[7])
                inode = parts[9]
            except (ValueError, IndexError):
                continue
            entries[(protocol, address, port)] = {
                "protocol": protocol,
                "address": address,
                "port": port,
                "uid": uid,
                "inode": inode,
            }
    return sorted(
        entries.values(),
        key=lambda item: (item["port"], item["protocol"], item["address"]),
    )


async def _impl_port_list(
    user: dict,
    port: int | None = None,
    limit: int = PORTS_DEFAULT,
    protocol: str = "",
    address: str = "",
    fields: str | None = None,
) -> dict:
    limit = max(1, min(int(limit), MAX_PORTS))
    wanted_port = int(port) if port is not None else None
    if wanted_port is not None and not (1 <= wanted_port <= 65535):
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "port must be 1-65535", 400)
    wanted_protocol = str(protocol or "").strip().lower()
    if wanted_protocol and wanted_protocol not in ("tcp", "tcp6"):
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "protocol must be tcp or tcp6", 400)
    wanted_address = str(address or "").strip()
    wanted_fields = parse_fields(fields, allowed=PORT_FIELDS)
    rows = await asyncio.to_thread(_listening_ports_sync)
    if wanted_port is not None:
        rows = [row for row in rows if row["port"] == wanted_port]
    if wanted_protocol:
        rows = [row for row in rows if row["protocol"] == wanted_protocol]
    if wanted_address:
        rows = [row for row in rows if wanted_address in row["address"]]
    total = len(rows)
    items = project_items(rows[:limit], wanted_fields)
    return _cap(
        {
            "kind": "port_list",
            "filter": {
                "port": wanted_port,
                "protocol": wanted_protocol or None,
                "address": wanted_address or None,
                "fields": wanted_fields,
            },
            "total": total,
            "returned": len(items),
            "truncated": total > len(items),
            "ports": items,
        }
    )


def _read_process_row(pid_dir: Path) -> dict[str, Any] | None:
    try:
        status = (pid_dir / "status").read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
    except OSError:
        return None
    name = ""
    rss_kb = 0
    for line in status:
        if line.startswith("Name:"):
            name = line.partition(":")[2].strip()
        elif line.startswith("VmRSS:"):
            parts = line.partition(":")[2].split()
            if parts and parts[0].isdigit():
                rss_kb = int(parts[0])
    if not name:
        return None
    try:
        raw_cmdline = (pid_dir / "cmdline").read_bytes()
        cmdline = " ".join(
            part for part in raw_cmdline.decode("utf-8", "replace").split("\x00") if part
        )
    except OSError:
        cmdline = ""
    try:
        pid = int(pid_dir.name)
    except ValueError:
        return None
    return {
        "pid": pid,
        "name": name,
        "rss_kb": rss_kb,
        "rss_mb": round(rss_kb / 1024.0, 2),
        "cmdline": cmdline[:CMDLINE_MAX],
    }


def _process_list_sync() -> list[dict[str, Any]]:
    root = Path(PROC_ROOT)
    try:
        children = list(root.iterdir())
    except OSError:
        return []
    rows: list[dict[str, Any]] = []
    for child in children:
        if not (child.name.isdigit() and child.is_dir()):
            continue
        row = _read_process_row(child)
        if row is not None:
            rows.append(row)
    rows.sort(key=lambda item: (-item["rss_kb"], item["pid"]))
    return rows


async def _impl_process_list(
    user: dict,
    name: str = "",
    limit: int = PROCESSES_DEFAULT,
    cmdline_chars: int = CMDLINE_DEFAULT,
    sort: str = "rss",
    fields: str | None = None,
) -> dict:
    limit = max(1, min(int(limit), MAX_PROCESSES))
    chars = max(1, min(int(cmdline_chars), CMDLINE_MAX))
    wanted_sort = str(sort or "rss").strip().lower()
    if wanted_sort not in ("rss", "pid", "name"):
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "sort must be rss, pid or name", 400)
    wanted_fields = parse_fields(fields, allowed=PROCESS_FIELDS)
    needle = str(name or "").strip().lower()
    rows = await asyncio.to_thread(_process_list_sync)
    if needle:
        rows = [
            row
            for row in rows
            if needle in str(row["name"]).lower() or needle in str(row["cmdline"]).lower()
        ]
    if wanted_sort == "pid":
        rows.sort(key=lambda item: item["pid"])
    elif wanted_sort == "name":
        rows.sort(key=lambda item: (str(item["name"]).lower(), item["pid"]))
    total = len(rows)
    items = []
    for row in rows[:limit]:
        item = dict(row)
        item["cmdline"] = item["cmdline"][:chars]
        items.append(item)
    items = project_items(items, wanted_fields)
    return _cap(
        {
            "kind": "process_list",
            "filter": {
                "name": needle or None,
                "sort": wanted_sort,
                "cmdline_chars": chars,
                "fields": wanted_fields,
            },
            "total": total,
            "returned": len(items),
            "truncated": total > len(items),
            "processes": items,
            "note": "默认按 RSS 倒序；只读取本进程可访问的 /proc 条目",
        }
    )


def _disk_usage_sync(path: str) -> dict[str, Any]:
    resolved = os.path.realpath(path)
    usage = shutil.disk_usage(resolved)
    used_pct = round(usage.used / usage.total * 100, 2) if usage.total else None
    return {
        "path": path,
        "resolved": resolved,
        "total_mb": round(usage.total / (1024.0 * 1024.0), 2),
        "used_mb": round(usage.used / (1024.0 * 1024.0), 2),
        "free_mb": round(usage.free / (1024.0 * 1024.0), 2),
        "used_percent": used_pct,
    }


async def _impl_disk_usage(user: dict, path: str = "/") -> dict:
    text = str(path or "").strip()
    if not text or not text.startswith("/"):
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "path must be an absolute path", 400)
    try:
        item = await asyncio.to_thread(_disk_usage_sync, text)
    except OSError as exc:
        raise AgentError(
            "AI_AGENT_TOOL_FAILED", f"disk usage unavailable: {type(exc).__name__}", 503
        ) from None
    return _cap({"kind": "disk_usage", **item})


_register(
    ToolDef(
        name="port_list",
        description=(
            "列出本机当前处于 LISTEN 状态的 TCP 端口（/proc/net/tcp*，含协议、地址、端口）；"
            "可按端口过滤。只读。"
        ),
        kind=READ,
        params=_params(
            {
                "port": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 65535,
                    "description": "可选：只看该监听端口",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_PORTS,
                    "description": f"最多返回多少条（1-{MAX_PORTS}，默认 {PORTS_DEFAULT}）",
                },
                "protocol": {
                    "type": "string",
                    "enum": ["tcp", "tcp6"],
                    "description": "可选：只保留 IPv4(tcp) 或 IPv6(tcp6) 监听",
                },
                "address": {
                    "type": "string",
                    "description": "可选：监听地址关键词（如 127.0.0.1）",
                },
                "fields": {
                    "type": "string",
                    "description": "可选：逗号分隔的返回字段（" + ",".join(PORT_FIELDS) + "）",
                },
            },
            (),
        ),
        permission=_always,
        impl=_impl_port_list,
    )
)

_register(
    ToolDef(
        name="process_list",
        description=(
            "按内存占用（RSS）倒序列出本机进程（pid、名称、RSS、命令行摘要）；"
            "可按名称/命令行关键词过滤。只读。"
        ),
        kind=READ,
        params=_params(
            {
                "name": {
                    "type": "string",
                    "description": "可选：进程名或命令行关键词（大小写不敏感）",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_PROCESSES,
                    "description": f"最多返回多少条（1-{MAX_PROCESSES}，默认 {PROCESSES_DEFAULT}）",
                },
                "cmdline_chars": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": CMDLINE_MAX,
                    "description": f"命令行截取字符数（1-{CMDLINE_MAX}，默认 {CMDLINE_DEFAULT}）",
                },
                "sort": {
                    "type": "string",
                    "enum": ["rss", "pid", "name"],
                    "description": "排序方式（默认 rss 倒序；pid/name 升序）",
                },
                "fields": {
                    "type": "string",
                    "description": "可选：逗号分隔的返回字段（" + ",".join(PROCESS_FIELDS) + "）",
                },
            },
            (),
        ),
        permission=_always,
        impl=_impl_process_list,
    )
)

_register(
    ToolDef(
        name="disk_usage",
        description="读取指定绝对路径所在文件系统的总容量/已用/可用空间与使用率。只读。",
        kind=READ,
        params=_params(
            {
                "path": {
                    "type": "string",
                    "description": "绝对路径（默认 /）",
                }
            },
            (),
        ),
        permission=_always,
        impl=_impl_disk_usage,
    )
)


__all__ = ["PROC_ROOT", "_decode_proc_endpoint", "_impl_disk_usage", "_impl_port_list", "_impl_process_list"]
