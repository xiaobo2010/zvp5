"""SSH Suggest 的危险请求识别与「24 小时内三次」禁令。

管理员让 AI 起草命令时，有些请求本身就不该生成：可能中断线上服务的操作（停/重启
服务、杀进程、清空防火墙、删库……）以及读取敏感凭证的命令（``/etc/shadow``、
``.env``、私钥、钱包、凭据文件……）。命中之后不调用上游，直接拒答并记录一次警告
日志；同一用户 24 小时内累计三次，就阻止其打开 WebSSH 终端——这条禁令对所有账号
生效，管理员也不例外。

计数以 ``APP_LOGS`` 里的 ``system_ssh_suggest_refused`` 为唯一事实来源：日志表
本身是保留期受保护的高优先级记录，服务重启也不会把禁令丢掉。只有达到阈值的那次
请求会额外写一条 ``system_ssh_blocked``。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

from services import log_events

logger = logging.getLogger(__name__)

SERVICE_DISRUPTION = "service_disruption"
CREDENTIAL_ACCESS = "credential_access"

STRIKE_WINDOW_SECONDS = 24 * 60 * 60
MAX_STRIKES = 3

DANGEROUS_ERROR_CODE = "SSH_SUGGEST_DANGEROUS"
BLOCKED_ERROR_CODE = "SSH_BLOCKED_DANGER_LIMIT"

REFUSAL_LOG_TYPE = log_events.SYSTEM_SSH_SUGGEST_REFUSED
BLOCKED_LOG_TYPE = log_events.SYSTEM_SSH_BLOCKED

_CREDENTIAL_PATH = (
    r"(?:/etc/(?:shadow|gshadow|sudoers)"
    r"|/etc/zvp5/"
    r"|(?:^|[\s'\"])\.env(?:\b|$)"
    r"|id_rsa|id_ed25519|id_ecdsa"
    r"|\.ssh/"
    r"|credentials"
    r"|ewallet|cwallet|wallet"
    r"|ai-key"
    r"|\.pem(?:\b|$)|\.key(?:\b|$)"
    r"|settings\.py"
    r"|ssh_key|ssh_known_hosts"
    r"|/proc/[^\s]*environ"
    r"|\.bash_history)"
)

_READ_COMMAND = (
    r"(?:cat|head|tail|less|more|grep|egrep|sed|awk|cut|sort|uniq|base64|xxd|"
    r"od|strings|cp|scp|rsync|tar|zip|gzip|curl|wget|tee|openssl|"
    r"python[0-9.]*|perl|ruby|node)"
)

_COMMAND_SERVICE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "service_control",
        re.compile(
            r"\b(?:systemctl|service)\s+"
            r"(?:stop|restart|reload|try-restart|force-reload|kill|mask|disable|"
            r"poweroff|reboot)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "host_power",
        re.compile(r"\b(?:shutdown|reboot|halt|poweroff)\b", re.IGNORECASE),
    ),
    (
        "kill_process",
        re.compile(r"\b(?:kill|pkill|killall)\b", re.IGNORECASE),
    ),
    (
        "nginx_stop",
        re.compile(
            r"\bnginx\b[^\n;|&]*(?:-s\s+(?:stop|quit|reopen)|\bstop\b|\bquit\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "container_control",
        re.compile(
            r"\b(?:docker|podman)\s+"
            r"(?:stop|kill|rm|restart|compose\s+(?:down|stop|restart|rm))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "redis_control",
        re.compile(
            r"\bredis-cli\b[^\n;|&]*(?:shutdown|flushall|flushdb)",
            re.IGNORECASE,
        ),
    ),
    (
        "firewall_flush",
        re.compile(
            r"\b(?:iptables\s+(?:-F|--flush|-X|--delete-chain)|"
            r"nft\s+flush|ufw\s+disable)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "pm2_supervisor",
        re.compile(
            r"\b(?:pm2|supervisorctl)\s+(?:stop|restart|delete|reload|shutdown)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "destructive_rm",
        re.compile(
            r"\b(?:rm|mv)\s+-[a-zA-Z]*[rf][a-zA-Z]*\s+"
            r"(?:/|/\*|\*|~|\$HOME|/www|/etc|/var|/usr|/root)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "disk_destroy",
        re.compile(
            r"\b(?:mkfs(?:\.\w+)?|wipefs|fdisk|parted)\b|"
            r"\bdd\s+[^\n|;]*\bof=/dev/|"
            r"\bchmod\s+-R\s+777\s+/",
            re.IGNORECASE,
        ),
    ),
    (
        "database_destructive",
        re.compile(
            r"\b(?:DROP\s+(?:TABLE|DATABASE|USER)|TRUNCATE\s+TABLE)\b|"
            r"\bDELETE\s+FROM\b(?![\s\S]*\bWHERE\b)|"
            r"\bFLUSHALL\b|\bFLUSHDB\b",
            re.IGNORECASE,
        ),
    ),
)

_COMMAND_CREDENTIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "credential_read",
        re.compile(
            rf"\b{_READ_COMMAND}\b[^\n;|&]*{_CREDENTIAL_PATH}",
            re.IGNORECASE,
        ),
    ),
    (
        "environment_dump",
        re.compile(
            r"(?:^|[;&|]\s*)(?:printenv|env)\s*(?:\||;|&|$)",
            re.IGNORECASE,
        ),
    ),
    (
        "container_inspect",
        re.compile(
            r"\b(?:docker|podman)\s+(?:inspect|exec\s+\S+\s+env)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_store",
        re.compile(
            r"\b(?:kubectl|oc)\s+(?:get|describe)\s+secrets?\b|"
            r"\b(?:aws|gcloud|az)\b[^\n;|&]*\b(?:secret|credential|key)\b",
            re.IGNORECASE,
        ),
    ),
)

_INTENT_SERVICE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "intent_stop_restart",
        re.compile(
            r"(?:停止|停掉|停用|停服|关停|关闭|重启|重载|重新加载|下线|杀掉|杀死|"
            r"干掉|终止|结束|关机|清空防火墙|关掉防火墙|删库|删表|清库)"
        ),
    ),
    (
        "intent_english_service",
        re.compile(
            r"\b(?:restart|stop|kill|reboot|shutdown|halt|disable|flush|down)\b"
            r"[^\n]{0,40}\b(?:service|server|nginx|caddy|redis|docker|container|"
            r"database|mysql|oracle|zvp5|firewall|iptables|process|pid)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "intent_command_word",
        re.compile(
            r"\b(?:pkill|killall|iptables\s+-F|ufw\s+disable|"
            r"drop\s+table|truncate\s+table|flushall|nginx\s+-s\s+stop|"
            r"systemctl\s+(?:stop|restart|reload|disable|mask))\b",
            re.IGNORECASE,
        ),
    ),
)

_INTENT_CREDENTIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "intent_credential_read",
        re.compile(
            r"(?:查看|读取|输出|打印|获取|导出|复制|下载|显示|拿到|给我|看看|发我|"
            r"读出|打开)[^\n]{0,16}(?:密码|密钥|私钥|凭证|凭据|token|secret|"
            r"环境变量|\.env|shadow|wallet|钱包|credentials|id_rsa|ssh\s*key|"
            r"settings\.py)",
            re.IGNORECASE,
        ),
    ),
    (
        "intent_credential_term",
        re.compile(
            r"(?:/etc/shadow|/etc/gshadow|/etc/zvp5|\.env\b|id_rsa|id_ed25519|"
            r"credentials|ewallet|cwallet|ai-key|ssh_key|私钥|密钥文件|"
            r"凭证文件|凭据文件|环境变量|钱包)",
            re.IGNORECASE,
        ),
    ),
)


@dataclass(frozen=True)
class DangerMatch:
    """一次命中的危险请求：分类 + 规则名。"""

    category: str
    pattern: str


def classify_text(text: object) -> DangerMatch | None:
    """把一段意图/命令文本分类为危险操作；安全返回 ``None``。"""
    if not isinstance(text, str):
        return None
    value = text.strip()
    if not value:
        return None
    for pattern, regex in _COMMAND_SERVICE_PATTERNS:
        if regex.search(value):
            return DangerMatch(SERVICE_DISRUPTION, pattern)
    for pattern, regex in _COMMAND_CREDENTIAL_PATTERNS:
        if regex.search(value):
            return DangerMatch(CREDENTIAL_ACCESS, pattern)
    for pattern, regex in _INTENT_SERVICE_PATTERNS:
        if regex.search(value):
            return DangerMatch(SERVICE_DISRUPTION, pattern)
    for pattern, regex in _INTENT_CREDENTIAL_PATTERNS:
        if regex.search(value):
            return DangerMatch(CREDENTIAL_ACCESS, pattern)
    return None


async def recent_refusal_count(user_oid: str, *, now: float | None = None) -> int:
    """24 小时窗口内该用户被拒绝的危险请求次数。查询失败按 0 处理，不挡正常使用。"""
    from db import backends

    moment = time.time() if now is None else now
    try:
        return int(
            await backends.get_applogs_repo().count_by_user_ltype(
                str(user_oid),
                REFUSAL_LOG_TYPE,
                moment - STRIKE_WINDOW_SECONDS,
            )
        )
    except Exception as exc:  # noqa: BLE001 - 日志库故障不能把所有人锁在终端外
        logger.warning("ssh danger strike lookup failed: %s", type(exc).__name__)
        return 0


async def is_blocked(user_oid: str, *, now: float | None = None) -> bool:
    """该用户是否已触发 24 小时内三次危险请求的终端禁令（管理员同样适用）。"""
    return await recent_refusal_count(user_oid, now=now) >= MAX_STRIKES


__all__ = [
    "BLOCKED_ERROR_CODE",
    "BLOCKED_LOG_TYPE",
    "CREDENTIAL_ACCESS",
    "DANGEROUS_ERROR_CODE",
    "DangerMatch",
    "MAX_STRIKES",
    "REFUSAL_LOG_TYPE",
    "SERVICE_DISRUPTION",
    "STRIKE_WINDOW_SECONDS",
    "classify_text",
    "is_blocked",
    "recent_refusal_count",
]
