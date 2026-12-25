"""运维工具（契约 ``docs/AI_AGENT_OPS_DESIGN.md`` §4）：5 读 + 8 写。

三条不变量，实现里都能找到对应的一行：

1. **能力由封闭注册表决定**。文件名与上限取 ``services/file_ops.py`` 的既有
   常量（不另立一套），工具层只做「形状翻译 + 参数收敛」。
2. **写操作直接执行**。写工具注册时统一 ``direct=True``，不再建提案、不需要
   双人动态码；服务端仍现查账号有效且未封禁。通用数据库读写工具已移除，
   数据库管理动作只保留平台侧专门的诊断/维护端点与只读观测工具。
3. **权限现查**。``permission=_admin_only`` 只是快速入口；真正的校验是
   ``guard=ops_auth.ensure_active_operator``（每次查库确认账号有效与封禁状态）。

同步服务放在 ``asyncio.to_thread`` 里跑：``file_ops`` 是纯同步 IO，直接调用会卡住
整个事件循环（一次 ``list_dir`` 在十万条目录上就是几百毫秒）。
"""

from __future__ import annotations

import asyncio
import difflib
import fnmatch
import functools
import logging
import os
import pathlib
import re
from typing import Any, Awaitable, Callable

from services import credential_guard, db_content, file_ops, ssh_bridge, ssh_danger
from util.dual_auth import audit_system_op, resolve_names

from . import host_exec, ops_auth, ssh_exec, tool_impl
from .proposal import ProposalDraft
from .tool_impl import AgentError
from .tools import READ, WRITE, ToolDef, _register

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# 上限（结果给模型看的预算；服务层自己的上限不在这里重定义）
# --------------------------------------------------------------------------- #

# 与 ``executor.MAX_TOOL_RESULT_CHARS`` 同值：工具自己先截断，模型才看得见
# 「被截断了」这件事，而不是拿到一串断在半句上的 JSON。
MAX_TOOL_RESULT_CHARS = 16000

FS_LIST_MAX_ENTRIES = 500
FS_READ_MAX_BYTES = 65536
FS_READ_DEFAULT_BYTES = 12000
FS_GREP_MAX_RESULTS = 200
FS_GREP_DEFAULT_RESULTS = 80
FS_GREP_MAX_FILE_BYTES = 1024 * 1024
FS_GLOB_MAX_RESULTS = 500
DIFF_MAX_CHARS = 40000
NEW_FILE_PREVIEW_CHARS = 4000
SUMMARY_MAX_CHARS = 200

# 契约 §4.2：写工具确认时必须 TOTP。字符串会进 ``ToolDef.dual_auth_action``，
# 也是 ``util.dual_auth`` 的 action 名。
WRITE_AUTH_ACTION = "agent_write"


# --------------------------------------------------------------------------- #
# 脱敏（契约 §4.2「敏感值」）
# --------------------------------------------------------------------------- #

REDACT_PLACEHOLDER = "<redacted>"
REDACT_LONG_CHARS = 200

# 键名命中即整值抹掉：``password`` / ``api_key`` / ``token`` / ``secret`` 都算。
_SECRET_KEY_RE = re.compile(r"password|passwd|secret|token|key", re.I)
# 命令行形态：``--password=xxx`` / ``--api-key xxx`` / ``-token=x``。
_CLI_SECRET_RE = re.compile(
    r"(?i)(--?[a-z0-9_-]*(?:password|passwd|secret|token|key)[a-z0-9_-]*)"
    r"(\s*=\s*|\s+)(\S+)"
)
# ``mysql -p s3cret`` 这种短选项：``-p`` 本身不含关键词，只能单独认。
_SHORT_OPTION_SECRET_RE = re.compile(r"(?i)(^|\s)(-p)(\s*=\s*|\s+)(\S+)")
_TIGHT_SHORT_OPTION_SECRET_RE = re.compile(r"(?i)(^|\s)(-p)(?=\S)(\S+)")
_AUTH_HEADER_SECRET_RE = re.compile(
    r"(?i)\b(Authorization\s*:\s*(?:Bearer|Basic))\s+\S+"
)
# 环境变量形态：``TOKEN=xyz`` / ``MYSQL_PWD=...``（SSH 命令里最常见的一种泄露）。
_ENV_SECRET_RE = re.compile(
    r"(?i)\b([a-z0-9_]*(?:password|passwd|secret|token|key)[a-z0-9_]*)(\s*=\s*)(\S+)"
)


def _mask_secrets(text: str) -> str:
    """抹掉命令行/环境变量形态的敏感值（键值对与长字符串另由调用方处理）。"""
    masked = _AUTH_HEADER_SECRET_RE.sub(
        lambda match: f"{match.group(1)} {REDACT_PLACEHOLDER}",
        text,
    )
    masked = _SHORT_OPTION_SECRET_RE.sub(
        lambda match: (
            f"{match.group(1)}{match.group(2)}{match.group(3)}{REDACT_PLACEHOLDER}"
        ),
        masked,
    )
    masked = _TIGHT_SHORT_OPTION_SECRET_RE.sub(
        lambda match: (
            f"{match.group(1)}{match.group(2)}{REDACT_PLACEHOLDER}"
        ),
        masked,
    )
    masked = _CLI_SECRET_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}{REDACT_PLACEHOLDER}",
        masked,
    )
    return _ENV_SECRET_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}{REDACT_PLACEHOLDER}",
        masked,
    )


def _redact_text(text: str) -> str:
    masked = _mask_secrets(text)
    if len(masked) > REDACT_LONG_CHARS:
        # 长字符串本身可能就是正文/密钥材料：只留长度，内容一概不出摘要。
        return f"<len {len(masked)}>"
    return masked


def redact(value: Any) -> Any:
    """把敏感值换成占位符/长度标注，返回**副本**（不改入参）。

    用于 ``ARGS_SUMMARY`` 与事件摘要；``PREVIEW`` / ``ARGS_PAYLOAD`` 需要原文，
    不走这里。
    """
    if isinstance(value, dict):
        return {
            str(key): (
                REDACT_PLACEHOLDER
                if _SECRET_KEY_RE.search(str(key))
                else redact(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    return value


# --------------------------------------------------------------------------- #
# 通用小工具
# --------------------------------------------------------------------------- #


def _summary(text: str) -> str:
    """``ProposalDraft.summary``：人读一句话，≤200 字符，且**已脱敏**。

    与 :func:`redact` 的差别：这里长文本按**截断**处理而不是替换成 ``<len N>``
    ——摘要本来就是一句话，长路径/长命令截断后仍然可读，而 ``<len 250>`` 等于
    什么也没说。
    """
    return _mask_secrets(text)[:SUMMARY_MAX_CHARS]


def _service_error(exc: Exception) -> AgentError:
    """服务层异常 → 协议错误。状态码原样带过去（403/404/409/413 都有语义）。"""
    status = getattr(exc, "status_code", 400)
    try:
        status_code = int(status)
    except (TypeError, ValueError):
        status_code = 400
    detail = getattr(exc, "detail", None) or str(exc)
    return AgentError("AI_AGENT_TOOL_FAILED", str(detail), status_code)


def _translates_service_errors(
    func: Callable[..., Awaitable[Any]],
) -> Callable[..., Awaitable[Any]]:
    """``FileOpError`` / ``DbContentError`` → ``AgentError``。

    executor 只把 ``AgentError`` 的消息回给模型；不翻译的话模型看到的是
    「内部错误」，参数错了也不知道错在哪。
    """

    @functools.wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return await func(*args, **kwargs)
        except AgentError:
            raise
        except (file_ops.FileOpError, db_content.DbContentError) as exc:
            raise _service_error(exc) from None

    return wrapper


def _cap(payload: dict, limit: int = MAX_TOOL_RESULT_CHARS) -> dict:
    """结果后备截断：结构不重要时降级成「前缀文本 + 截断标记」。"""
    text = tool_impl.to_json_text(payload)
    if len(text) <= limit:
        return payload
    return {
        "kind": payload.get("kind", "result"),
        "truncated": True,
        "note": f"结果超过 {limit} 字符，已截断",
        "content": text[:limit],
    }


def parse_fields(value: Any, *, allowed: tuple[str, ...] | None = None) -> list[str] | None:
    """解析可选的字段投影参数（逗号分隔字符串或字符串列表）。

    ``None`` / 空串 → 不投影（返回完整对象）；给出 ``allowed`` 时拒绝未知字段，
    避免模型拼错列名却以为已经按需裁过。
    """
    if value is None:
        return None
    if isinstance(value, str):
        parts = [part.strip() for part in value.split(",") if part.strip()]
    elif isinstance(value, (list, tuple)):
        parts = [str(part).strip() for part in value if str(part).strip()]
    else:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "fields must be a string list", 400)
    if not parts:
        return None
    if allowed is not None:
        unknown = [part for part in parts if part not in allowed]
        if unknown:
            raise AgentError(
                "AI_AGENT_BAD_ARGUMENT",
                f"unknown field(s): {', '.join(unknown)}; allowed: {', '.join(allowed)}",
                400,
            )
    return list(dict.fromkeys(parts))


def project_fields(item: dict, fields: list[str] | None) -> dict:
    """按 ``fields`` 投影一个 dict；``None`` 时原样返回浅拷贝。"""
    if not fields:
        return dict(item)
    return {key: item.get(key) for key in fields if key in item}


def project_items(items: list[dict], fields: list[str] | None) -> list[dict]:
    """对列表内每个对象应用 :func:`project_fields`。"""
    if not fields:
        return items
    return [project_fields(item, fields) for item in items]


def _as_bool(value: Any) -> bool:
    """``bool("false")`` 是 True——模型给的布尔参数必须显式翻译。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return False


# --------------------------------------------------------------------------- #
# 提案草稿
# --------------------------------------------------------------------------- #


def _draft(summary: str, preview: dict) -> ProposalDraft:
    """``prepare`` 的返回值：一句人读摘要（已脱敏）+ 结构化预览。

    ``summary`` 是**展示**用的，所以先过 :func:`redact`；``preview`` 需要原文
    （确认界面和重放都靠它），不脱敏——它落 ``PREVIEW`` 列，不进事件摘要。
    """
    return ProposalDraft(summary=_summary(summary), preview=preview)


def _admin_only(user: dict) -> bool:
    """兼容旧引用：2026-12 产品决定全量放开工具权限，不再按角色快速否决。

    当前只校验请求来自一个已登录 dict（真正的门禁仍是 ``guard`` 现查库确认
    账号存在且未封禁）；保留函数名是因为其余工具模块仍在 import 它。
    """
    return isinstance(user, dict)


# --------------------------------------------------------------------------- #
# 读工具：文件
# --------------------------------------------------------------------------- #


@_translates_service_errors
async def _impl_fs_list(
    user: dict, path: str, limit: int = FS_LIST_MAX_ENTRIES, offset: int = 0
) -> dict:
    limit = max(1, min(int(limit), FS_LIST_MAX_ENTRIES))
    data = await asyncio.to_thread(
        file_ops.list_dir, path, offset=max(0, int(offset)), limit=limit
    )
    return _cap({"kind": "list", **data})


@_translates_service_errors
async def _impl_fs_stat(user: dict, path: str) -> dict:
    data = await asyncio.to_thread(file_ops.stat_entry, path)
    return _cap({"kind": "stat", **data})


@_translates_service_errors
async def _impl_fs_read(
    user: dict,
    path: str,
    max_bytes: int = FS_READ_DEFAULT_BYTES,
    offset: int = 0,
) -> dict:
    """只读文本：二进制/图片一律拒绝（模型拿到 base64 只会胡说八道）。

    ``offset`` 是正文内的字符偏移，配合 ``max_bytes`` 分页读大文件；返回的
    ``next_offset`` 是下一页起点（没有更多内容时为 ``None``）。
    """
    limit = max(1, min(int(max_bytes), FS_READ_MAX_BYTES))
    # 留 JSON 元数据的余量，正文尽量完整地留在结构化字段里。
    budget = max(1, MAX_TOOL_RESULT_CHARS - 400)
    limit = min(limit, budget)
    start = max(0, int(offset))

    preview = await asyncio.to_thread(_preview_text, path)
    content = preview.get("content") or ""
    window = content[start : start + limit]
    has_more = len(content) > start + len(window) or bool(preview.get("truncated"))
    return _cap(
        {
            "kind": "text",
            "path": path,
            "encoding": preview.get("encoding"),
            "size": preview.get("size"),
            "mime": preview.get("mime"),
            "offset": start,
            "content": window,
            "truncated": has_more,
            "next_offset": start + len(window) if has_more else None,
        }
    )


_GREP_SKIP_DIRS = frozenset(
    {".venv", "venv", "node_modules", "__pycache__", ".pytest_cache"}
)


def _iter_search_files(root: str):
    """按稳定顺序产出 ``root`` 内的可搜索文件；跳过重型目录与受保护凭据。"""
    if os.path.isfile(root):
        yield root
        return
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name not in _GREP_SKIP_DIRS
            and not file_ops._is_protected_secret(os.path.join(dirpath, name))
        )
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            yield full


def _search_file(path: str, pattern: re.Pattern[str], include: str | None) -> list[dict]:
    try:
        resolved = file_ops.resolve_path(path)
    except file_ops.FileOpError:
        return []
    if include and not fnmatch.fnmatch(os.path.basename(resolved), include):
        return []
    try:
        info = os.stat(resolved)
    except OSError:
        return []
    if not os.path.isfile(resolved) or info.st_size > FS_GREP_MAX_FILE_BYTES:
        return []
    try:
        with open(resolved, "rb") as handle:
            raw = handle.read()
    except OSError:
        return []
    if b"\x00" in raw[:4096]:
        return []
    text = raw.decode("utf-8", "replace")
    matches: list[dict] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if pattern.search(line):
            matches.append(
                {
                    "path": resolved,
                    "line": lineno,
                    "text": line.strip()[:300],
                }
            )
    return matches


def _grep_sync(
    path: str,
    pattern: str,
    include: str | None,
    case_sensitive: bool,
    max_results: int,
) -> dict:
    resolved = file_ops.resolve_path(path)
    try:
        compiled = re.compile(pattern, 0 if case_sensitive else re.IGNORECASE)
    except re.error as exc:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT", f"invalid regex: {exc}", 400
        ) from None
    matches: list[dict] = []
    truncated = False
    for file_path in _iter_search_files(resolved):
        matches.extend(_search_file(file_path, compiled, include))
        if len(matches) > max_results:
            truncated = True
            break
    if len(matches) > max_results:
        matches = matches[:max_results]
    return {
        "kind": "grep",
        "path": resolved,
        "pattern": pattern,
        "count": len(matches),
        "matches": matches,
        "truncated": truncated,
    }


@_translates_service_errors
async def _impl_fs_grep(
    user: dict,
    pattern: str,
    path: str = file_ops.DEPLOYMENT_ROOT,
    include: str | None = None,
    case_sensitive: bool = False,
    max_results: int = FS_GREP_DEFAULT_RESULTS,
) -> dict:
    limit = max(1, min(int(max_results), FS_GREP_MAX_RESULTS))
    data = await asyncio.to_thread(
        _grep_sync,
        path,
        pattern,
        (include or "").strip() or None,
        _as_bool(case_sensitive),
        limit,
    )
    return _cap(data)


def _glob_sync(path: str, pattern: str, max_results: int) -> dict:
    resolved = file_ops.resolve_path(path)
    if not os.path.isdir(resolved):
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "path must be a directory", 400)
    matches: list[str] = []
    truncated = False
    for file_path in _iter_search_files(resolved):
        try:
            real = file_ops.resolve_path(file_path)
        except file_ops.FileOpError:
            continue
        rel = os.path.relpath(real, resolved).replace(os.sep, "/")
        rel_path = pathlib.PurePosixPath(rel)
        if rel_path.full_match(pattern) or pathlib.PurePosixPath(
            os.path.basename(real)
        ).full_match(pattern):
            matches.append(real)
            if len(matches) >= max_results:
                truncated = True
                break
    return {
        "kind": "glob",
        "path": resolved,
        "pattern": pattern,
        "count": len(matches),
        "paths": matches,
        "truncated": truncated,
    }


@_translates_service_errors
async def _impl_fs_glob(
    user: dict,
    pattern: str,
    path: str = file_ops.DEPLOYMENT_ROOT,
    max_results: int = 200,
) -> dict:
    limit = max(1, min(int(max_results), FS_GLOB_MAX_RESULTS))
    data = await asyncio.to_thread(_glob_sync, path, pattern, limit)
    return _cap(data)


def _edit_text(
    path: str, old_string: str, new_string: str, replace_all: bool
) -> dict:
    if not old_string:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "old_string must not be empty", 400)
    preview = file_ops.preview_file(path)
    if preview.get("kind") != "text":
        raise AgentError(
            "AI_AGENT_UNSUPPORTED_FILE", "仅支持编辑文本文件", 400
        )
    if preview.get("truncated"):
        raise AgentError(
            "AI_AGENT_FILE_TOO_LARGE", "文件过大，无法整体编辑，请用 fs_write", 413
        )
    content = preview.get("content") or ""
    occurrences = content.count(old_string)
    if occurrences == 0:
        raise AgentError("AI_AGENT_EDIT_NOT_FOUND", "old_string 未在文件中找到", 409)
    if occurrences > 1 and not replace_all:
        raise AgentError(
            "AI_AGENT_EDIT_AMBIGUOUS",
            f"old_string 出现 {occurrences} 次；请提供更多上下文或设置 replace_all=true",
            409,
        )
    updated = content.replace(old_string, new_string, -1 if replace_all else 1)
    encoding = preview.get("encoding") or "utf-8"
    result = file_ops.write_text(path, updated, str(encoding), create=False)
    diff, diff_truncated = _unified_diff(path, content, updated)
    return {
        "kind": "edited",
        "path": path,
        "replacements": occurrences if replace_all else 1,
        "diff": diff,
        "diff_truncated": diff_truncated,
        **{k: v for k, v in result.items() if k != "path"},
    }


@_translates_service_errors
async def _impl_fs_edit(
    user: dict,
    path: str,
    old_string: str,
    new_string: str,
    replace_all: bool = False,
) -> dict:
    data = await asyncio.to_thread(
        _edit_text, path, old_string, new_string, _as_bool(replace_all)
    )
    return _cap(data)


def _prepare_fs_edit(
    user: dict,
    path: str,
    old_string: str,
    new_string: str,
    replace_all: bool = False,
) -> Any:
    preview = file_ops.preview_file(path)
    content = preview.get("content") or ""
    flag = _as_bool(replace_all)
    updated = content.replace(old_string, new_string, -1 if flag else 1)
    diff, truncated = _unified_diff(path, content, updated)
    return _draft(
        f"编辑 {path}",
        {
            "kind": "edit",
            "path": path,
            "diff": diff,
            "diff_truncated": truncated,
        },
    )


def _preview_text(path: str) -> dict:
    preview = file_ops.preview_file(path)
    if preview.get("kind") != "text":
        raise AgentError(
            "AI_AGENT_UNSUPPORTED_FILE", "仅支持读取文本文件（二进制/图片不支持）", 400
        )
    return preview


# --------------------------------------------------------------------------- #
# 写工具：文件（prepare 只读、只算预览；impl 只在确认后执行）
# --------------------------------------------------------------------------- #


def _current_text(path: str) -> tuple[str, str]:
    """现有文件正文 + 状态（``text`` / ``new_file``）。"""
    try:
        preview = file_ops.preview_file(path)
    except file_ops.FileOpError as exc:
        if exc.status_code == 404:
            # 父目录不存在也走这里：创建失败留给 apply 阶段报，预览不该卡住提案。
            return "", "new_file"
        raise
    if preview.get("kind") != "text":
        raise AgentError(
            "AI_AGENT_UNSUPPORTED_FILE", "目标不是文本文件，拒绝以文本内容覆盖", 400
        )
    return preview.get("content") or "", "text"


def _unified_diff(path: str, old: str, new: str) -> tuple[str, bool]:
    diff = "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=path,
            tofile=path,
            n=3,
        )
    )
    if len(diff) > DIFF_MAX_CHARS:
        return diff[:DIFF_MAX_CHARS], True
    return diff, False


@_translates_service_errors
async def _prepare_fs_write(
    user: dict, path: str, content: str, encoding: str = "utf-8"
) -> Any:
    old, state = await asyncio.to_thread(_current_text, path)
    if state == "new_file":
        lines = len(content.splitlines())
        return _draft(
            f"新建文件 {path}（{lines} 行）",
            {
                "kind": "new_file",
                "path": path,
                "encoding": encoding,
                "lines": lines,
                "chars": len(content),
                "truncated": len(content) > NEW_FILE_PREVIEW_CHARS,
                "content": content[:NEW_FILE_PREVIEW_CHARS],
            },
        )

    diff, truncated = await asyncio.to_thread(_unified_diff, path, old, content)
    added = sum(1 for line in diff.splitlines() if line.startswith("+"))
    removed = sum(1 for line in diff.splitlines() if line.startswith("-"))
    return _draft(
        f"写入 {path}（+{added}/-{removed} 行，{len(content)} 字符）",
        {"kind": "diff", "path": path, "diff": diff, "truncated": truncated},
    )


@_translates_service_errors
async def _impl_fs_write(
    user: dict, path: str, content: str, encoding: str = "utf-8"
) -> dict:
    data = await asyncio.to_thread(
        file_ops.write_text, path, content, encoding, create=True
    )
    return _cap({"kind": "written", **data})


@_translates_service_errors
async def _prepare_fs_mkdir(user: dict, path: str) -> Any:
    return _draft(f"创建目录 {path}", {"kind": "mkdir", "path": path})


@_translates_service_errors
async def _impl_fs_mkdir(user: dict, path: str) -> dict:
    data = await asyncio.to_thread(file_ops.make_dir, path)
    return _cap({"kind": "mkdir", **data})


@_translates_service_errors
async def _prepare_fs_rename(user: dict, source: str, target: str) -> Any:
    return _draft(
        f"重命名 {source} → {target}",
        {"kind": "rename", "from": source, "to": target},
    )


@_translates_service_errors
async def _impl_fs_rename(user: dict, source: str, target: str) -> dict:
    data = await asyncio.to_thread(file_ops.rename_path, source, target)
    return _cap({"kind": "rename", **data})


def _count_delete_entries(path: str, recursive: bool) -> tuple[int, bool]:
    """预览用条目数；超过 ``MAX_RECURSIVE_ENTRIES`` 只标记，不在这里拒绝。"""
    entry, _ = file_ops.resolve_entry_path(path)
    if not os.path.lexists(entry):
        return 0, False  # 不存在交给 apply 报 404
    if not recursive or os.path.islink(entry) or not os.path.isdir(entry):
        return 1, False
    count = file_ops._check_recursive_delete(entry)
    return count, count > file_ops.MAX_RECURSIVE_ENTRIES


@_translates_service_errors
async def _prepare_fs_delete(user: dict, path: str, recursive: bool = False) -> Any:
    flag = _as_bool(recursive)
    entries, truncated = await asyncio.to_thread(_count_delete_entries, path, flag)
    suffix = "（递归）" if flag else ""
    return _draft(
        f"删除 {path}{suffix}，条目 {entries}",
        {
            "kind": "delete",
            "path": path,
            "entries": entries,
            "entries_truncated": truncated,
        },
    )


@_translates_service_errors
async def _impl_fs_delete(user: dict, path: str, recursive: bool = False) -> dict:
    flag = _as_bool(recursive)
    data = await asyncio.to_thread(
        functools.partial(file_ops.delete_path, path, recursive=flag)
    )
    return _cap({"kind": "delete", **data})


def _octal(mode: Any) -> str:
    try:
        return f"0o{int(mode):03o}"
    except (TypeError, ValueError):
        return str(mode)


@_translates_service_errors
async def _prepare_fs_chmod(user: dict, path: str, mode: int) -> Any:
    info = await asyncio.to_thread(file_ops.stat_entry, path)
    before = _octal(info.get("mode"))
    after = _octal(mode)
    return _draft(
        f"修改 {path} 权限 {before} → {after}",
        {"kind": "chmod", "path": path, "from": before, "to": after},
    )


@_translates_service_errors
async def _impl_fs_chmod(user: dict, path: str, mode: int) -> dict:
    data = await asyncio.to_thread(file_ops.chmod_path, path, int(mode))
    return _cap({"kind": "chmod", **data, "mode": _octal(data.get("mode"))})


# --------------------------------------------------------------------------- #
# 写工具：SSH
# --------------------------------------------------------------------------- #


def _ssh_target() -> str:
    target = ssh_bridge.load_target()
    return f"{target.user}@{target.host}:{target.port}"


@_translates_service_errors
async def _prepare_ssh_exec(user: dict, command: str, timeout: int = 30) -> Any:
    return _draft(
        f"在 {_ssh_target()} 执行命令",
        {"kind": "command", "target": _ssh_target(), "command": command},
    )


async def _audit_ssh(
    user: dict, command: str, result: dict, action: str = "agent_ssh_exec"
) -> None:
    """审计只写「命令 + 退出码」，输出正文一概不进日志（契约 §4.2）。"""
    detail = f"exit={result.get('exit_status')} cmd={redact(command)}"
    try:
        await audit_system_op(
            user.get("id") or "",
            action=action,
            detail=detail[:500],
            log_type="system_ssh_command",
        )
    except Exception:  # noqa: BLE001 - 审计是独立辅助路径，写失败不改变业务结论
        logger.warning("agent %s audit write failed", action, exc_info=True)


def _fit_command(result: dict) -> dict:
    """命令结果超预算时按流截断，保住退出码与 target（这两个才是判断依据）。"""
    payload = {"kind": "command", **result}
    if len(tool_impl.to_json_text(payload)) <= MAX_TOOL_RESULT_CHARS:
        return payload

    frames = dict(payload)
    frames["stdout"], frames["stderr"] = "", ""
    overhead = len(tool_impl.to_json_text(frames))
    share = max(1, (MAX_TOOL_RESULT_CHARS - overhead) // 2)

    truncated = dict(result.get("truncated") or {})
    for stream in ("stdout", "stderr"):
        value = str(payload.get(stream) or "")
        if len(value) > share:
            payload[stream] = value[:share]
            truncated[stream] = True
    payload["truncated"] = truncated
    return payload


AGENT_CREDENTIAL_BLOCKED_CODE = "AI_AGENT_CREDENTIAL_BLOCKED"
AGENT_CREDENTIAL_BLOCKED_MESSAGE = "命令涉及读取受保护资源或凭证，已拒绝执行并记录审计"
AGENT_OUTPUT_BLOCKED_PLACEHOLDER = "[已拦截] 检测到受保护内容，回显已阻止并记录审计"


async def _operator_name(user: dict) -> str:
    name = str(user.get("name") or "")
    if name:
        return name
    oid = str(user.get("id") or user.get("_id") or "")
    if not oid:
        return ""
    try:
        return str((await resolve_names([oid])).get(oid) or "")
    except Exception:  # noqa: BLE001 - 取名失败不改变拦截结论
        return ""


async def _record_agent_credential_refusal(
    user: dict,
    *,
    source: str,
    stage: str,
    pattern: str,
    command: str,
) -> None:
    oid = str(user.get("id") or user.get("_id") or "")
    name = await _operator_name(user)
    await credential_guard.record_credential_refusal(
        oid,
        name,
        source=source,
        stage=stage,
        pattern=pattern,
        command_head=credential_guard.command_head(command),
    )


async def _guard_agent_command(user: dict, command: str, source: str) -> None:
    match = ssh_danger.classify_terminal_command(command)
    if match is None:
        return
    await _record_agent_credential_refusal(
        user,
        source=source,
        stage="input",
        pattern=match.pattern,
        command=command,
    )
    raise AgentError(
        AGENT_CREDENTIAL_BLOCKED_CODE, AGENT_CREDENTIAL_BLOCKED_MESSAGE, 403
    )


async def _guard_agent_output(
    user: dict, command: str, result: dict, source: str
) -> dict:
    stdout = str(result.get("stdout") or "")
    stderr = str(result.get("stderr") or "")
    hit = ssh_danger.scan_credential_output(stdout) or ssh_danger.scan_credential_output(
        stderr
    )
    if hit is None:
        return result
    await _record_agent_credential_refusal(
        user,
        source=source,
        stage="output",
        pattern=hit,
        command=command,
    )
    masked = dict(result)
    masked["stdout"] = AGENT_OUTPUT_BLOCKED_PLACEHOLDER
    masked["stderr"] = AGENT_OUTPUT_BLOCKED_PLACEHOLDER
    return masked


@_translates_service_errors
async def _impl_ssh_exec(user: dict, command: str, timeout: int = 30) -> dict:
    await _guard_agent_command(user, command, "agent_ssh_exec")
    result = await ssh_exec.run_once(command, timeout=float(timeout))
    result = await _guard_agent_output(user, command, result, "agent_ssh_exec")
    await _audit_ssh(user, command, result)
    return _cap(_fit_command(result))


# --------------------------------------------------------------------------- #
# 写工具：本机命令
# --------------------------------------------------------------------------- #


@_translates_service_errors
async def _prepare_host_exec(user: dict, command: str, timeout: int = 60) -> Any:
    return _draft(
        f"在本机执行命令（cwd={host_exec.cwd()}）",
        {
            "kind": "command",
            "target": "local",
            "cwd": host_exec.cwd(),
            "command": command,
        },
    )


@_translates_service_errors
async def _impl_host_exec(user: dict, command: str, timeout: int = 60) -> dict:
    await _guard_agent_command(user, command, "agent_host_exec")
    result = await host_exec.run_once(command, timeout=float(timeout))
    result = await _guard_agent_output(user, command, result, "agent_host_exec")
    await _audit_ssh(user, command, result, action="agent_host_exec")
    return _cap(_fit_command({**result, "target": "local"}))


# --------------------------------------------------------------------------- #
# 注册（13 个：5 读 + 8 写）
# --------------------------------------------------------------------------- #


def _params(properties: dict, required: tuple[str, ...]) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


_STR = {"type": "string"}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}

_PATH = {**_STR, "description": "绝对路径"}

_register(
    ToolDef(
        name="fs_list",
        description="列出目录内容（目录在前、按名排序，含大小/权限/修改时间；可分页）。只读。",
        kind=READ,
        params=_params(
            {
                "path": _PATH,
                "limit": {
                    **_INT,
                    "minimum": 1,
                    "maximum": FS_LIST_MAX_ENTRIES,
                    "description": f"最多返回多少条（1-{FS_LIST_MAX_ENTRIES}，默认 100）",
                },
                "offset": {**_INT, "minimum": 0, "description": "跳过多少条（默认 0）"},
            },
            ("path",),
        ),
        permission=_admin_only,
        impl=_impl_fs_list,
        guard=ops_auth.ensure_system_admin,
    )
)

_register(
    ToolDef(
        name="fs_stat",
        description="读取单个路径的元信息（类型、大小、权限、mtime、符号链接目标）。只读。",
        kind=READ,
        params=_params({"path": _PATH}, ("path",)),
        permission=_admin_only,
        impl=_impl_fs_stat,
        guard=ops_auth.ensure_system_admin,
    )
)

_register(
    ToolDef(
        name="fs_read",
        description=(
            f"读取文本文件正文（默认 {FS_READ_DEFAULT_BYTES} 字节；单次结果受 "
            f"{MAX_TOOL_RESULT_CHARS} 字符上限，超出用 offset/next_offset 分页）。"
            "二进制文件会被拒绝。只读。"
        ),
        kind=READ,
        params=_params(
            {
                "path": _PATH,
                "max_bytes": {
                    **_INT,
                    "minimum": 1,
                    "maximum": FS_READ_MAX_BYTES,
                    "description": f"最多读取多少字节（≤{FS_READ_MAX_BYTES}，默认 {FS_READ_DEFAULT_BYTES}）",
                },
                "offset": {
                    **_INT,
                    "minimum": 0,
                    "description": "正文起始偏移（字符，默认 0；配合 next_offset 翻页）",
                },
            },
            ("path",),
        ),
        permission=_admin_only,
        impl=_impl_fs_read,
        guard=ops_auth.ensure_system_admin,
    )
)

_register(
    ToolDef(
        name="fs_grep",
        description=(
            "在目录或文件中递归正则搜索文本内容，返回匹配的文件、行号与行内容；"
            "默认大小写不敏感，可用 include 过滤文件名（如 *.py），自动跳过二进制、"
            "依赖目录与凭据。只读。"
        ),
        kind=READ,
        params=_params(
            {
                "pattern": {**_STR, "description": "正则表达式"},
                "path": {**_STR, "description": "搜索根目录或文件（绝对路径，默认 /www/zvp5）"},
                "include": {**_STR, "description": "可选：文件名 glob 过滤，如 *.py"},
                "case_sensitive": {**_BOOL, "description": "是否区分大小写（默认 false）"},
                "max_results": {
                    **_INT,
                    "minimum": 1,
                    "maximum": FS_GREP_MAX_RESULTS,
                    "description": f"最多匹配数（1-{FS_GREP_MAX_RESULTS}，默认 {FS_GREP_DEFAULT_RESULTS}）",
                },
            },
            ("pattern",),
        ),
        permission=_admin_only,
        impl=_impl_fs_grep,
        guard=ops_auth.ensure_system_admin,
    )
)

_register(
    ToolDef(
        name="fs_glob",
        description=(
            "按 glob 模式递归查找文件路径（如 *.py、**/*.vue），返回绝对路径；"
            "自动跳过二进制、依赖目录与凭据。只读。"
        ),
        kind=READ,
        params=_params(
            {
                "pattern": {**_STR, "description": "glob 模式（匹配相对路径或文件名）"},
                "path": {**_STR, "description": "根目录（绝对路径，默认 /www/zvp5）"},
                "max_results": {
                    **_INT,
                    "minimum": 1,
                    "maximum": FS_GLOB_MAX_RESULTS,
                    "description": f"最多返回路径数（1-{FS_GLOB_MAX_RESULTS}，默认 200）",
                },
            },
            ("pattern",),
        ),
        permission=_admin_only,
        impl=_impl_fs_glob,
        guard=ops_auth.ensure_system_admin,
    )
)

_register(
    ToolDef(
        name="fs_write",
        description="写入文本文件（整文件原子替换，可新建）。写操作直接执行；局部修改优先用 fs_edit。",
        kind=WRITE,
        params=_params(
            {
                "path": _PATH,
                "content": {**_STR, "description": "完整的新文件内容（不是补丁）"},
                "encoding": {
                    **_STR,
                    "enum": ["utf-8", "gbk"],
                    "description": "编码（默认 utf-8）",
                },
            },
            ("path", "content"),
        ),
        permission=_admin_only,
        impl=_impl_fs_write,
        prepare=_prepare_fs_write,
        guard=ops_auth.ensure_system_admin,
        dual_auth_action=WRITE_AUTH_ACTION,
    )
)

_register(
    ToolDef(
        name="fs_edit",
        description=(
            "局部编辑文本文件：把 old_string 精确替换为 new_string（默认要求唯一匹配，"
            "replace_all=true 替换全部），返回 diff。写操作直接执行。"
        ),
        kind=WRITE,
        params=_params(
            {
                "path": _PATH,
                "old_string": {**_STR, "description": "要替换的原文（需精确匹配）"},
                "new_string": {**_STR, "description": "替换后的新文本"},
                "replace_all": {**_BOOL, "description": "是否替换所有匹配（默认 false）"},
            },
            ("path", "old_string", "new_string"),
        ),
        permission=_admin_only,
        impl=_impl_fs_edit,
        prepare=_prepare_fs_edit,
        guard=ops_auth.ensure_system_admin,
        dual_auth_action=WRITE_AUTH_ACTION,
    )
)

_register(
    ToolDef(
        name="fs_mkdir",
        description="创建目录（父目录必须存在）。写操作直接执行。",
        kind=WRITE,
        params=_params({"path": _PATH}, ("path",)),
        permission=_admin_only,
        impl=_impl_fs_mkdir,
        prepare=_prepare_fs_mkdir,
        guard=ops_auth.ensure_system_admin,
        dual_auth_action=WRITE_AUTH_ACTION,
    )
)

_register(
    ToolDef(
        name="fs_rename",
        description="重命名/移动路径（同文件系统，目标不能已存在）。写操作直接执行。",
        kind=WRITE,
        params=_params(
            {
                "source": {**_STR, "description": "源绝对路径"},
                "target": {**_STR, "description": "目标绝对路径"},
            },
            ("source", "target"),
        ),
        permission=_admin_only,
        impl=_impl_fs_rename,
        prepare=_prepare_fs_rename,
        guard=ops_auth.ensure_system_admin,
        dual_auth_action=WRITE_AUTH_ACTION,
    )
)

_register(
    ToolDef(
        name="fs_delete",
        description="删除文件或目录（目录需 recursive=true，条目上限 10000）。写操作直接执行。",
        kind=WRITE,
        params=_params(
            {
                "path": _PATH,
                "recursive": {**_BOOL, "description": "是否递归删除目录（默认 false）"},
            },
            ("path",),
        ),
        permission=_admin_only,
        impl=_impl_fs_delete,
        prepare=_prepare_fs_delete,
        guard=ops_auth.ensure_system_admin,
        dual_auth_action=WRITE_AUTH_ACTION,
    )
)

_register(
    ToolDef(
        name="fs_chmod",
        description="修改权限位（0o000-0o777，即 0-511）。写操作直接执行。",
        kind=WRITE,
        params=_params(
            {
                "path": _PATH,
                "mode": {
                    **_INT,
                    "minimum": 0,
                    "maximum": 0o777,
                    "description": "十进制权限位（例如 420 即 0o644）",
                },
            },
            ("path", "mode"),
        ),
        permission=_admin_only,
        impl=_impl_fs_chmod,
        prepare=_prepare_fs_chmod,
        guard=ops_auth.ensure_system_admin,
        dual_auth_action=WRITE_AUTH_ACTION,
    )
)

_register(
    ToolDef(
        name="ssh_exec",
        description=f"在本机 SSH 目标上执行一条 shell 命令（≤{ssh_exec.MAX_COMMAND_CHARS} 字符、≤{int(ssh_exec.MAX_TIMEOUT_SECONDS)} 秒、无 PTY）。写操作直接执行。",
        kind=WRITE,
        params=_params(
            {
                "command": {
                    **_STR,
                    "maxLength": ssh_exec.MAX_COMMAND_CHARS,
                    "description": "要执行的命令（单条 shell 命令行）",
                },
                "timeout": {
                    **_INT,
                    "minimum": 1,
                    "maximum": int(ssh_exec.MAX_TIMEOUT_SECONDS),
                    "description": "超时秒数（默认 30，最多 60）",
                },
            },
            ("command",),
        ),
        permission=_admin_only,
        impl=_impl_ssh_exec,
        prepare=_prepare_ssh_exec,
        guard=ops_auth.ensure_system_admin,
        dual_auth_action=WRITE_AUTH_ACTION,
    )
)

_register(
    ToolDef(
        name="host_exec",
        description=(
            "在平台主机上以服务账号执行一条 shell 命令（≤2000 字符、≤120 秒）。"
            "适用于 systemd/journal/磁盘/端口/部署脚本等本机运维；写操作直接执行。"
        ),
        kind=WRITE,
        params=_params(
            {
                "command": {
                    **_STR,
                    "maxLength": host_exec.MAX_COMMAND_CHARS,
                    "description": "要执行的命令（单条 shell 命令行）",
                },
                "timeout": {
                    **_INT,
                    "minimum": 1,
                    "maximum": int(host_exec.MAX_TIMEOUT_SECONDS),
                    "description": "超时秒数（默认 60，最多 120）",
                },
            },
            ("command",),
        ),
        permission=_admin_only,
        impl=_impl_host_exec,
        prepare=_prepare_host_exec,
        guard=ops_auth.ensure_system_admin,
        dual_auth_action=WRITE_AUTH_ACTION,
    )
)


__all__ = [
    "FS_GLOB_MAX_RESULTS",
    "FS_GREP_DEFAULT_RESULTS",
    "FS_GREP_MAX_RESULTS",
    "FS_LIST_MAX_ENTRIES",
    "FS_READ_MAX_BYTES",
    "parse_fields",
    "project_fields",
    "project_items",
    "MAX_TOOL_RESULT_CHARS",
    "REDACT_PLACEHOLDER",
    "WRITE_AUTH_ACTION",
    "redact",
]
