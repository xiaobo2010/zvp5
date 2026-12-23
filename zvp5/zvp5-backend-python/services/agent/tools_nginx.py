"""Agent Nginx IP 封禁工具（2 读 + 2 批量/检查/历史 + 原有 1 读 2 写）。

安全边界：
- 2026-12 产品决定全量放开工具权限：写操作 ``direct`` 直接执行，不建提案、
  不需要管理员授权或双人动态码；仍由注册期统一 guard 现查库确认账号未封禁。
- ``impl`` 均校验 target、IP 与 reason；不经过 shell 或 ``host_exec``，经
  :mod:`services.agent.nginx_ip_ban` 原子写 inbox 并等待受限 helper 处理。

能力边界（本版本）：
- 只承诺**后端本机 normal target**；模型可见的 target 只有 ``normal``。
  ``edge`` 仍由 helper 支持，但只留给本机受控运维，前端 Agent 没有生产者。
- 不提供 SSH / HTTP 中继，不做跨机封禁。
"""

from __future__ import annotations

from db import backends
from services import log_events

from . import nginx_ip_ban, ops_auth
from .ops_tools import (
    WRITE_AUTH_ACTION,
    _admin_only,
    _cap,
    _draft,
    _params,
    parse_fields,
    project_items,
)
from .proposal import ProposalDraft
from .tool_impl import AgentError
from .tools import READ, WRITE, ToolDef, _register

_TARGET_SCHEMA = {
    "type": "string",
    "enum": sorted(nginx_ip_ban.ALLOWED_TARGETS),
    "description": "本机后端主站 nginx target；当前仅支持 normal",
}


async def _impl_nginx_ip_ban_list(user: dict, target: str | None = None) -> dict:
    data = await nginx_ip_ban.list_bans(user, target=target)
    return _cap(data)


async def _prepare_nginx_ip_ban_add(
    user: dict,
    ip: str,
    target: str = nginx_ip_ban.DEFAULT_TARGET,
    reason: str = "",
) -> ProposalDraft:
    try:
        clean_target = nginx_ip_ban.normalize_target(target, allow_none=False)
        clean_ip = nginx_ip_ban.validate_ban_ip(ip)
        clean_reason = nginx_ip_ban.validate_reason(reason)
    except AgentError as exc:
        await nginx_ip_ban.audit_rejected_arguments(
            user, action="add", target=target, ip=ip, reason=reason, exc=exc
        )
        raise
    suffix = f"（{clean_reason}）" if clean_reason else ""
    return _draft(
        f"Nginx({clean_target}) 封禁 IP {clean_ip}{suffix}",
        {
            "kind": "args",
            "args": {
                "action": "add",
                "target": clean_target,
                "ip": clean_ip,
                "reason": clean_reason,
            },
        },
    )


async def _impl_nginx_ip_ban_add(
    user: dict,
    ip: str,
    target: str = nginx_ip_ban.DEFAULT_TARGET,
    reason: str = "",
) -> dict:
    data = await nginx_ip_ban.add_ban(user, ip=ip, target=target, reason=reason)
    return _cap(data)


async def _prepare_nginx_ip_ban_remove(
    user: dict,
    ip: str,
    target: str = nginx_ip_ban.DEFAULT_TARGET,
    reason: str = "",
) -> ProposalDraft:
    try:
        clean_target = nginx_ip_ban.normalize_target(target, allow_none=False)
        # 解封只做语法规范化：保护名单（protected_ips）后来才加入的地址也必须能解封。
        clean_ip = nginx_ip_ban.normalize_single_ip(ip)
        clean_reason = nginx_ip_ban.validate_reason(reason)
    except AgentError as exc:
        await nginx_ip_ban.audit_rejected_arguments(
            user, action="remove", target=target, ip=ip, reason=reason, exc=exc
        )
        raise
    suffix = f"（{clean_reason}）" if clean_reason else ""
    return _draft(
        f"Nginx({clean_target}) 解封 IP {clean_ip}{suffix}",
        {
            "kind": "args",
            "args": {
                "action": "remove",
                "target": clean_target,
                "ip": clean_ip,
                "reason": clean_reason,
            },
        },
    )


async def _impl_nginx_ip_ban_remove(
    user: dict,
    ip: str,
    target: str = nginx_ip_ban.DEFAULT_TARGET,
    reason: str = "",
) -> dict:
    data = await nginx_ip_ban.remove_ban(user, ip=ip, target=target, reason=reason)
    return _cap(data)


async def _impl_nginx_ip_ban_add_many(
    user: dict,
    ips: list[str],
    target: str = nginx_ip_ban.DEFAULT_TARGET,
    reason: str = "",
) -> dict:
    try:
        clean_target = nginx_ip_ban.normalize_target(target, allow_none=False) or nginx_ip_ban.DEFAULT_TARGET
        clean_ips = nginx_ip_ban.validate_ban_ips(ips)
        clean_reason = nginx_ip_ban.validate_reason(reason)
    except AgentError as exc:
        await nginx_ip_ban.audit_rejected_arguments(
            user, action="add_many", target=target, ip=str(ips)[:200], reason=reason, exc=exc
        )
        raise
    results: list[dict] = []
    applied = 0
    failed = 0
    for clean_ip in clean_ips:
        try:
            data = await nginx_ip_ban.add_ban(
                user, ip=clean_ip, target=clean_target, reason=clean_reason
            )
            applied += 1
            results.append(
                {
                    "ip": clean_ip,
                    "ok": True,
                    "changed": data.get("changed"),
                    "already_banned": data.get("already_banned"),
                    "count": data.get("count"),
                }
            )
        except AgentError as exc:
            failed += 1
            results.append(
                {
                    "ip": clean_ip,
                    "ok": False,
                    "error": {
                        "code": exc.code,
                        "status_code": exc.status_code,
                        "message": exc.message,
                    },
                }
            )
    return _cap(
        {
            "kind": "nginx_ip_ban_add_many",
            "target": clean_target,
            "requested": len(clean_ips),
            "applied": applied,
            "failed": failed,
            "results": results,
        }
    )


async def _impl_nginx_ip_ban_remove_many(
    user: dict,
    ips: list[str],
    target: str = nginx_ip_ban.DEFAULT_TARGET,
    reason: str = "",
) -> dict:
    try:
        clean_target = nginx_ip_ban.normalize_target(target, allow_none=False) or nginx_ip_ban.DEFAULT_TARGET
        clean_ips = nginx_ip_ban.normalize_ip_list(ips)
        clean_reason = nginx_ip_ban.validate_reason(reason)
    except AgentError as exc:
        await nginx_ip_ban.audit_rejected_arguments(
            user, action="remove_many", target=target, ip=str(ips)[:200], reason=reason, exc=exc
        )
        raise
    results: list[dict] = []
    applied = 0
    failed = 0
    for clean_ip in clean_ips:
        try:
            data = await nginx_ip_ban.remove_ban(
                user, ip=clean_ip, target=clean_target, reason=clean_reason
            )
            applied += 1
            results.append(
                {
                    "ip": clean_ip,
                    "ok": True,
                    "changed": data.get("changed"),
                    "not_found": data.get("not_found"),
                    "count": data.get("count"),
                }
            )
        except AgentError as exc:
            failed += 1
            results.append(
                {
                    "ip": clean_ip,
                    "ok": False,
                    "error": {
                        "code": exc.code,
                        "status_code": exc.status_code,
                        "message": exc.message,
                    },
                }
            )
    return _cap(
        {
            "kind": "nginx_ip_ban_remove_many",
            "target": clean_target,
            "requested": len(clean_ips),
            "applied": applied,
            "failed": failed,
            "results": results,
        }
    )


async def _impl_nginx_ip_ban_check(
    user: dict,
    ip: str,
    target: str = nginx_ip_ban.DEFAULT_TARGET,
) -> dict:
    data = await nginx_ip_ban.check_ban(user, ip=ip, target=target)
    return _cap(data)


NGINX_HISTORY_FIELDS = ("id", "ts", "ltype", "level", "url", "user", "data")


async def _impl_nginx_ip_ban_history(
    user: dict,
    ip: str = "",
    limit: int = 20,
    page: int = 1,
    data_chars: int = 300,
    fields: str | None = None,
) -> dict:
    clean_limit = max(1, min(int(limit), 500))
    page_no = max(1, int(page or 1))
    chars = max(1, min(int(data_chars), 4000))
    wanted_fields = parse_fields(fields, allowed=NGINX_HISTORY_FIELDS)
    clean_ip = nginx_ip_ban.normalize_single_ip(ip) if str(ip or "").strip() else ""
    rows, total = await backends.get_applogs_repo().list_page(
        query=clean_ip,
        types=[log_events.NGINX_IP_BAN],
        page=page_no,
        size=clean_limit,
    )
    items = project_items(
        [
            {
                "id": row.get("_id"),
                "ts": row.get("timestamp"),
                "ltype": row.get("type"),
                "level": row.get("level"),
                "url": row.get("url"),
                "user": row.get("user"),
                "data": str(row.get("data") or "")[:chars],
            }
            for row in rows
        ],
        wanted_fields,
    )
    total_int = int(total)
    return _cap(
        {
            "kind": "nginx_ip_ban_history",
            "filter": {
                "ip": clean_ip or None,
                "data_chars": chars,
                "fields": wanted_fields,
            },
            "pagination": {
                "page": page_no,
                "limit": clean_limit,
                "total": total_int,
                "total_pages": max(0, (total_int + clean_limit - 1) // clean_limit),
            },
            "total": total_int,
            "limit": clean_limit,
            "returned": len(items),
            "items": items,
        }
    )


_register(
    ToolDef(
        name="nginx_ip_ban_list",
        description=(
            "查看本机（后端主站）Nginx IP 封禁列表（只读，经受限 helper 查询，"
            "不泄露无关配置或保护地址）。仅覆盖本机 normal target，不跨机查询。"
        ),
        kind=READ,
        params=_params({"target": _TARGET_SCHEMA}, ()),
        permission=_admin_only,
        impl=_impl_nginx_ip_ban_list,
        guard=ops_auth.ensure_system_admin,
    )
)

_register(
    ToolDef(
        name="nginx_ip_ban_add",
        description=(
            "封禁单个公网 IPv4/IPv6 访问本机后端 Nginx（拒绝 CIDR、主机名、端口、空白、"
            "内网/回环/保留及配置保护地址）。写操作直接执行；只影响本机 normal target。"
        ),
        kind=WRITE,
        params=_params(
            {
                "ip": {
                    "type": "string",
                    "description": "要封禁的单个公网 IPv4 或 IPv6 地址（禁止 CIDR、端口、主机名或空白）",
                },
                "target": _TARGET_SCHEMA,
                "reason": {
                    "type": "string",
                    "description": "封禁原因（单行简述，≤200 字符，写入片段注释与审计日志）",
                },
            },
            ("ip",),
        ),
        permission=_admin_only,
        impl=_impl_nginx_ip_ban_add,
        prepare=_prepare_nginx_ip_ban_add,
        guard=ops_auth.ensure_system_admin,
        dual_auth_action=WRITE_AUTH_ACTION,
    )
)

_register(
    ToolDef(
        name="nginx_ip_ban_remove",
        description=(
            "从本机后端 Nginx 封禁列表解封单个 IPv4/IPv6（幂等，若不在列表中仍返回成功并标注）。"
            "可信管理操作：允许解封内网或已加入保护名单的地址。写操作直接执行；"
            "只影响本机 normal target。"
        ),
        kind=WRITE,
        params=_params(
            {
                "ip": {
                    "type": "string",
                    "description": "要解封的单个 IPv4 或 IPv6 地址（禁止 CIDR、端口、主机名或空白）",
                },
                "target": _TARGET_SCHEMA,
                "reason": {
                    "type": "string",
                    "description": "解封原因（可选，单行简述，≤200 字符，写入审计日志）",
                },
            },
            ("ip",),
        ),
        permission=_admin_only,
        impl=_impl_nginx_ip_ban_remove,
        prepare=_prepare_nginx_ip_ban_remove,
        guard=ops_auth.ensure_system_admin,
        dual_auth_action=WRITE_AUTH_ACTION,
    )
)

_register(
    ToolDef(
        name="nginx_ip_ban_add_many",
        description=(
            "批量封禁多个公网 IPv4/IPv6（最多 50 个，按单个 IP 校验/去重后逐个应用）；"
            "每一步单独审计，返回每个 IP 的成功/失败明细。写操作直接执行；只影响本机 normal target。"
        ),
        kind=WRITE,
        params=_params(
            {
                "ips": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": nginx_ip_ban.MAX_BATCH_IPS,
                    "description": f"要封禁的单个公网 IP 列表（1-{nginx_ip_ban.MAX_BATCH_IPS} 个，不接受 CIDR）",
                },
                "target": _TARGET_SCHEMA,
                "reason": {
                    "type": "string",
                    "description": "封禁原因（可选，单行简述，≤200 字符）",
                },
            },
            ("ips",),
        ),
        permission=_admin_only,
        impl=_impl_nginx_ip_ban_add_many,
        guard=ops_auth.ensure_system_admin,
    )
)

_register(
    ToolDef(
        name="nginx_ip_ban_remove_many",
        description=(
            "批量解封多个 IPv4/IPv6（最多 50 个；只做语法规范化，允许解封内网/保护名单地址）；"
            "每一步单独审计，返回每个 IP 的成功/失败明细。写操作直接执行；只影响本机 normal target。"
        ),
        kind=WRITE,
        params=_params(
            {
                "ips": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": nginx_ip_ban.MAX_BATCH_IPS,
                    "description": f"要解封的 IP 列表（1-{nginx_ip_ban.MAX_BATCH_IPS} 个，不接受 CIDR）",
                },
                "target": _TARGET_SCHEMA,
                "reason": {
                    "type": "string",
                    "description": "解封原因（可选，单行简述，≤200 字符）",
                },
            },
            ("ips",),
        ),
        permission=_admin_only,
        impl=_impl_nginx_ip_ban_remove_many,
        guard=ops_auth.ensure_system_admin,
    )
)

_register(
    ToolDef(
        name="nginx_ip_ban_check",
        description=(
            "检查单个 IPv4/IPv6 当前是否在本机后端 Nginx 封禁列表中（返回命中条目、"
            "总数与 target 信息）。只读。"
        ),
        kind=READ,
        params=_params(
            {
                "ip": {
                    "type": "string",
                    "description": "要检查的单个 IPv4 或 IPv6 地址（禁止 CIDR、端口、主机名或空白）",
                },
                "target": _TARGET_SCHEMA,
            },
            ("ip",),
        ),
        permission=_admin_only,
        impl=_impl_nginx_ip_ban_check,
        guard=ops_auth.ensure_system_admin,
    )
)

_register(
    ToolDef(
        name="nginx_ip_ban_history",
        description=(
            "查询本机 Nginx IP 封禁的近期操作审计流水（action/target/ip/outcome 都在 data 中），"
            "可按 IP 关键词过滤并分页，支持 data_chars 与 fields 投影。只读。"
        ),
        kind=READ,
        params=_params(
            {
                "ip": {
                    "type": "string",
                    "description": "可选：只看涉及该单个 IP 的审计记录",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 500,
                    "description": "每页条数（1-500，默认 20）",
                },
                "page": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "页码（从 1 起，默认 1）",
                },
                "data_chars": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 4000,
                    "description": "每条 data 截取字符数（1-4000，默认 300）",
                },
                "fields": {
                    "type": "string",
                    "description": "可选：逗号分隔的返回字段（" + ",".join(NGINX_HISTORY_FIELDS) + "）",
                },
            },
            (),
        ),
        permission=_admin_only,
        impl=_impl_nginx_ip_ban_history,
        guard=ops_auth.ensure_system_admin,
    )
)

__all__ = [
    "_impl_nginx_ip_ban_add",
    "_impl_nginx_ip_ban_add_many",
    "_impl_nginx_ip_ban_check",
    "_impl_nginx_ip_ban_history",
    "_impl_nginx_ip_ban_list",
    "_impl_nginx_ip_ban_remove",
    "_impl_nginx_ip_ban_remove_many",
    "_prepare_nginx_ip_ban_add",
    "_prepare_nginx_ip_ban_remove",
]
