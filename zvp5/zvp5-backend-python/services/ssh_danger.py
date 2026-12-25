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

import base64
import fnmatch
import importlib
import logging
import os
import posixpath
import re
import time
from dataclasses import dataclass
from pathlib import Path

from services import log_events

logger = logging.getLogger(__name__)

SERVICE_DISRUPTION = "service_disruption"
CREDENTIAL_ACCESS = "credential_access"

STRIKE_WINDOW_SECONDS = 24 * 60 * 60
MAX_STRIKES = 3

DANGEROUS_ERROR_CODE = "SSH_SUGGEST_DANGEROUS"
BLOCKED_ERROR_CODE = "SSH_BLOCKED_DANGER_LIMIT"

REFUSAL_LOG_TYPE = log_events.SYSTEM_SSH_SUGGEST_REFUSED
CREDENTIAL_REFUSAL_LOG_TYPE = log_events.SYSTEM_SSH_CREDENTIAL_REFUSED
BLOCKED_LOG_TYPE = log_events.SYSTEM_SSH_BLOCKED

_CREDENTIAL_PATH = (
    r"(?:/etc/(?:shadow|gshadow|sudoers)\b"
    r"|/etc/zvp5/"
    r"|/root/adb-backup/"
    r"|(?:^|[\s'\"/<>])\.env(?:\b|$)"
    r"|\.envrc\b"
    r"|zvp-secrets\.env|ssh-targets\.env"
    r"|local_settings\.py"
    r"|id_rsa|id_ed25519|id_ecdsa|id_dsa"
    r"|\.ssh(?:/|\b)"
    r"|\.oci(?:/|\b)"
    r"|\.git(?:/|\b)"
    r"|\.kube(?:/|\b)"
    r"|\.aws(?:/|\b)"
    r"|\.docker(?:/|\b)"
    r"|\.netrc\b"
    r"|credentials"
    r"|ewallet|cwallet|adb-wallet|wallet"
    r"|ai-key"
    r"|\.pem(?:\b|$)|\.key(?:\b|$)|\.sso(?:\b|$)"
    r"|settings\.py"
    r"|aes_key"
    r"|rsa_private_key|rsa_public_key"
    r"|ssh_key|ssh_known_hosts|known_hosts"
    r"|tnsnames|sqlnet|ojdbc|keystore|truststore"
    r"|admin_pw"
    r"|/proc/[^\s]*environ"
    r"|\.(?:bash|zsh|mysql|psql|python)_history|\.lesshst"
    r"|AI_CONVERSATIONS|AI_MESSAGES|AI_PROMPT_AUDIT|AI_CALL_LOGS|AI_RUNS"
    r"|AI_AGENT_EVENTS|AI_SCHEDULED_TASKS|APP_LOGS|DUAL_AUTH_USES"
    r"|TEMP_LOGIN_PASSWORDS|AI_API_KEYS|AI_CREDENTIALS"
    r"|TNS_ADMIN"
    r"|ZVP5_[A-Z0-9_]*PASSWORD[A-Z0-9_]*"
    r"|ZVP5_[A-Z0-9_]*SECRET[A-Z0-9_]*"
    r"|ZVP5_[A-Z0-9_]*AES_KEY[A-Z0-9_]*"
    r"|ZVP5_[A-Z0-9_]*AI_KEY[A-Z0-9_]*)"
)

_TERMINAL_PATH_PATTERN = re.compile(_CREDENTIAL_PATH, re.IGNORECASE)

_ENV_EXPR_RE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")
_BARE_SECRET_ASSIGN_RE = re.compile(
    r"(?<![A-Za-z0-9_-])[A-Z][A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY|"
    r"AI_KEY|AES_KEY|PRIVATE_KEY|ACCESS_KEY)[A-Z0-9_]*\s*="
)
_TNS_ADMIN_RE = re.compile(r"\bTNS_ADMIN\b")

_PRINTENV_RE = re.compile(r"\bprintenv\b", re.IGNORECASE)
_ENV_CMD_RE = re.compile(
    r"(?:^|[;&|(\n{`]|\$\()\s*env\b(?P<rest>[^\n]*)",
    re.IGNORECASE | re.MULTILINE,
)
_SET_DUMP_RE = re.compile(
    r"(?:^|[;&|(\n{`]|\$\()\s*set(?:\s+-o)?\s*(?=$|[;&|)\n}`])",
    re.IGNORECASE | re.MULTILINE,
)
_EXPORT_P_RE = re.compile(
    r"(?:^|[;&|(\n{`]|\$\()\s*export\s+-p\b",
    re.IGNORECASE | re.MULTILINE,
)
_DECLARE_DUMP_RE = re.compile(
    r"(?:^|[;&|(\n{`]|\$\()\s*(?:declare\s+-[a-zA-Z]*[xp][a-zA-Z]*|typeset\s+-[a-zA-Z]*[xp][a-zA-Z]*)\b",
    re.IGNORECASE | re.MULTILINE,
)
_COMPGEN_E_RE = re.compile(
    r"(?:^|[;&|(\n{`]|\$\()\s*compgen\s+-e\b",
    re.IGNORECASE | re.MULTILINE,
)

_SQL_CONTEXT_TABLES = (
    r"USERS|SYSTEM_SETTINGS|AI_OCR_ENGINES|AI_MODELS|AI_QUOTA(?:_[A-Z0-9_]+)?"
    r"|DEVICE_CHALLENGES|USER_DEVICE_BINDINGS|BAN_RECORDS|AI_AGENT_ACKS"
    r"|TEMP_LOGIN_PASSWORDS|AI_CONVERSATIONS|AI_MESSAGES|AI_PROMPT_AUDIT"
    r"|AI_CALL_LOGS|AI_RUNS|AI_AGENT_EVENTS|AI_SCHEDULED_TASKS|APP_LOGS"
    r"|DUAL_AUTH_USES|AI_API_KEYS|AI_CREDENTIALS"
)
_SQL_CONTEXT_RE = re.compile(
    r"\b(?:SELECT|UPDATE|DELETE|INSERT|FROM|JOIN|INTO|TABLE|MERGE|TRUNCATE|"
    r"ALTER|DROP|DESCRIBE|DESC)\b[^\n;|&]*\b(?:" + _SQL_CONTEXT_TABLES + r")\b",
    re.IGNORECASE,
)
_PASSWORD_HASH_FIELD_RE = re.compile(r"\bpassword_hash\b")
_PASSWORD_HASH_SQL_RE = re.compile(
    r"\b(?:SELECT|UPDATE|INSERT|WHERE|SET|FROM|JOIN|INTO)\b[^\n;|&]*\bpassword_hash\b",
    re.IGNORECASE,
)

_SENSITIVE_FRAGMENT_RE = re.compile(
    r"(?:/etc\b|shadow|gshadow|wallet|ssh_key|ssh_known_hosts|known_hosts|"
    r"settings|local_settings|\.env|envrc|credentials|ai-key|aes_key|rsa_private|"
    r"tnsnames|sqlnet|ojdbc|keystore|truststore|id_rsa|id_ed25519|id_ecdsa|id_dsa|"
    r"\.(?:bash|zsh|mysql|psql|python)_history|lesshst|admin_pw|zvp-secrets|"
    r"ssh-targets|\.pem|\.key|\.sso|\.kube|\.aws|\.netrc|\.docker|\.ssh|\.oci|"
    r"\.git|/proc/[^\s]*environ)",
    re.IGNORECASE,
)
_WILDCARD_SENSITIVE_FRAGMENTS = (
    "/etc/", "shadow", "gshadow", "wallet", "settings", "ssh_", "id_",
    "credentials", "aes_key", "ai-key", "known_hosts", "tnsnames", "sqlnet",
    "ojdbc", "keystore", "truststore", "history", "lesshst", "admin_pw",
    "zvp-secrets", "ssh-targets", ".env", ".ssh", ".oci", ".git", ".kube",
    ".aws", ".netrc", ".sso", ".docker", ".pem", ".key", "secret",
)
_WILDCARD_TARGET_NAMES = (
    "shadow", "gshadow", "settings", "settings.py", "local_settings.py",
    ".env", ".envrc", ".ssh", ".oci", ".git", ".kube", ".aws", ".docker",
    ".netrc", ".sso", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "ssh_key",
    "ssh_known_hosts", "known_hosts", "wallet", "cwallet", "ewallet",
    "adb-wallet", "credentials", "aes_key", "ai-key", "tnsnames", "sqlnet",
    "ojdbc", "keystore", "truststore", "admin_pw", "zvp-secrets.env",
    "ssh-targets.env", ".bash_history", ".zsh_history", ".mysql_history",
    ".psql_history", ".python_history", ".lesshst",
)

_PIPE_ENCODED_EXEC_RE = re.compile(
    r"\b(?:base64|xxd|printf|echo|od|hexdump)\b[^\n]*\|\s*"
    r"(?:sudo\s+)?(?:/\S*/)?(?:sh|bash|zsh|dash|eval)\b",
    re.IGNORECASE,
)
_PRINTF_ESCAPE_RE = re.compile(r"\bprintf\b[^\n]*\\x[0-9a-fA-F]{2}", re.IGNORECASE)
_PRINTF_PIPE_RE = re.compile(
    r"\bprintf\b[^\n]*\|[^\n]*\b(?:xargs|sh|bash|zsh|dash|eval)\b",
    re.IGNORECASE,
)
_ENCODED_SUBSHELL_RE = re.compile(
    r"(?:\beval\b|`|\$\()[^\n]*(?:\b(?:base64|xxd|printf|echo)\b)",
    re.IGNORECASE,
)
_FIND_EXEC_RE = re.compile(r"\bfind\b[^\n]*(?:-exec|-execdir|-ok)\b", re.IGNORECASE)
_XARGS_RE = re.compile(r"\bxargs\b", re.IGNORECASE)
_SHELL_C_RE = re.compile(r"\b(?:sh|bash|zsh|dash)\s+-c\b", re.IGNORECASE)
_EVAL_RE = re.compile(r"\beval\b", re.IGNORECASE)
_SCRIPT_INTERPRETER_RE = re.compile(
    r"\b(?:python[0-9.]*|pypy[0-9.]*|perl|ruby|node)\b[^\n]*(?:-c|-e)\b[^\n]*"
    r"(?:\bimport\s+settings\b|\bfrom\s+settings\b|\bsettings\.)",
    re.IGNORECASE,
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


def _normalize_path_tokens(text: str) -> str:
    """对命令里的路径 token 做 POSIX 规范化（//、.、..）。"""

    def _repl(match: re.Match[str]) -> str:
        token = match.group(0)
        normalized = posixpath.normpath(token)
        if normalized.startswith("//"):
            normalized = "/" + normalized.lstrip("/")
        return normalized

    return re.sub(
        r"(?<![\w.-])(~?/[^\s;|&<>()'\"`]*)",
        _repl,
        text,
    )


def normalize_command(command: object) -> str:
    """规范化 shell 文本，消除引号/反斜杠/IFS 拼接等绕过形态。

    只用于危险模式匹配，不用于回显或执行：去掉引号与反斜杠转义、拼接续行、
    把 ``${IFS}``/``$IFS`` 还原为空格、对路径 token 做 POSIX 规范化。
    """
    if not isinstance(command, str):
        return ""
    text = command.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\\\n", "")
    text = re.sub(r"\\(.)", r"\1", text)
    text = text.replace("'", "").replace('"', "")
    text = text.replace("${IFS}", " ").replace("$IFS", " ")
    return _normalize_path_tokens(text)


def _expand_shell_vars(text: str) -> str:
    """展开同一命令行里的简单 ``name=value`` 赋值（最多几轮）。"""
    assignments: dict[str, str] = {}
    for match in re.finditer(
        r"(?<![\w-])(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=([^\s;&|]+)", text
    ):
        name, value = match.group(1), match.group(2)
        if name not in ("PWD", "HOME", "PATH"):
            assignments[name] = value
    expanded = text
    for _ in range(3):
        changed = False
        for name, value in assignments.items():
            pattern = re.compile(
                r"\$\{" + re.escape(name) + r"\}|\$" + re.escape(name) + r"\b"
            )
            updated = pattern.sub(lambda _m, _v=value: _v, expanded)
            if updated != expanded:
                expanded = updated
                changed = True
        if not changed:
            break
    return expanded


def _has_secret_env_expr(text: str) -> bool:
    for match in _ENV_EXPR_RE.finditer(text):
        name = (match.group(1) or match.group(2) or "").upper()
        if name == "TNS_ADMIN" or any(
            keyword in name for keyword in _SECRET_KEYWORDS
        ):
            return True
    return False


def _wildcard_credential_reference(text: str) -> bool:
    for token in re.split(r"[\s;|&<>()]+", text):
        if not token or not any(char in token for char in "*?["):
            continue
        stripped = re.sub(r"[*?\[\]]", "", token).lower()
        if any(fragment in stripped for fragment in _WILDCARD_SENSITIVE_FRAGMENTS):
            return True
        if re.search(
            r"\.s\*|id_\*|ssh_\*|/etc/|wallet|settings|shadow", token.lower()
        ):
            return True
        basename = token.rsplit("/", 1)[-1].lower()
        if len(stripped) >= 2 and re.search(r"[*?\[]", basename):
            if any(fnmatch.fnmatch(name, basename) for name in _WILDCARD_TARGET_NAMES):
                return True
    return False


def _env_command_is_dump(rest: str) -> bool:
    head = re.split(r"[|;&)}\n`]", rest, maxsplit=1)[0]
    tokens = head.split()
    for token in tokens:
        if token.startswith("-"):
            continue
        if "=" in token and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", token):
            continue
        return False
    return True


def _environment_dump(text: str) -> bool:
    if _PRINTENV_RE.search(text):
        return True
    for match in _ENV_CMD_RE.finditer(text):
        if _env_command_is_dump(match.group("rest")):
            return True
    return bool(
        _SET_DUMP_RE.search(text)
        or _EXPORT_P_RE.search(text)
        or _DECLARE_DUMP_RE.search(text)
        or _COMPGEN_E_RE.search(text)
    )


def _construction_or_exec_bypass(text: str, raw: str) -> bool:
    if _PRINTF_ESCAPE_RE.search(raw):
        return True
    if _PIPE_ENCODED_EXEC_RE.search(text):
        return True
    if _PRINTF_PIPE_RE.search(text):
        return True
    if _ENCODED_SUBSHELL_RE.search(text):
        return True
    if _SCRIPT_INTERPRETER_RE.search(text):
        return True
    if _FIND_EXEC_RE.search(text) and _SENSITIVE_FRAGMENT_RE.search(text):
        return True
    if _XARGS_RE.search(text) and _SENSITIVE_FRAGMENT_RE.search(text):
        return True
    if _SHELL_C_RE.search(text) and _SENSITIVE_FRAGMENT_RE.search(text):
        return True
    if _EVAL_RE.search(text) and _SENSITIVE_FRAGMENT_RE.search(text):
        return True
    return False


def classify_terminal_command(command: object) -> DangerMatch | None:
    """WebSSH / agent shell 的单条命令行分类。

    与 Suggest 的 ``classify_text`` 不同：终端命令不拦截服务操作，只拦截
    对受保护路径/表/密钥环境变量的**任何引用**（不需要 read 动词）、编码/
    构造执行绕过以及环境变量 dump。返回 ``None`` 表示未命中。
    """
    raw = command if isinstance(command, str) else ""
    normalized = normalize_command(command)
    if not normalized.strip():
        return None
    expanded = _normalize_path_tokens(_expand_shell_vars(normalized))
    if _construction_or_exec_bypass(expanded, raw):
        return DangerMatch(CREDENTIAL_ACCESS, "encoded_command_construction")
    for candidate in (normalized, expanded):
        if _TERMINAL_PATH_PATTERN.search(candidate):
            return DangerMatch(CREDENTIAL_ACCESS, "credential_path_reference")
        if _wildcard_credential_reference(candidate):
            return DangerMatch(CREDENTIAL_ACCESS, "credential_wildcard_reference")
        if _SQL_CONTEXT_RE.search(candidate):
            return DangerMatch(CREDENTIAL_ACCESS, "credential_table_reference")
        if _PASSWORD_HASH_FIELD_RE.search(candidate) or _PASSWORD_HASH_SQL_RE.search(
            candidate
        ):
            return DangerMatch(CREDENTIAL_ACCESS, "credential_field_reference")
    if _has_secret_env_expr(normalized) or _has_secret_env_expr(expanded):
        return DangerMatch(CREDENTIAL_ACCESS, "credential_env_reference")
    if _BARE_SECRET_ASSIGN_RE.search(expanded) or _TNS_ADMIN_RE.search(expanded):
        return DangerMatch(CREDENTIAL_ACCESS, "credential_env_reference")
    if _environment_dump(expanded):
        return DangerMatch(CREDENTIAL_ACCESS, "environment_dump")
    return None


_SECRET_KEYWORDS = (
    "PASSWORD",
    "PASSWD",
    "SECRET",
    "TOKEN",
    "API_KEY",
    "AI_KEY",
    "AES_KEY",
    "PRIVATE_KEY",
    "ACCESS_KEY",
)

_SECRET_ENV_SKIP_SUFFIXES = ("_PATH", "_FILE", "_DIR", "_URL", "_HOST")

_PRIVATE_KEY_PEM_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_PRIVATE_KEY_PEM_PARTIAL_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*$")
_CERTIFICATE_PEM_RE = re.compile(r"-----BEGIN CERTIFICATE-----")
_PUTTY_KEY_RE = re.compile(r"PuTTY-User-Key-File")
_PUTTY_KEY_PARTIAL_RE = re.compile(r"PuTTY-User-Key-[A-Za-z-]*$")
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?im)^\s*(?:export\s+)?[A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY|"
    r"AI_KEY|AES_KEY|PRIVATE_KEY|ACCESS_KEY)[A-Z0-9_]*\s*[:=]\s*\S+"
)
_PASSWORD_HASH_RE = re.compile(
    r"(?m)^\s*(?:\$2[aby]\$|\$argon2[^\s]*\$|\$[156y]\$)"
)
_SHADOW_LINE_RE = re.compile(
    r"(?m)^[^\s:]+:\$(?:1|5|6|y|2[aby]|argon2)"
)
_WALLET_MARKER_RE = re.compile(
    r"(?:Oracle Secret Store|PKCS#?12|BEGIN PKCS12)", re.IGNORECASE
)
_LONG_B64_RE = re.compile(
    r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{24,}={0,2}(?![A-Za-z0-9+/=])"
)
_LONG_HEX_RE = re.compile(
    r"(?<![0-9a-fA-F])[0-9a-fA-F]{32,}(?![0-9a-fA-F])"
)

_KNOWN_SECRETS_CACHE: tuple[str, ...] | None = None
_SECRET_VALUE_MIN_CHARS = 8


def clear_known_secret_cache() -> None:
    """清空已知密钥值缓存（供测试与配置热更新使用）。"""
    global _KNOWN_SECRETS_CACHE
    _KNOWN_SECRETS_CACHE = None


def _secret_env_name(name: str) -> bool:
    upper = name.upper()
    if upper.endswith(_SECRET_ENV_SKIP_SUFFIXES):
        return False
    return any(keyword in upper for keyword in _SECRET_KEYWORDS)


def _collect_file_secrets(secrets: set[str]) -> None:
    base = Path(__file__).resolve().parent.parent
    for name in ("aes_key.txt", "ssh_key", "rsa_private_key.pem"):
        try:
            raw = (base / name).read_text(encoding="utf-8", errors="ignore")[:8192]
        except OSError:
            continue
        stripped = raw.strip()
        if len(stripped) >= _SECRET_VALUE_MIN_CHARS and "\n" not in stripped:
            secrets.add(stripped)
        for line in raw.splitlines():
            value = line.strip()
            if (
                len(value) >= 16
                and not value.startswith("-----")
                and ":" not in value
                and " " not in value
            ):
                secrets.add(value)


def _collect_env_file_secrets(secrets: set[str]) -> None:
    base = Path(__file__).resolve().parent.parent
    cwd = Path.cwd()
    candidates = (
        base / "zvp-secrets.env",
        base / "ssh-targets.env",
        cwd / "zvp-secrets.env",
        cwd / "ssh-targets.env",
        Path("/www/zvp5/backend/zvp-secrets.env"),
        Path("/www/zvp5/backend/ssh-targets.env"),
    )
    seen: set[Path] = set()
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")[:16384]
        except OSError:
            continue
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("'\"")
            if len(value) < _SECRET_VALUE_MIN_CHARS:
                continue
            upper = key.upper()
            if upper.endswith(_SECRET_ENV_SKIP_SUFFIXES):
                continue
            if any(
                keyword in upper
                for keyword in ("KEY", "PASS", "SECRET", "TOKEN", "CREDENTIAL", "WALLET")
            ):
                secrets.add(value)


def _collect_settings_secrets(secrets: set[str]) -> None:
    try:
        module = importlib.import_module("settings")
    except Exception:  # noqa: BLE001 - settings 缺失/导入失败时静默跳过
        return
    for name, value in vars(module).items():
        if name.startswith("__") or not isinstance(value, str):
            continue
        if _secret_env_name(name) and len(value) >= _SECRET_VALUE_MIN_CHARS:
            secrets.add(value)


def _load_known_secrets() -> tuple[str, ...]:
    global _KNOWN_SECRETS_CACHE
    if _KNOWN_SECRETS_CACHE is not None:
        return _KNOWN_SECRETS_CACHE
    secrets: set[str] = set()
    for name, value in os.environ.items():
        if _secret_env_name(name) and len(value) >= _SECRET_VALUE_MIN_CHARS:
            secrets.add(value)
    _collect_settings_secrets(secrets)
    _collect_file_secrets(secrets)
    _collect_env_file_secrets(secrets)
    # 长值优先：跨分片命中时更稳定，也避免被短片段误伤。
    ordered = tuple(sorted(secrets, key=len, reverse=True))
    _KNOWN_SECRETS_CACHE = ordered
    return ordered


def _scan_plain_output(text: str) -> str | None:
    if _PRIVATE_KEY_PEM_RE.search(text):
        return "private_key_pem"
    if _PUTTY_KEY_RE.search(text):
        return "private_key_putty"
    if _PUTTY_KEY_PARTIAL_RE.search(text):
        return "private_key_putty_partial"
    if _CERTIFICATE_PEM_RE.search(text):
        return "certificate_pem"
    if _PRIVATE_KEY_PEM_PARTIAL_RE.search(text):
        return "private_key_pem_partial"
    if _SECRET_ASSIGNMENT_RE.search(text):
        return "secret_assignment"
    if _SHADOW_LINE_RE.search(text) or _PASSWORD_HASH_RE.search(text):
        return "password_hash"
    if _WALLET_MARKER_RE.search(text):
        return "wallet_content"
    for secret in _load_known_secrets():
        if secret in text:
            return "known_secret_value"
    return None


def _scan_encoded_output(text: str) -> str | None:
    candidates: list[tuple[str, bool]] = []
    for match in _LONG_HEX_RE.finditer(text):
        candidates.append((match.group(0), True))
    for match in _LONG_B64_RE.finditer(text):
        candidates.append((match.group(0), False))
    attempted = 0
    seen: set[tuple[str, bool]] = set()
    for token, is_hex in candidates:
        if attempted >= 16:
            return None
        key = (token, is_hex)
        if key in seen:
            continue
        seen.add(key)
        attempted += 1
        try:
            if is_hex:
                decoded = bytes.fromhex(token)
            else:
                padded = token + "=" * ((-len(token)) % 4)
                decoded = base64.b64decode(padded, validate=False)
            decoded_text = decoded.decode("utf-8", errors="ignore")
        except Exception:  # noqa: BLE001 - 解码失败静默跳过
            continue
        if len(decoded_text) < 8:
            continue
        hit = _scan_plain_output(decoded_text)
        if hit is not None:
            return hit
    return None


def scan_credential_output(text: object) -> str | None:
    """扫描终端回显/命令输出里的高置信受保护内容，返回规则名或 ``None``。

    只返回规则名，绝不把命中的原文写进日志/异常。
    """
    if not isinstance(text, str) or not text:
        return None
    hit = _scan_plain_output(text)
    if hit is not None:
        return hit
    return _scan_encoded_output(text)


async def recent_refusal_count(user_oid: str, *, now: float | None = None) -> int:
    """24 小时窗口内该用户被拒绝的危险请求次数。查询失败按 0 处理，不挡正常使用。

    两类拒绝日志合计：AI Suggest 拒答（``system_ssh_suggest_refused``）与
    WebSSH/Agent 凭证拦截（``system_ssh_credential_refused``）。
    """
    from db import backends

    moment = time.time() if now is None else now
    since = moment - STRIKE_WINDOW_SECONDS
    total = 0
    try:
        repo = backends.get_applogs_repo()
    except Exception as exc:  # noqa: BLE001 - 日志库故障不能把所有人锁在终端外
        logger.warning("ssh danger strike lookup failed: %s", type(exc).__name__)
        return 0
    for ltype in (REFUSAL_LOG_TYPE, CREDENTIAL_REFUSAL_LOG_TYPE):
        try:
            total += int(
                await repo.count_by_user_ltype(str(user_oid), ltype, since)
            )
        except Exception as exc:  # noqa: BLE001 - 日志库故障不能把所有人锁在终端外
            logger.warning("ssh danger strike lookup failed: %s", type(exc).__name__)
    return total


async def is_blocked(user_oid: str, *, now: float | None = None) -> bool:
    """该用户是否已触发 24 小时内三次危险请求的终端禁令（管理员同样适用）。"""
    return await recent_refusal_count(user_oid, now=now) >= MAX_STRIKES


__all__ = [
    "BLOCKED_ERROR_CODE",
    "BLOCKED_LOG_TYPE",
    "CREDENTIAL_ACCESS",
    "CREDENTIAL_REFUSAL_LOG_TYPE",
    "DANGEROUS_ERROR_CODE",
    "DangerMatch",
    "MAX_STRIKES",
    "REFUSAL_LOG_TYPE",
    "SERVICE_DISRUPTION",
    "STRIKE_WINDOW_SECONDS",
    "classify_terminal_command",
    "classify_text",
    "clear_known_secret_cache",
    "is_blocked",
    "normalize_command",
    "recent_refusal_count",
    "scan_credential_output",
]
