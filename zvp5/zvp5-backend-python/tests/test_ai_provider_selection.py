"""AI 请求提供商显式切换与全链路传播测试。

覆盖：
* ``POST /api/ai/conversations/{oid}/runs`` 的 ``provider`` 权限、校验、入队、缓存、执行与回显；
* 多轮 agent 循环与自动压缩（compact）携带同一 provider 且失败不切候选；
* qualified model（``provider/model``）与显式 ``provider`` 冲突/锁定语义；
* ``/api/ai/v1/chat/completions`` 显式 ``provider`` 统一处理（歧义消除、冲突拒绝、流式禁用跨 provider 回退、非 admin 防越权）；
* 自动模式（缺省/空 ``provider``）与审计流水（实际使用 provider 与拒绝流水）。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

import settings
from db import backends
from db.repos.protocols import ActiveRunConflict
from routers import ai_conversations_router, ai_router
from services.agent import executor, live, run_cache, run_queue
from services.agent.tool_impl import AgentError
from services.ai import credentials, providers, rate_limit, routing, safety_guard
from services.roles import policy
from typings.log import inject_log
from util import agent_unlock
from util.object_id import get_current_user

ADMIN_OID = "000000000000000000000001"
DEPT_OID = "000000000000000000000002"
CONV_OID = "a" * 32
SECRET = "sk-unit-test-0123456789abcdef"


def _now(offset: float = 0.0) -> datetime:
    return datetime(2026, 12, 1, 12, 0, 0) + timedelta(seconds=offset)


def _entry(
    name: str,
    oid: str,
    *,
    scope: str = "shared",
    owner_oid: str | None = None,
    models: tuple[str, ...] = ("gpt-4o-mini",),
) -> dict:
    return {
        "key": f"{scope}:{oid}",
        "scope": scope,
        "owner_oid": owner_oid or (ADMIN_OID if scope == "personal" else credentials.SHARED_OWNER),
        "name": name,
        "kind": "openai_compat",
        "base_url": f"https://{name}.example.com/v1",
        "models": list(models),
        "api_key_cipher": f"cipher-{name}",
        "api_key": None,
        "key_hint": "cdef",
        "enabled": True,
        "oid": oid,
        "created_at": None,
        "updated_at": None,
    }


class StubLog:
    def with_text(self, *args, **kwargs):
        return self

    async def insert_log(self):
        return None


class FakeAuditRepo:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    async def insert(self, **fields) -> str:
        self.rows.append(fields)
        return "a" * 24


class FakeQuotaRepo:
    def __init__(self) -> None:
        self.consumed: list[tuple[str, str, int]] = []

    async def get(self, user_oid: str, period: str, kind: str):
        return None

    async def consume(
        self,
        user_oid: str,
        period: str,
        kind: str,
        amount: int,
        default_limit: int,
        want_state: bool = True,
    ):
        self.consumed.append((user_oid, kind, int(amount)))
        return True, int(amount), default_limit


class FakePromptAuditRepo:
    async def insert(self, **_kwargs) -> str:
        return "p" * 24

    async def update_outcome(self, *_args, **_kwargs) -> None:
        return None


class FakeAgentEventsRepo:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    async def insert(self, **fields) -> str:
        row = dict(fields)
        row["_id"] = row.pop("oid", f"{len(self.rows) + 1:024x}")
        row["created_at"] = _now(len(self.rows))
        self.rows.append(row)
        return row["_id"]

    async def append_batch(self, rows) -> None:
        for item in rows:
            await self.insert(**item)

    async def list_for_request(self, request_id: str, *, after_round: int = 0) -> list[dict]:
        return [
            dict(row)
            for row in self.rows
            if str(row.get("request_id")) == str(request_id)
            and (after_round <= 0 or int(row.get("round_no") or 0) > after_round)
        ]

    async def list_display_for_request(self, request_id: str, *, after_round: int = 0) -> list[dict]:
        return await self.list_for_request(request_id, after_round=after_round)


class FakeUsersRepo:
    def __init__(self, roles_by_oid: dict[str, list[str]]) -> None:
        self.roles_by_oid = roles_by_oid

    async def get_for_auth(self, user_oid: str) -> dict | None:
        roles = self.roles_by_oid.get(str(user_oid))
        if roles is None:
            return None
        return {"_id": user_oid, "roles": list(roles), "banned": False}


class FakeConversationsRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self.summaries: list[tuple[str, str, int]] = []
        self.context_updates: list[tuple[str, int]] = []

    def seed(
        self,
        oid: str = CONV_OID,
        *,
        owner_oid: str = ADMIN_OID,
        model: str | None = "gpt-4o-mini",
        mode: str = "agent",
    ) -> dict:
        row = {
            "_id": oid,
            "owner_oid": owner_oid,
            "mode": mode,
            "title": "测试会话",
            "model": model,
            "thinking": None,
            "scene": None,
            "status": "active",
            "summary": None,
            "summary_upto_seq": 0,
            "tokens_prompt": 0,
            "tokens_completion": 0,
            "tokens_total": 0,
            "context_tokens": 0,
            "message_count": 0,
            "compaction_degraded_at": None,
            "created_at": _now(),
            "updated_at": _now(),
        }
        self.rows[oid] = row
        return row

    async def get(self, oid: str, owner_oid: str) -> dict | None:
        row = self.rows.get(str(oid))
        if row is None or str(row["owner_oid"]) != str(owner_oid):
            return None
        return dict(row)

    async def set_summary(self, oid: str, summary: str, upto_seq: int) -> None:
        self.summaries.append((str(oid), summary, int(upto_seq)))
        if str(oid) in self.rows:
            self.rows[str(oid)]["summary"] = summary
            self.rows[str(oid)]["summary_upto_seq"] = int(upto_seq)

    async def set_context_tokens(self, oid: str, tokens: int) -> None:
        self.context_updates.append((str(oid), int(tokens)))
        if str(oid) in self.rows:
            self.rows[str(oid)]["context_tokens"] = int(tokens)

    async def mark_compaction_degraded(self, oid: str, **_kwargs) -> None:
        return None


class FakeMessagesRepo:
    def __init__(self, conversations_repo: FakeConversationsRepo) -> None:
        self.rows: list[dict] = []
        self.conversations = conversations_repo

    async def append_batch(self, conversation_oid: str, rows, *, usage=None):
        base = max(
            [r["seq"] for r in self.rows if r["conversation_oid"] == conversation_oid],
            default=0,
        )
        for offset, item in enumerate(rows):
            row = dict(item)
            row["_id"] = row.pop("oid")
            row["seq"] = base + offset + 1
            row["conversation_oid"] = conversation_oid
            row["created_at"] = _now(row["seq"])
            self.rows.append(row)
        conv = self.conversations.rows.get(conversation_oid)
        if conv is not None:
            conv["message_count"] = len(
                [r for r in self.rows if r["conversation_oid"] == conversation_oid]
            )
        return []

    async def list_after(self, conversation_oid: str, after_seq: int = 0, *, limit: int = 100):
        items = [
            dict(r)
            for r in self.rows
            if r["conversation_oid"] == conversation_oid and r["seq"] > after_seq
        ]
        items.sort(key=lambda r: r["seq"])
        return items[:limit]


class FakeRunsRepo:
    def __init__(self, messages_repo: FakeMessagesRepo) -> None:
        self.rows: dict[str, dict] = {}
        self.messages = messages_repo

    async def list_active(self, owner_oid: str) -> list[dict]:
        return [
            dict(r)
            for r in self.rows.values()
            if r["owner_oid"] == owner_oid and r["status"] in ("queued", "running")
        ]

    async def list_recent(self, owner_oid: str, limit: int = 5) -> list[dict]:
        items = [dict(r) for r in self.rows.values() if r["owner_oid"] == owner_oid]
        items.sort(key=lambda r: r["created_at"], reverse=True)
        return items[:limit]

    async def insert_queued(
        self,
        *,
        run_id: str,
        conversation_oid: str,
        owner_oid: str,
        message_oid: str,
        content: str,
        client_msg_id=None,
        model=None,
    ):
        if client_msg_id is not None:
            for existing in self.rows.values():
                if (
                    existing["conversation_oid"] == conversation_oid
                    and existing["client_msg_id"] == client_msg_id
                ):
                    return dict(existing), False
        for existing in self.rows.values():
            if existing["owner_oid"] == owner_oid and existing["status"] in ("queued", "running"):
                raise ActiveRunConflict("active run exists")
        await self.messages.append_batch(
            conversation_oid,
            [{"oid": message_oid, "role": "user", "content": content}],
        )
        row = {
            "_id": run_id,
            "conversation_oid": conversation_oid,
            "owner_oid": owner_oid,
            "client_msg_id": client_msg_id,
            "message_oid": message_oid,
            "status": "queued",
            "model": model,
            "stop_reason": None,
            "rounds": 0,
            "error_code": None,
            "error_message": None,
            "result_message_oid": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "total_tokens": None,
            "cancel_requested": False,
            "heartbeat_at": None,
            "created_at": _now(len(self.rows) + 1),
            "started_at": None,
            "finished_at": None,
        }
        self.rows[run_id] = row
        return dict(row), True

    async def claim_next(self):
        queued = [
            r
            for r in self.rows.values()
            if r["status"] == "queued" and not r["cancel_requested"]
        ]
        if not queued:
            return None
        queued.sort(key=lambda r: r["created_at"])
        row = queued[0]
        row["status"] = "running"
        row["started_at"] = _now(10)
        row["heartbeat_at"] = _now(10)
        return dict(row)

    async def get(self, run_id: str, owner_oid: str) -> dict | None:
        row = self.rows.get(str(run_id))
        if row is None or str(row["owner_oid"]) != str(owner_oid):
            return None
        return dict(row)

    async def set_progress(self, run_id, *, rounds=None, prompt_tokens=None,
                           completion_tokens=None, total_tokens=None) -> bool:
        row = self.rows.get(str(run_id))
        if row is None or row["status"] != "running":
            return False
        for key, value in (
            ("rounds", rounds),
            ("prompt_tokens", prompt_tokens),
            ("completion_tokens", completion_tokens),
            ("total_tokens", total_tokens),
        ):
            if value is not None:
                row[key] = value
        return True

    async def finish(
        self,
        run_id: str,
        *,
        status: str,
        stop_reason=None,
        rounds=None,
        error_code=None,
        error_message=None,
        result_message_oid=None,
        prompt_tokens=None,
        completion_tokens=None,
        total_tokens=None,
        model=None,
    ) -> bool:
        row = self.rows.get(str(run_id))
        if row is None or row["status"] not in ("queued", "running"):
            return False
        values = {
            "status": status,
            "stop_reason": stop_reason,
            "rounds": rounds if rounds is not None else row["rounds"],
            "error_code": error_code,
            "error_message": error_message,
            "result_message_oid": result_message_oid,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "finished_at": _now(20),
        }
        if model is not None and row.get("model") is None:
            values["model"] = model
        row.update(values)
        return True

    async def heartbeat(self, run_id: str) -> None:
        return None

    async def fail_running_on_startup(self) -> int:
        return 0

    async def fail_stale_running(self, _cutoff) -> list[str]:
        return []

    async def list_queued_cancelled(self, limit: int = 50) -> list[str]:
        return []

    async def mark_cancelled_if_queued(self, run_id: str) -> bool:
        row = self.rows.get(str(run_id))
        if row and row["status"] == "queued":
            row["status"] = "cancelled"
            return True
        return False

    async def request_cancel(self, run_id: str, owner_oid: str) -> bool:
        row = self.rows.get(str(run_id))
        if row and row["owner_oid"] == owner_oid:
            row["cancel_requested"] = True
            return True
        return False


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, quiet_ai_governance):
    run_queue.reset()
    run_cache.reset()
    live.reset()
    credentials._cache.clear()
    routing.reset_state()
    rate_limit.reset_state()
    ai_router.reset_stream_unsupported_cache()
    policy.reset_cache()
    monkeypatch.setattr(settings, "AI_PROVIDERS", {}, raising=False)
    yield
    run_queue.reset()
    run_cache.reset()
    live.reset()
    credentials._cache.clear()
    routing.reset_state()
    rate_limit.reset_state()
    ai_router.reset_stream_unsupported_cache()
    policy.reset_cache()


@pytest.fixture
def env(monkeypatch):
    conv = FakeConversationsRepo()
    msg = FakeMessagesRepo(conv)
    runs = FakeRunsRepo(msg)
    events = FakeAgentEventsRepo()
    audit_repo = FakeAuditRepo()
    quota_repo = FakeQuotaRepo()
    users = FakeUsersRepo({ADMIN_OID: ["admin"], DEPT_OID: ["department"]})

    monkeypatch.setattr(backends, "get_ai_conversations_repo", lambda session=None: conv)
    monkeypatch.setattr(backends, "get_ai_messages_repo", lambda session=None: msg)
    monkeypatch.setattr(backends, "get_ai_runs_repo", lambda session=None: runs)
    monkeypatch.setattr(backends, "get_ai_agent_events_repo", lambda session=None: events)
    monkeypatch.setattr(backends, "get_ai_call_logs_repo", lambda session=None: audit_repo)
    monkeypatch.setattr(backends, "get_ai_quota_repo", lambda session=None: quota_repo)
    monkeypatch.setattr(backends, "get_ai_prompt_audit_repo", lambda session=None: FakePromptAuditRepo())
    monkeypatch.setattr(backends, "get_users_repo", lambda session=None: users)

    async def _unlocked(_user_oid: str) -> bool:
        return True

    async def _resolve_key(_entry: dict) -> str:
        return SECRET

    monkeypatch.setattr(agent_unlock, "is_unlocked", _unlocked)
    monkeypatch.setattr(credentials, "resolve_api_key", _resolve_key)

    entries_by_user: dict[str, list[dict]] = {
        ADMIN_OID: [
            _entry("siliconflow", "a" * 24, models=("gpt-4o-mini", "glm-4", "Qwen/Qwen2.5-7B-Instruct")),
            _entry("openai", "b" * 24, models=("gpt-4o-mini",)),
            _entry("mine", "c" * 24, scope="personal", owner_oid=ADMIN_OID, models=("gpt-private",)),
        ],
        DEPT_OID: [
            _entry("siliconflow", "a" * 24, models=("gpt-4o-mini", "glm-4")),
            _entry("openai", "b" * 24, models=("gpt-4o-mini",)),
        ],
    }

    async def _catalog(user_oid: str) -> list[dict]:
        return [dict(e) for e in entries_by_user.get(str(user_oid), [])]

    monkeypatch.setattr(credentials, "catalog", _catalog)

    async def _allowed(*_args, **_kwargs):
        return safety_guard.ALLOWED

    monkeypatch.setattr(safety_guard, "screen", _allowed)

    return SimpleNamespace(
        conv=conv,
        msg=msg,
        runs=runs,
        events=events,
        audit=audit_repo,
        quota=quota_repo,
        entries=entries_by_user,
    )


def _conv_client(user: dict) -> TestClient:
    app = FastAPI()
    app.include_router(ai_conversations_router.router, prefix="/api/ai")
    app.dependency_overrides[get_current_user] = lambda: dict(user)
    return TestClient(app)


def _chat_client(user: dict) -> TestClient:
    app = FastAPI()
    app.include_router(ai_router.router, prefix="/api/ai")
    identity = lambda: dict(user)  # noqa: E731
    app.dependency_overrides[get_current_user] = identity
    app.dependency_overrides[ai_router.get_ai_client] = identity
    app.dependency_overrides[inject_log] = lambda: StubLog()
    return TestClient(app)


async def _wait_queue_idle() -> None:
    for _ in range(100):
        if not run_queue._in_flight and (run_queue._pump_task is None or run_queue._pump_task.done()):
            return
        await asyncio.sleep(0.01)


# ---------------------------------------------------------------------------
# 1. 会话 run 全链路传播（HTTP → run_queue → run_cache → executor → detail/events）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_submit_propagates_provider_through_queue_cache_executor_and_detail(
    env, monkeypatch
) -> None:
    """管理员显式指定 provider，全链路（多轮循环 + 压缩）均携带同一 provider，详情可回显。"""
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="gpt-4o-mini")
    # 预先放入 4 条历史消息，触发一次自动压缩（确保 compact 调用也走同一个 provider）。
    await env.msg.append_batch(
        CONV_OID,
        [
            {"oid": "1" * 32, "role": "user", "content": "问题1"},
            {"oid": "2" * 32, "role": "assistant", "content": "回答1"},
            {"oid": "3" * 32, "role": "user", "content": "问题2"},
            {"oid": "4" * 32, "role": "assistant", "content": "回答2"},
        ],
    )

    upstream_calls: list[dict] = []

    async def _fake_chat_completion(payload: dict, entry: dict, api_key: str) -> dict:
        upstream_calls.append({"provider": entry["name"], "model": payload["model"]})
        # compact 调用（无 tools）
        if "tools" not in payload:
            return {
                "choices": [{"message": {"content": "历史摘要"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }
        # 第 1 轮先返回一次工具调用（list_groups 为只读且无 DB 依赖的简单工具），第 2 轮返回文本。
        if sum(1 for c in upstream_calls if True) == 1:
            return {
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "list_groups", "arguments": "{}"},
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
            }
        return {
            "choices": [{"message": {"content": "全部完成"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 25, "completion_tokens": 8, "total_tokens": 33},
        }

    # 强制在第一轮结束后触发一次自动压缩：覆盖 context_limit 使阈值很小。
    monkeypatch.setattr(executor.agent_context, "context_limit", lambda _m: 20)
    monkeypatch.setattr(executor.agent_context, "configured_keep_turns", lambda: 1)
    monkeypatch.setattr(providers, "chat_completion", _fake_chat_completion)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})
    response = client.post(
        f"/api/ai/conversations/{CONV_OID}/runs",
        json={"content": "请检查", "provider": "OpenAI"},
    )
    assert response.status_code == 202, response.text
    body = response.json()["data"]
    run_id = body["run_id"]
    assert body["provider"] == "openai"

    # 入队后（执行前），run_detail 已能回显 requested_provider。
    pre_detail = await run_queue.run_detail(
        user={"id": ADMIN_OID, "per": ["admin"]}, run_id=run_id
    )
    assert pre_detail["run"]["requested_provider"] == "openai"
    assert pre_detail["run"]["provider"] is None

    # 执行 queued run
    claimed = await env.runs.claim_next()
    assert claimed is not None
    await run_queue._execute(claimed, asyncio.Semaphore(1))

    # 多轮 + compact 全部只命中 openai，且发给上游的模型是无前缀模型名 gpt-4o-mini。
    assert len(upstream_calls) >= 3
    assert all(call["provider"] == "openai" for call in upstream_calls)
    assert all(call["model"] == "gpt-4o-mini" for call in upstream_calls)

    # 执行后 run_cache 失效重读，详情与列表都回显 requested_provider 和实际 provider。
    post_detail = await run_queue.run_detail(
        user={"id": ADMIN_OID, "per": ["admin"]}, run_id=run_id
    )
    assert post_detail["run"]["requested_provider"] == "openai"
    assert post_detail["run"]["provider"] == "openai"
    assert post_detail["run"]["status"] == "succeeded"

    # terminal_frame 也带回 provider 信息
    term = live.terminal_frame(run_id, post_detail)
    assert term["provider"] == "openai"
    assert term["requested_provider"] == "openai"

    # 审计日志每一条都记录真实 provider 和 qualified model。
    assert env.audit.rows
    assert all(row["provider"] == "openai" for row in env.audit.rows)
    assert all(row["model"] == "openai/gpt-4o-mini" for row in env.audit.rows)
    assert any(row["purpose"] == executor.PURPOSE_COMPACT for row in env.audit.rows)


# ---------------------------------------------------------------------------
# 2. 显式 provider 失败不得切到其他候选
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_explicit_provider_failure_does_not_failover_to_other_provider(
    env, monkeypatch
) -> None:
    """显式指定 siliconflow 且它返回可重试 502/429 时，不得静默切换到 openai。"""
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="gpt-4o-mini")
    called_providers: list[str] = []

    async def _fail_upstream(payload: dict, entry: dict, api_key: str) -> dict:
        called_providers.append(entry["name"])
        raise routing.RouteError("AI_UPSTREAM_RATE_LIMIT", "rate limited", 502)

    monkeypatch.setattr(providers, "chat_completion", _fail_upstream)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})
    res = client.post(
        f"/api/ai/conversations/{CONV_OID}/runs",
        json={"content": "测试限流", "provider": "siliconflow"},
    )
    assert res.status_code == 202
    run_id = res.json()["data"]["run_id"]

    claimed = await env.runs.claim_next()
    assert claimed is not None
    await run_queue._execute(claimed, asyncio.Semaphore(1))

    assert called_providers == ["siliconflow"]
    assert env.runs.rows[run_id]["status"] == "failed"
    assert env.runs.rows[run_id]["error_code"] == "AI_UPSTREAM_RATE_LIMIT"
    assert [(r["provider"], r["model"], r["error_code"]) for r in env.audit.rows] == [
        ("siliconflow", "siliconflow/gpt-4o-mini", "AI_UPSTREAM_RATE_LIMIT")
    ]


@pytest.mark.asyncio
async def test_explicit_provider_in_cooldown_returns_provider_unavailable_without_switching(
    env,
) -> None:
    """显式 provider 在冷却期时直接报 503 provider_unavailable，不切别家并记录拒绝。"""
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="gpt-4o-mini")
    for _ in range(routing.FAILURE_THRESHOLD):
        await routing.mark_failure(f"shared:{'a' * 24}")

    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})
    res = client.post(
        f"/api/ai/conversations/{CONV_OID}/runs",
        json={"content": "测试冷却", "provider": "siliconflow"},
    )

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "provider_unavailable"
    assert env.runs.rows == {}
    assert [(r["status"], r["error_code"], r["provider"]) for r in env.audit.rows] == [
        ("rejected", "provider_unavailable", "siliconflow")
    ]


# ---------------------------------------------------------------------------
# 3. 权限 / 不存在 / 模型不匹配 / 冲突校验
# ---------------------------------------------------------------------------


def test_non_admin_passing_provider_on_run_submit_is_rejected_with_403(env) -> None:
    """普通用户（department）传显式 provider 返回 403 provider_forbidden，不入队并记审计。"""
    env.conv.seed(CONV_OID, owner_oid=DEPT_OID, model="siliconflow/glm-4")
    client = _conv_client({"id": DEPT_OID, "per": ["department"]})

    res = client.post(
        f"/api/ai/conversations/{CONV_OID}/runs",
        json={"content": "帮忙查一下", "provider": "siliconflow"},
    )

    assert res.status_code == 403
    assert res.json()["error"]["code"] == "provider_forbidden"
    assert env.runs.rows == {}
    assert env.msg.rows == []
    assert [(r["status"], r["error_code"], r["provider"]) for r in env.audit.rows] == [
        ("rejected", "provider_forbidden", "siliconflow")
    ]


def test_non_admin_passing_blank_provider_is_treated_as_auto(env, monkeypatch) -> None:
    """缺省或空白字符串等价于自动模式，普通用户可正常提交。"""
    env.conv.seed(CONV_OID, owner_oid=DEPT_OID, model="siliconflow/glm-4")
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))
    client = _conv_client({"id": DEPT_OID, "per": ["department"]})

    res = client.post(
        f"/api/ai/conversations/{CONV_OID}/runs",
        json={"content": "帮忙查一下", "provider": "   "},
    )

    assert res.status_code == 202
    assert res.json()["data"]["provider"] is None


@pytest.mark.parametrize(
    ("conv_model", "provider", "expected_status", "expected_code"),
    [
        ("gpt-4o-mini", "unknown-provider", 404, "provider_not_found"),
        ("glm-4", "openai", 404, "model_not_found"),
        ("siliconflow/glm-4", "openai", 404, "model_not_found"),
        ("siliconflow/", "openai", 404, "model_not_found"),
    ],
)
def test_run_submit_rejects_invalid_provider_or_missing_model_on_target(
    env, conv_model: str, provider: str, expected_status: int, expected_code: str
) -> None:
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model=conv_model)
    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})

    res = client.post(
        f"/api/ai/conversations/{CONV_OID}/runs",
        json={"content": "测试", "provider": provider},
    )

    assert res.status_code == expected_status
    assert res.json()["error"]["code"] == expected_code
    assert env.runs.rows == {}
    assert [(r["status"], r["error_code"], r["provider"]) for r in env.audit.rows] == [
        ("rejected", expected_code, provider)
    ]


@pytest.mark.asyncio
async def test_run_submit_on_qualified_conversation_model_allows_explicit_provider_switch(
    env, monkeypatch
) -> None:
    """存量会话 model=siliconflow/gpt-4o-mini 时显式切 provider=openai 必须成功并锁定 openai。"""
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="siliconflow/gpt-4o-mini")
    called: list[tuple[str, str]] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        called.append((entry["name"], payload["model"]))
        return {"choices": [{"message": {"content": "已切换"}}], "usage": {"total_tokens": 9}}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})
    res = client.post(
        f"/api/ai/conversations/{CONV_OID}/runs",
        json={"content": "切到 openai", "provider": "openai"},
    )
    assert res.status_code == 202, res.text
    body = res.json()["data"]
    run_id = body["run_id"]
    assert body["provider"] == "openai"

    claimed = await env.runs.claim_next()
    assert claimed is not None
    await run_queue._execute(claimed, asyncio.Semaphore(1))

    assert called == [("openai", "gpt-4o-mini")]
    assert env.runs.rows[run_id]["status"] == "succeeded"
    assert [(r["provider"], r["model"], r["status"]) for r in env.audit.rows] == [
        ("openai", "openai/gpt-4o-mini", "success")
    ]
    detail = await run_queue.run_detail(
        user={"id": ADMIN_OID, "per": ["admin"]}, run_id=run_id
    )
    assert detail["run"]["requested_provider"] == "openai"
    assert detail["run"]["provider"] == "openai"


def test_admin_cannot_use_another_admins_personal_provider(env) -> None:
    """不在本人目录里的个人 key 一律报 provider_not_found，不泄露他人凭据存在性。"""
    env.entries[ADMIN_OID].append(
        _entry("other-personal", "d" * 24, scope="personal", owner_oid="9" * 24)
    )
    # 模拟 catalog 只返回本人的可见条目（真实 credentials.catalog 也是如此）
    env.entries[ADMIN_OID] = [
        e for e in env.entries[ADMIN_OID] if e["name"] != "other-personal"
    ]
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="gpt-4o-mini")
    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})

    res = client.post(
        f"/api/ai/conversations/{CONV_OID}/runs",
        json={"content": "测试", "provider": "other-personal"},
    )

    assert res.status_code == 404
    assert res.json()["error"]["code"] == "provider_not_found"


@pytest.mark.asyncio
async def test_executor_slash_model_with_explicit_provider_works(env, monkeypatch) -> None:
    """模型 ID 自身含斜杠（如 Qwen/Qwen2.5-7B-Instruct）配合显式 provider 正常解析。"""
    seen: list[tuple[str, str]] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        seen.append((entry["name"], payload["model"]))
        return {"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 5}}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)

    result = await executor.run(
        user={"id": ADMIN_OID, "per": ["admin"]},
        messages=[{"role": "user", "content": "hi"}],
        model="Qwen/Qwen2.5-7B-Instruct",
        provider="siliconflow",
    )

    assert result["content"] == "ok"
    assert result["provider"] == "siliconflow"
    assert seen == [("siliconflow", "Qwen/Qwen2.5-7B-Instruct")]


@pytest.mark.asyncio
async def test_executor_non_admin_provider_is_rejected_and_audited(env) -> None:
    with pytest.raises(AgentError) as excinfo:
        await executor.run(
            user={"id": DEPT_OID, "per": ["department"]},
            messages=[{"role": "user", "content": "hi"}],
            model="siliconflow/glm-4",
            provider="siliconflow",
        )

    assert excinfo.value.code == "provider_forbidden"
    assert excinfo.value.status_code == 403
    assert [(r["status"], r["error_code"], r["provider"]) for r in env.audit.rows] == [
        ("rejected", "provider_forbidden", "siliconflow")
    ]


# ---------------------------------------------------------------------------
# 4. 自动模式回归（缺省 provider 保持原有排序与回退）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_auto_mode_still_fails_over_when_not_locked(env, monkeypatch) -> None:
    """自动模式（存量 qualified model，未指定 provider）在首选 502 时自动回退到同一无前缀模型名的另一渠道。"""
    called: list[str] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        called.append(entry["name"])
        if entry["name"] == "siliconflow":
            raise routing.RouteError("AI_UPSTREAM_ERROR", "boom", 502)
        return {"choices": [{"message": {"content": "来自备选"}}], "usage": {"total_tokens": 6}}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)

    result = await executor.run(
        user={"id": ADMIN_OID, "per": ["admin"]},
        messages=[{"role": "user", "content": "hi"}],
        model="siliconflow/gpt-4o-mini",
    )

    assert called == ["siliconflow", "openai"]
    assert result["provider"] == "openai"
    assert result["requested_provider"] is None
    assert env.audit.rows[-1]["provider"] == "openai"
    assert env.audit.rows[-1]["model"] == "openai/gpt-4o-mini"


# ---------------------------------------------------------------------------
# 5. /v1/chat/completions OpenAI 兼容面统一处理
# ---------------------------------------------------------------------------


def test_v1_chat_admin_bare_ambiguous_model_with_explicit_provider_succeeds(
    env, monkeypatch
) -> None:
    """两家都有 gpt-4o-mini 时，admin 传无前缀模型名 + provider=openai 应直接在该 provider 内解析。"""
    called: list[tuple[str, str]] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        called.append((entry["name"], payload["model"]))
        return {"id": "ok", "choices": [{"message": {"content": "hi"}}], "usage": {"total_tokens": 2}}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)

    res = _chat_client({"id": ADMIN_OID, "per": ["admin"]}).post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "provider": "openai",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )

    assert res.status_code == 200, res.text
    assert called == [("openai", "gpt-4o-mini")]
    assert [(r["provider"], r["model"]) for r in env.audit.rows] == [
        ("openai", "openai/gpt-4o-mini")
    ]


def test_v1_chat_explicit_provider_conflict_with_qualified_model_is_400(env) -> None:
    res = _chat_client({"id": ADMIN_OID, "per": ["admin"]}).post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "siliconflow/gpt-4o-mini",
            "provider": "openai",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )

    assert res.status_code == 400
    assert res.json()["error"]["code"] == "model_provider_mismatch"
    assert [(r["status"], r["error_code"], r["provider"]) for r in env.audit.rows] == [
        ("rejected", "model_provider_mismatch", "openai")
    ]


def test_v1_chat_explicit_provider_disables_cross_provider_stream_fallback(
    env, monkeypatch
) -> None:
    """显式 provider 走流式失败后只可同 provider 退回非流式，绝不切到别家。"""
    stream_calls: list[str] = []
    blocking_calls: list[str] = []

    async def _stream(payload: dict, entry: dict, api_key: str, *, meta=None):
        stream_calls.append(entry["name"])
        if meta is not None:
            meta["status_code"] = 405
            meta["error_body"] = "stream not supported"
        raise routing.RouteError("AI_UPSTREAM_REJECTED", "no stream", 502)
        yield b""  # pragma: no cover

    async def _blocking(payload: dict, entry: dict, api_key: str) -> dict:
        blocking_calls.append(entry["name"])
        raise routing.RouteError("AI_UPSTREAM_ERROR", "upstream down", 502)

    monkeypatch.setattr(providers, "chat_completion_stream", _stream)
    monkeypatch.setattr(providers, "chat_completion", _blocking)

    res = _chat_client({"id": ADMIN_OID, "per": ["admin"]}).post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "provider": "siliconflow",
            "stream": True,
            "messages": [{"role": "user", "content": "hi"}],
        },
    )

    assert res.status_code == 502
    assert res.json()["error"]["code"] == "AI_UPSTREAM_ERROR"
    assert stream_calls == ["siliconflow"]
    assert blocking_calls == ["siliconflow"]
    assert [(r["provider"], r["status"]) for r in env.audit.rows] == [
        ("siliconflow", "rejected"),
        ("siliconflow", "error"),
    ]


def test_v1_chat_non_admin_cannot_override_provider_or_access_personal_key(
    env, monkeypatch
) -> None:
    """/v1/chat/completions 对非管理员维持既有忽略策略，无法借 provider 强制选路或越权。"""
    called: list[str] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        called.append(entry["name"])
        return {"id": "ok", "choices": [{"message": {"content": "hi"}}], "usage": {"total_tokens": 2}}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)
    client = _chat_client({"id": DEPT_OID, "per": ["department"]})

    # 1) 传 admin 的 personal provider + 私人模型 → 既不放行也不能越权，报 404 model_not_found
    res_personal = client.post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "gpt-private",
            "provider": "mine",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res_personal.status_code == 404
    assert res_personal.json()["error"]["code"] == "model_not_found"

    # 2) 传多渠道同名的无前缀模型名 + provider=openai → provider 被忽略，仍按正常歧义规则报 400
    res_ambiguous = client.post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "provider": "openai",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res_ambiguous.status_code == 400
    assert res_ambiguous.json()["error"]["code"] == "model_ambiguous"

    # 3) 传 siliconflow/gpt-4o-mini + provider=openai → provider 被忽略，实际仍路由 siliconflow
    res_qualified = client.post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "siliconflow/gpt-4o-mini",
            "provider": "openai",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res_qualified.status_code == 200
    assert called == ["siliconflow"]


def test_v1_chat_admin_unknown_provider_and_non_string_provider(env) -> None:
    client = _chat_client({"id": ADMIN_OID, "per": ["admin"]})

    res_missing = client.post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "provider": "nope",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res_missing.status_code == 404
    assert res_missing.json()["error"]["code"] == "provider_not_found"

    res_bad_type = client.post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "provider": 123,
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res_bad_type.status_code == 400
    assert res_bad_type.json()["error"]["code"] == "invalid_request_body"


@pytest.mark.asyncio
async def test_v1_chat_explicit_provider_blocking_and_cooldown_and_missing_model(
    env, monkeypatch
) -> None:
    called: list[str] = []

    async def _fail(payload: dict, entry: dict, api_key: str) -> dict:
        called.append(entry["name"])
        raise routing.RouteError("AI_UPSTREAM_ERROR", "boom", 502)

    monkeypatch.setattr(providers, "chat_completion", _fail)
    client = _chat_client({"id": ADMIN_OID, "per": ["admin"]})

    # 显式 provider 在非流式失败时也不得切换到别家
    res_fail = client.post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "provider": "siliconflow",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res_fail.status_code == 502
    assert called == ["siliconflow"]

    # 该 provider 不包含请求的模型 → 404 model_not_found
    res_missing_model = client.post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "glm-4",
            "provider": "openai",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res_missing_model.status_code == 404
    assert res_missing_model.json()["error"]["code"] == "model_not_found"

    # 显式 provider 进入冷却 → 503 provider_unavailable
    for _ in range(routing.FAILURE_THRESHOLD):
        await routing.mark_failure(f"shared:{'b' * 24}")
    res_cooldown = client.post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "provider": "openai",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res_cooldown.status_code == 503
    assert res_cooldown.json()["error"]["code"] == "provider_unavailable"


@pytest.mark.asyncio
async def test_run_http_detail_list_and_sse_echo_provider_fields(
    env, monkeypatch
) -> None:
    """GET /runs、GET /runs/{id}、GET /runs/{id}/events 均透出 requested_provider 与 provider。"""
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="gpt-4o-mini")

    async def _ok(payload: dict, entry: dict, api_key: str) -> dict:
        return {
            "choices": [{"message": {"content": "完成"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        }

    monkeypatch.setattr(providers, "chat_completion", _ok)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})
    submit_res = client.post(
        f"/api/ai/conversations/{CONV_OID}/runs",
        json={"content": "检查状态", "provider": "openai"},
    )
    assert submit_res.status_code == 202
    run_id = submit_res.json()["data"]["run_id"]

    claimed = await env.runs.claim_next()
    assert claimed is not None
    await run_queue._execute(claimed, asyncio.Semaphore(1))

    detail_res = client.get(f"/api/ai/runs/{run_id}")
    assert detail_res.status_code == 200
    detail_run = detail_res.json()["data"]["run"]
    assert detail_run["requested_provider"] == "openai"
    assert detail_run["provider"] == "openai"

    list_res = client.get("/api/ai/runs", params={"active": 0, "limit": 5})
    assert list_res.status_code == 200
    listed_run = list_res.json()["data"]["runs"][0]
    assert listed_run["requested_provider"] == "openai"
    assert listed_run["provider"] == "openai"

    events_res = client.get(f"/api/ai/runs/{run_id}/events")
    assert events_res.status_code == 200
    frames = [
        json.loads(line[len("data: ") :])
        for line in events_res.text.splitlines()
        if line.startswith("data: ") and line != "data: [DONE]"
    ]
    assert frames[0]["type"] == "snapshot"
    assert frames[0]["data"]["run"]["requested_provider"] == "openai"
    assert frames[0]["data"]["run"]["provider"] == "openai"
    assert frames[-1]["type"] == "terminal"
    assert frames[-1]["requested_provider"] == "openai"
    assert frames[-1]["provider"] == "openai"


@pytest.mark.asyncio
async def test_qualified_model_on_auto_run_fails_over_on_failure_and_cooldown_while_explicit_provider_locks(
    env, monkeypatch
) -> None:
    """agent 自动模式下 qualified 仅是首选（失败或冷却时可跨 provider 回退）；显式 provider 才严格锁定。"""
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="siliconflow/gpt-4o-mini")
    called: list[tuple[str, str]] = []

    async def _fail_first(payload: dict, entry: dict, api_key: str) -> dict:
        called.append((entry["name"], payload["model"]))
        if entry["name"] == "siliconflow":
            raise routing.RouteError("AI_UPSTREAM_ERROR", "down", 502)
        return {"choices": [{"message": {"content": "备选回答"}}], "usage": {"total_tokens": 4}}

    monkeypatch.setattr(providers, "chat_completion", _fail_first)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})
    res = client.post(
        f"/api/ai/conversations/{CONV_OID}/runs",
        json={"content": "试一下"},
    )
    assert res.status_code == 202
    run_id = res.json()["data"]["run_id"]
    claimed = await env.runs.claim_next()
    assert claimed is not None
    await run_queue._execute(claimed, asyncio.Semaphore(1))

    assert called == [("siliconflow", "gpt-4o-mini"), ("openai", "gpt-4o-mini")]
    assert env.runs.rows[run_id]["status"] == "succeeded"

    # 连续失败达到阈值进入冷却后，自动模式仍应回退到同一无前缀模型名的 openai；只有显式 provider 才报 503。
    for _ in range(routing.FAILURE_THRESHOLD):
        await routing.mark_failure(f"shared:{'a' * 24}")
    called.clear()
    auto_result = await executor.run(
        user={"id": ADMIN_OID, "per": ["admin"]},
        messages=[{"role": "user", "content": "再来"}],
        model="siliconflow/gpt-4o-mini",
    )
    assert called == [("openai", "gpt-4o-mini")]
    assert auto_result["provider"] == "openai"

    with pytest.raises(AgentError) as excinfo:
        await executor.run(
            user={"id": ADMIN_OID, "per": ["admin"]},
            messages=[{"role": "user", "content": "再来"}],
            model="siliconflow/gpt-4o-mini",
            provider="siliconflow",
        )
    assert excinfo.value.code == "provider_unavailable"
    assert excinfo.value.status_code == 503


def test_v1_chat_strips_non_standard_provider_field_from_upstream_body(
    env, monkeypatch
) -> None:
    """/v1/chat/completions 发往上游的请求体不得包含非标准字段 provider（blocking 与 stream）。"""
    seen_blocking: list[dict] = []
    seen_stream: list[dict] = []

    async def _blocking(payload: dict, entry: dict, api_key: str) -> dict:
        seen_blocking.append(dict(payload))
        return {"id": "ok", "choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 2}}

    async def _stream(payload: dict, entry: dict, api_key: str, *, meta=None):
        seen_stream.append(dict(payload))
        if meta is not None:
            meta["status_code"] = 200
            meta["content_type"] = "text/event-stream"
        yield b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
        yield b"data: [DONE]\n\n"

    monkeypatch.setattr(providers, "chat_completion", _blocking)
    monkeypatch.setattr(providers, "chat_completion_stream", _stream)

    admin_client = _chat_client({"id": ADMIN_OID, "per": ["admin"]})
    res_block = admin_client.post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "provider": "openai",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res_block.status_code == 200
    assert seen_blocking and "provider" not in seen_blocking[0]
    assert seen_blocking[0]["model"] == "gpt-4o-mini"

    res_stream = admin_client.post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "provider": "openai",
            "stream": True,
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res_stream.status_code == 200
    assert seen_stream and "provider" not in seen_stream[0]
    assert seen_stream[0]["model"] == "gpt-4o-mini"

    dept_client = _chat_client({"id": DEPT_OID, "per": ["department"]})
    res_dept = dept_client.post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "siliconflow/gpt-4o-mini",
            "provider": "openai",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res_dept.status_code == 200
    assert len(seen_blocking) == 2 and "provider" not in seen_blocking[1]


@pytest.mark.asyncio
async def test_manual_compact_conversation_forwards_explicit_provider(
    env, monkeypatch
) -> None:
    """手动压缩 run_queue.compact_conversation 与 POST /compact 透传显式 provider。"""
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="siliconflow/gpt-4o-mini")
    await env.msg.append_batch(
        CONV_OID,
        [
            {"oid": "1" * 32, "role": "user", "content": "问题1"},
            {"oid": "2" * 32, "role": "assistant", "content": "回答1"},
            {"oid": "3" * 32, "role": "user", "content": "问题2"},
            {"oid": "4" * 32, "role": "assistant", "content": "回答2"},
        ],
    )
    called: list[tuple[str, str]] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        called.append((entry["name"], payload["model"]))
        return {"choices": [{"message": {"content": "手动摘要"}}], "usage": {"total_tokens": 5}}

    monkeypatch.setattr(executor.agent_context, "configured_keep_turns", lambda: 1)
    monkeypatch.setattr(providers, "chat_completion", _fake_chat)

    res = await run_queue.compact_conversation(
        user={"id": ADMIN_OID, "per": ["admin"]},
        conversation_oid=CONV_OID,
        provider="openai",
    )
    assert res["compacted"] is True
    assert called == [("openai", "gpt-4o-mini")]
    assert env.audit.rows[-1]["provider"] == "openai"
    assert env.audit.rows[-1]["model"] == "openai/gpt-4o-mini"
    assert env.audit.rows[-1]["purpose"] == executor.PURPOSE_COMPACT

    called.clear()
    await env.msg.append_batch(
        CONV_OID,
        [
            {"oid": "5" * 32, "role": "user", "content": "问题3"},
            {"oid": "6" * 32, "role": "assistant", "content": "回答3"},
        ],
    )
    http_res = _conv_client({"id": ADMIN_OID, "per": ["admin"]}).post(
        f"/api/ai/conversations/{CONV_OID}/compact",
        json={"provider": "openai"},
    )
    assert http_res.status_code == 200, http_res.text
    assert http_res.json()["data"]["compacted"] is True
    assert called == [("openai", "gpt-4o-mini")]


@pytest.mark.asyncio
async def test_compact_messages_propagates_and_restricts_provider(env, monkeypatch) -> None:
    called: list[str] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        called.append(entry["name"])
        return {"choices": [{"message": {"content": "摘要"}}], "usage": {"total_tokens": 5}}

    monkeypatch.setattr(executor.agent_context, "configured_keep_turns", lambda: 1)
    monkeypatch.setattr(providers, "chat_completion", _fake_chat)
    _rebuilt, result = await executor.compact_messages(
        user={"id": ADMIN_OID, "per": ["admin"]},
        messages=[
            {"seq": 1, "role": "user", "content": "问题1"},
            {"seq": 2, "role": "assistant", "content": "回答1"},
            {"seq": 3, "role": "user", "content": "问题2"},
            {"seq": 4, "role": "assistant", "content": "回答2"},
            {"seq": 5, "role": "user", "content": "问题3"},
            {"seq": 6, "role": "assistant", "content": "回答3"},
        ],
        model="gpt-4o-mini",
        provider="openai",
        force=True,
    )
    assert result["compacted"] is True
    assert called == ["openai"]

    with pytest.raises(AgentError) as excinfo:
        await executor.compact_messages(
            user={"id": DEPT_OID, "per": ["department"]},
            messages=[{"seq": 1, "role": "user", "content": "问题1"}],
            model="siliconflow/glm-4",
            provider="siliconflow",
            force=True,
        )
    assert excinfo.value.code == "provider_forbidden"
    assert excinfo.value.status_code == 403


# ---------------------------------------------------------------------------
# 6. 显式 provider 的持久化（``AI_RUNS.MODEL`` 里的 ``lock:<provider>``）
#
# 这些用例只 mock 上游（``providers.chat_completion``）与仓储，选路走**真实**
# ``routing.select_route_from_entries``——failover/锁定的语义由真实路由决定，
# 不依赖替身固定结论。
# ---------------------------------------------------------------------------


async def _claim_and_execute(env) -> dict:
    claimed = await env.runs.claim_next()
    assert claimed is not None
    await run_queue._execute(claimed, asyncio.Semaphore(1))
    return claimed


def _submit_run(client: TestClient, *, content: str, provider: str | None = None,
                client_msg_id: str | None = None):
    body: dict = {"content": content}
    if provider is not None:
        body["provider"] = provider
    if client_msg_id is not None:
        body["client_msg_id"] = client_msg_id
    return client.post(f"/api/ai/conversations/{CONV_OID}/runs", json=body)


def _retire(env, run_id: str) -> None:
    """把在飞 run 收成终态：下一个新 ``client_msg_id`` 才有资格入队。"""
    env.runs.rows[run_id]["status"] = "succeeded"


@pytest.mark.asyncio
async def test_explicit_provider_survives_restart_and_runs_only_that_provider(
    env, monkeypatch
) -> None:
    """queued → 进程重启（内存全清）→ 恢复执行后仍只调用锁定 provider。

    这是持久化真正要修的场景：``_OVERRIDES`` / ``run_cache`` 都是进程内的，重启
    后唯一还在的就是 ``AI_RUNS.MODEL``。断言「只调用 openai」，而不是「调用列表
    里有 openai」——允许回退就等于没有锁定。
    """
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="gpt-4o-mini")
    calls: list[tuple[str, str]] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        calls.append((entry["name"], payload["model"]))
        return {"choices": [{"message": {"content": "完成"}}], "usage": {"total_tokens": 5}}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})
    res = _submit_run(client, content="重启后继续", provider="OpenAI")
    assert res.status_code == 202, res.text
    body = res.json()["data"]
    run_id = body["run_id"]
    assert body["provider"] == "openai"
    assert body["provider_locked"] is True
    # 约束在入库那一刻就落到了既有列里（零 DDL），不是只活在内存。
    assert env.runs.rows[run_id]["model"] == "lock:openai"

    # 模拟重启：queued 行还在库里，进程内的一切（覆盖、元信息、泵）都没了。
    run_queue.reset()

    await _claim_and_execute(env)

    assert calls == [("openai", "gpt-4o-mini")]
    row = env.runs.rows[run_id]
    assert row["status"] == "succeeded"
    assert row["model"] == "lock:openai"
    assert [(r["provider"], r["model"]) for r in env.audit.rows] == [
        ("openai", "openai/gpt-4o-mini")
    ]

    # 再重启一次（终态回看）：详情里的 requested_provider 只能来自持久化锁，
    # 且锁标记不会被当成模型名外泄。
    run_queue.reset()
    detail = await run_queue.run_detail(
        user={"id": ADMIN_OID, "per": ["admin"]}, run_id=run_id
    )
    view = detail["run"]
    assert view["requested_provider"] == "openai"
    assert view["provider_locked"] is True
    assert view["model"] is None
    assert "lock:" not in json.dumps(view, ensure_ascii=False)


@pytest.mark.asyncio
async def test_explicit_provider_survives_run_cache_eviction(env, monkeypatch) -> None:
    """``run_cache`` 被 LRU 淘汰 + 覆盖表清空后，仍按落库的锁执行。"""
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="gpt-4o-mini")
    calls: list[str] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        calls.append(entry["name"])
        return {"choices": [{"message": {"content": "完成"}}], "usage": {"total_tokens": 3}}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})
    res = _submit_run(client, content="淘汰后继续", provider="siliconflow")
    assert res.status_code == 202, res.text
    run_id = res.json()["data"]["run_id"]

    # 模拟 LRU：填满元信息表使这条 run 被淘汰，覆盖表同样清空（不是重启）。
    for index in range(run_cache.MAX_META + 8):
        run_cache.set_provider_meta(f"filler-{index}", requested_provider="filler")
    run_queue._OVERRIDES.clear()
    assert run_cache.get_provider_meta(run_id) == {}

    await _claim_and_execute(env)

    assert calls == ["siliconflow"]
    assert env.runs.rows[run_id]["status"] == "succeeded"
    assert [r["provider"] for r in env.audit.rows] == ["siliconflow"]


@pytest.mark.asyncio
async def test_locked_provider_removed_from_catalog_fails_without_upstream_call(
    env, monkeypatch
) -> None:
    """锁定 provider 被删（或不再可见）→ run failed，一次上游调用都不发。

    失败由现有选路权限 fail-closed（``provider_not_found``），不需要新错误码：
    「你锁的那家现在没有了」本来就是这个码的含义。
    """
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="gpt-4o-mini")
    calls: list[str] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        calls.append(entry["name"])
        return {"choices": [{"message": {"content": "不该被调用"}}]}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})
    res = _submit_run(client, content="锁定的渠道随后被删", provider="siliconflow")
    assert res.status_code == 202, res.text
    run_id = res.json()["data"]["run_id"]

    # 渠道被管理员删除：目录里不再有 siliconflow。
    env.entries[ADMIN_OID] = [
        entry for entry in env.entries[ADMIN_OID] if entry["name"] != "siliconflow"
    ]
    run_queue.reset()

    await _claim_and_execute(env)

    assert calls == []
    row = env.runs.rows[run_id]
    assert row["status"] == "failed"
    assert row["error_code"] == "provider_not_found"


@pytest.mark.asyncio
async def test_auto_run_persists_no_lock_and_stays_auto_after_restart(
    env, monkeypatch
) -> None:
    """自动 run：``AI_RUNS.MODEL`` 保持原表达式（NULL），重启后仍是自动路由。"""
    # glm-4 只在 siliconflow 上声明，自动模式没有歧义，便于断言实际命中。
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="glm-4")
    calls: list[tuple[str, str]] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        calls.append((entry["name"], payload["model"]))
        return {"choices": [{"message": {"content": "完成"}}], "usage": {"total_tokens": 2}}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})
    res = _submit_run(client, content="自动模式")
    assert res.status_code == 202, res.text
    body = res.json()["data"]
    run_id = body["run_id"]
    assert body["provider"] is None
    assert body["provider_locked"] is False
    assert env.runs.rows[run_id]["model"] is None

    run_queue.reset()
    pre = await run_queue.run_detail(
        user={"id": ADMIN_OID, "per": ["admin"]}, run_id=run_id
    )
    assert pre["run"]["requested_provider"] is None
    assert pre["run"]["provider_locked"] is False
    assert pre["run"]["model"] is None

    await _claim_and_execute(env)

    assert calls == [("siliconflow", "glm-4")]
    assert env.runs.rows[run_id]["status"] == "succeeded"


@pytest.mark.asyncio
async def test_corrupt_provider_lock_marker_fails_closed(env, monkeypatch) -> None:
    """有前缀但无法解析 = 损坏：run failed + ``AI_RUN_PROVIDER_LOCK_INVALID``，不发上游。"""
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="gpt-4o-mini")
    calls: list[str] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        calls.append(entry["name"])
        return {"choices": [{"message": {"content": "不该被调用"}}]}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})
    res = _submit_run(client, content="标记被写坏", provider="openai")
    assert res.status_code == 202, res.text
    run_id = res.json()["data"]["run_id"]

    # 模拟历史/人为写入错误值：前缀在、后缀不合法（空格）。
    env.runs.rows[run_id]["model"] = "lock:openai broken"
    run_queue.reset()

    await _claim_and_execute(env)

    assert calls == []
    row = env.runs.rows[run_id]
    assert row["status"] == "failed"
    assert row["error_code"] == run_queue.PROVIDER_LOCK_INVALID_CODE
    assert row["error_message"] == run_queue.PROVIDER_LOCK_INVALID_MESSAGE


def test_dedupe_provider_matrix(env, monkeypatch) -> None:
    """同一 ``client_msg_id`` 的 5 格矩阵：相容的 dedupe 202，冲突的 409 + 审计。

    自动 run 不能被重试改写成锁定（那是静默扩大约束），锁 A 也不能被改成锁 B
    （那是静默更换上游）。两种都回 ``AI_RUN_PROVIDER_CONFLICT`` 并写入 rejected 流水。
    """
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="gpt-4o-mini")
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))
    client = _conv_client({"id": ADMIN_OID, "per": ["admin"]})

    def _conflicts() -> list[dict]:
        return [
            row
            for row in env.audit.rows
            if row.get("error_code") == run_queue.PROVIDER_CONFLICT_CODE
        ]

    # 1) 原自动 + 本次未传 → 202 dedupe。
    first = _submit_run(client, content="自动重试", client_msg_id="k-auto")
    assert first.status_code == 202
    auto_run = first.json()["data"]["run_id"]
    again = _submit_run(client, content="自动重试", client_msg_id="k-auto")
    assert again.status_code == 202, again.text
    assert again.json()["data"]["deduped"] is True
    assert again.json()["data"]["provider"] is None
    assert again.json()["data"]["provider_locked"] is False
    _retire(env, auto_run)

    # 2) 原自动 + 本次指定 X → 409，且不静默忽略。
    second = _submit_run(client, content="自动被改成锁定", client_msg_id="k-auto-2")
    auto_run_2 = second.json()["data"]["run_id"]
    conflict = _submit_run(
        client, content="自动被改成锁定", provider="openai", client_msg_id="k-auto-2"
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["code"] == run_queue.PROVIDER_CONFLICT_CODE
    assert [row["provider"] for row in _conflicts()] == ["openai"]
    assert _conflicts()[0]["status"] == "rejected"
    assert _conflicts()[0]["http_status"] == 409
    _retire(env, auto_run_2)

    # 3) 原锁 X + 本次 X → 202 dedupe。
    third = _submit_run(
        client, content="锁 openai", provider="openai", client_msg_id="k-lock"
    )
    assert third.status_code == 202
    locked_run = third.json()["data"]["run_id"]
    same = _submit_run(
        client, content="锁 openai", provider="openai", client_msg_id="k-lock"
    )
    assert same.status_code == 202, same.text
    assert same.json()["data"]["deduped"] is True
    assert same.json()["data"]["provider"] == "openai"
    assert same.json()["data"]["provider_locked"] is True
    _retire(env, locked_run)

    # 4) 原锁 X + 本次未传 → 202 且保留 X（内存清空也照样从落库的锁读回）。
    fourth = _submit_run(
        client, content="锁 openai 后漏传", provider="openai", client_msg_id="k-lock-2"
    )
    locked_run_2 = fourth.json()["data"]["run_id"]
    run_queue.reset()
    kept = _submit_run(
        client, content="锁 openai 后漏传", client_msg_id="k-lock-2"
    )
    assert kept.status_code == 202, kept.text
    assert kept.json()["data"]["deduped"] is True
    assert kept.json()["data"]["provider"] == "openai"
    assert kept.json()["data"]["provider_locked"] is True
    _retire(env, locked_run_2)

    # 5) 原锁 X + 本次 Y → 409。
    fifth = _submit_run(
        client, content="锁 openai 换 siliconflow", provider="openai", client_msg_id="k-lock-3"
    )
    locked_run_3 = fifth.json()["data"]["run_id"]
    switched = _submit_run(
        client,
        content="锁 openai 换 siliconflow",
        provider="siliconflow",
        client_msg_id="k-lock-3",
    )
    assert switched.status_code == 409, switched.text
    assert switched.json()["error"]["code"] == run_queue.PROVIDER_CONFLICT_CODE
    assert [row["provider"] for row in _conflicts()] == ["openai", "siliconflow"]
    _retire(env, locked_run_3)


# ---------------------------------------------------------------------------
# 7. 保留前缀与锁语义的边界（自动 run 不得被字面名字误伤）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_auto_run_model_that_looks_like_a_lock_does_not_become_one(
    env, monkeypatch
) -> None:
    """自动 run 的模型名字面是 ``lock:openai`` 时：不写锁、不固定渠道、不 403。

    scene / 定时任务的模型名是用户可控的（定时任务甚至允许原样保留解析不了的
    字符串）。落库时若把这种名字当锁，普通用户的自动 run 会在执行期被
    ``provider_forbidden`` 拒绝，管理员则会被静默固定到某一家——两种都不符合用户预期。
    """
    # department 用户没有 provider 权限：一旦被误判成显式锁，执行期必然 403。
    env.conv.seed(CONV_OID, owner_oid=DEPT_OID, model="glm-4")
    calls: list[tuple[str, str]] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        calls.append((entry["name"], payload["model"]))
        return {"choices": [{"message": {"content": "完成"}}], "usage": {"total_tokens": 2}}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    submitted = await run_queue.submit(
        user={"id": DEPT_OID, "per": ["department"]},
        conversation_oid=CONV_OID,
        content="模型名恰好是保留前缀",
        model="lock:openai",
    )

    row = env.runs.rows[submitted["run_id"]]
    # 只丢弃「记录」，不丢弃执行：该列本来就不参与选路。
    assert row["model"] is None
    detail = await run_queue.run_detail(
        user={"id": DEPT_OID, "per": ["department"]}, run_id=submitted["run_id"]
    )
    assert detail["run"]["provider_locked"] is False
    assert detail["run"]["requested_provider"] is None
    assert detail["run"]["model"] is None

    await _claim_and_execute(env)

    # 自动路由按会话模型（glm-4 只在 siliconflow 上声明）完成：没有 403、没有固定渠道。
    assert calls == [("siliconflow", "glm-4")]
    assert env.runs.rows[submitted["run_id"]]["status"] == "succeeded"
    assert env.runs.rows[submitted["run_id"]]["error_code"] is None
    assert [r["error_code"] for r in env.audit.rows] == [None]

    # scene 形状：model 同时作为「记录」与「按次覆盖」。记录仍然丢弃，执行按自动
    # 语义把该名字当模型解析（未声明 → 404），不是 provider 权限拒绝、不固定渠道。
    calls.clear()
    env.audit.rows.clear()
    scene_shaped = await run_queue.submit(
        user={"id": DEPT_OID, "per": ["department"]},
        conversation_oid=CONV_OID,
        content="scene 形状的保留前缀",
        model="lock:openai",
        overrides={"model": "lock:openai"},
    )
    assert env.runs.rows[scene_shaped["run_id"]]["model"] is None
    await _claim_and_execute(env)

    row = env.runs.rows[scene_shaped["run_id"]]
    assert row["status"] == "failed"
    assert row["error_code"] == "model_not_found"
    assert calls == []
    assert [r["error_code"] for r in env.audit.rows] == ["model_not_found"]


def test_submit_fails_closed_when_routing_drops_the_explicit_provider(
    env, monkeypatch
) -> None:
    """选路层把显式 provider 解析成空 = 锁丢失：500，不静默入队自动 run。"""
    env.conv.seed(CONV_OID, owner_oid=ADMIN_OID, model="gpt-4o-mini")

    async def _route_without_provider(*_args, **_kwargs):
        # 模拟未来重构：forced 分支忘了回填 requested_provider。
        return SimpleNamespace(
            requested_provider=None, resolved=None, candidates=[], locked=False
        )

    monkeypatch.setattr(executor, "select_run_route", _route_without_provider)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    res = _submit_run(
        _conv_client({"id": ADMIN_OID, "per": ["admin"]}),
        content="锁被路由层吃掉",
        provider="openai",
    )

    assert res.status_code == 500, res.text
    assert res.json()["error"]["code"] == run_queue.PROVIDER_LOCK_INVALID_CODE
    assert env.runs.rows == {}
    assert env.msg.rows == []
