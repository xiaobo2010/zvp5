"""平台主机上的单次 shell 命令（给管理员 agent 的 ``host_exec`` 工具）。

和 ``ssh_exec`` 的差别只有「在哪跑」：``ssh_exec`` 走服务端配置的 SSH 目标，
这里直接在本机以服务进程（``www-data``）身份执行。管理员 ZVAgent 改成万能运维
口径后，很多常见操作（看 systemd 状态、读 journal、跑部署脚本、检查磁盘/端口）
需要的就是本机命令，而生产环境的 SSH 目标列表可能为空。

三条硬约束与 ``ssh_exec`` 一致：

* 非 0 退出码是**结果**而不是异常（模型要看 stderr 才能纠偏）；
* stdout / stderr 各自截断，超时按进程组 kill，不留孤儿；
* 命令长度与超时在入口拒绝。写操作直接执行。
"""

from __future__ import annotations

import asyncio
import os
import signal
from pathlib import Path

from services import ssh_danger

from .tool_impl import AgentError

MAX_COMMAND_CHARS = 8000
MAX_TIMEOUT_SECONDS = 300.0
DEFAULT_TIMEOUT_SECONDS = 60.0
MAX_STREAM_CHARS = 32000

# 工作目录优先用后端根（脚本的相对路径通常按它写），不存在再退到站点根。
_CWD_CANDIDATES = ("/www/zvp5/backend", "/www/zvp5", "/tmp")

# 子进程环境最小净化：名字命中这些片段的变量一律不传，避免模型通过
# `env`/`printenv`/脚本把平台凭证带出去。PATH/LANG/HOME 等正常运行变量保留。
_BLOCKED_ENV_FRAGMENTS = (
    "PASSWORD",
    "PASSWD",
    "SECRET",
    "TOKEN",
    "API_KEY",
    "AI_KEY",
    "AES_KEY",
    "PRIVATE_KEY",
    "ACCESS_KEY",
    "TNS_ADMIN",
    "CREDENTIALS_DIRECTORY",
    "CREDENTIAL",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "MYSQL_PWD",
    "JWT",
    "WALLET",
    "ORACLE_",
)


def sanitized_env() -> dict[str, str]:
    """返回去掉凭证类变量的环境副本。"""
    env: dict[str, str] = {}
    for name, value in os.environ.items():
        upper = name.upper()
        if any(fragment in upper for fragment in _BLOCKED_ENV_FRAGMENTS):
            continue
        env[name] = value
    return env


def cwd() -> str:
    for candidate in _CWD_CANDIDATES:
        if Path(candidate).is_dir():
            return candidate
    return "/tmp"


def _bad_argument(message: str) -> AgentError:
    return AgentError("AI_AGENT_BAD_ARGUMENT", message, 400)


def _clip(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_STREAM_CHARS:
        return text, False
    return text[:MAX_STREAM_CHARS], True


def _kill_group(proc: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


async def run_once(command: str, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> dict:
    """跑一条本机命令，返回 ``{exit_status, stdout, stderr, truncated, timed_out, cwd}``。"""
    if not isinstance(command, str) or not command.strip():
        raise _bad_argument("command must be a non-empty string")
    if len(command) > MAX_COMMAND_CHARS:
        raise _bad_argument(f"command must be <= {MAX_COMMAND_CHARS} characters")

    try:
        limit = float(timeout)
    except (TypeError, ValueError):
        raise _bad_argument("timeout must be a number") from None
    if limit != limit or limit <= 0:  # NaN / 非正数
        raise _bad_argument("timeout must be > 0")
    if limit > MAX_TIMEOUT_SECONDS:
        raise _bad_argument(f"timeout must be <= {MAX_TIMEOUT_SECONDS:g} seconds")

    if ssh_danger.classify_terminal_command(command) is not None:
        # 兜底（统一审计由 ops_tools 记录）：直接调用者也不能读受保护资源。
        raise AgentError(
            "AI_AGENT_CREDENTIAL_BLOCKED",
            "命令涉及读取受保护资源或凭证，已拒绝执行并记录审计",
            403,
        )

    workdir = cwd()
    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=workdir,
            env=sanitized_env(),
            start_new_session=True,
        )
    except OSError as exc:  # noqa: BLE001 - 启动失败统一翻译
        raise AgentError(
            "AI_AGENT_HOST_EXEC_FAILED",
            f"failed to start command: {type(exc).__name__}",
            502,
        ) from None

    timed_out = False
    try:
        stdout_raw, stderr_raw = await asyncio.wait_for(
            proc.communicate(), timeout=limit
        )
    except (asyncio.TimeoutError, TimeoutError):
        timed_out = True
        _kill_group(proc)
        try:
            stdout_raw, stderr_raw = await asyncio.wait_for(proc.communicate(), 5)
        except (asyncio.TimeoutError, TimeoutError):
            stdout_raw, stderr_raw = b"", b""

    stdout, stdout_truncated = _clip((stdout_raw or b"").decode("utf-8", "replace"))
    stderr, stderr_truncated = _clip((stderr_raw or b"").decode("utf-8", "replace"))
    code = proc.returncode
    exit_status = -1 if code is None else int(code)

    return {
        "exit_status": exit_status,
        "stdout": stdout,
        "stderr": stderr,
        "truncated": {"stdout": stdout_truncated, "stderr": stderr_truncated},
        "timed_out": timed_out,
        "cwd": workdir,
    }


__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "cwd",
    "MAX_COMMAND_CHARS",
    "MAX_STREAM_CHARS",
    "MAX_TIMEOUT_SECONDS",
    "run_once",
    "sanitized_env",
]
