"""Agent Nginx IP 封禁工具（1 读 + 2 提案写）。

安全边界：
- 仅 ``admin`` 可见且可执行（``permission=_admin_only`` + ``guard=ops_auth.ensure_system_admin``）。
- 写操作（``nginx_ip_ban_add`` / ``nginx_ip_ban_remove``）走 ``proposal`` +
  ``WRITE_AUTH_ACTION`` 双人 TOTP 确认；``prepare`` 与 ``impl`` 均校验 target、IP 与 reason。
- 不经过 shell 或 ``host_exec``；经 :mod:`services.agent.nginx_ip_ban` 原子写 inbox
  并等待 root 侧受限 helper 处理后写回 results。

能力边界（本版本）：
- 只承诺**后端本机 normal target**；模型可见的 target 只有 ``normal``。
  ``edge`` 仍由 helper 支持，但只留给本机受控运维，前端 Agent 没有生产者。
- 不提供 SSH / HTTP 中继，不做跨机封禁。
"""

from __future__ import annotations

from . import nginx_ip_ban, ops_auth
from .ops_tools import WRITE_AUTH_ACTION, _admin_only, _cap, _draft, _params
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
            "内网/回环/保留及配置保护地址）。写操作：先出提案并需另一位管理员动态码确认；"
            "只影响本机 normal target。"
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
            "可信管理操作：允许解封内网或已加入保护名单的地址。写操作：先出提案并需另一位"
            "管理员动态码确认；只影响本机 normal target。"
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

__all__ = [
    "_impl_nginx_ip_ban_add",
    "_impl_nginx_ip_ban_list",
    "_impl_nginx_ip_ban_remove",
    "_prepare_nginx_ip_ban_add",
    "_prepare_nginx_ip_ban_remove",
]
