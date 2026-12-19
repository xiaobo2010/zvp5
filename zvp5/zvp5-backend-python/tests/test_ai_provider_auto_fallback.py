"""P0-1 自动故障转移恢复与 P1-2 存量 qualified model 切换 provider 的真实路径测试。

所有用例全部走真实 ``credentials.resolve_model`` 与 ``routing.select_route_from_entries``，
不使用 ``resolve_model`` / ``locked=False`` mock 构造不可达状态。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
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
CONV_OID = "a" * 32
SECRET = "sk-unit-test-0123456789abcdef"


def _now(offset: float = 0.0) -> datetime:
    return datetime(2026, 12, 1, 12, 0, 0) + timedelta(seconds=offset)


def _entry(
    name: str,
    oid: str,
    *,
    scope: str = "shared",
    models: tuple[str, ...] = ("gpt-4o-mini",),
) -> dict:
    return {
        "key": f"{scope}:{oid}",
        "scope": scope,
        "owner_oid": ADMIN_OID if scope == "personal" else credentials.SHARED_OWNER,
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
        return True, int(amount), default_limit


class FakePromptAuditRepo:
    async def insert(self, **_kwargs) -> str:
        return "p" * 24

    async def update_outcome(self, *_args, **_kwargs) -> None:
        return None


class FakeAgentEventsRepo:
    async def insert(self, **fields) -> str:
        return "e" * 24

    async def append_batch(self, rows) -> None:
        return None


class FakeUsersRepo:
    async def get_for_auth(self, user_oid: str) -> dict:
        return {"_id": user_oid, "roles": ["admin"], "banned": False}

    async def get_by_oid(self, user_oid: str) -> dict:
        return {"_id": user_oid, "roles": ["admin"], "banned": False}


class FakeConversationsRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def seed(self, model: str | None = "siliconflow/gpt-4o-mini") -> dict:
        row = {
            "_id": CONV_OID,
            "owner_oid": ADMIN_OID,
            "mode": "agent",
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
        self.rows[CONV_OID] = row
        return row

    async def get(self, oid: str, owner_oid: str) -> dict | None:
        row = self.rows.get(str(oid))
        if row is None or str(row["owner_oid"]) != str(owner_oid):
            return None
        return dict(row)


class FakeMessagesRepo:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    async def append_batch(self, conversation_oid: str, rows, *, usage=None):
        base = len(self.rows)
        inserted = []
        for offset, item in enumerate(rows):
            row = dict(item)
            row["_id"] = row.pop("oid")
            row["seq"] = base + offset + 1
            row["conversation_oid"] = conversation_oid
            row["created_at"] = _now(row["seq"])
            self.rows.append(row)
            inserted.append(dict(row))
        return inserted

    async def list_after(self, conversation_oid: str, after_seq: int = 0, *, limit: int = 100):
        return [
            dict(r)
            for r in self.rows
            if r["conversation_oid"] == conversation_oid and r["seq"] > after_seq
        ][:limit]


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
        queued = [r for r in self.rows.values() if r["status"] == "queued"]
        if not queued:
            return None
        row = queued[0]
        row["status"] = "running"
        return dict(row)

    async def get(self, run_id: str, owner_oid: str) -> dict | None:
        row = self.rows.get(str(run_id))
        if row is None or str(row["owner_oid"]) != str(owner_oid):
            return None
        return dict(row)

    async def finish(self, run_id: str, **fields) -> bool:
        row = self.rows.get(str(run_id))
        if row is None or row["status"] not in ("queued", "running"):
            return False
        row.update(fields)
        return True

    async def heartbeat(self, run_id: str) -> bool:
        return True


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
    msg = FakeMessagesRepo()
    runs = FakeRunsRepo(msg)
    audit_repo = FakeAuditRepo()

    monkeypatch.setattr(backends, "get_ai_conversations_repo", lambda session=None: conv)
    monkeypatch.setattr(backends, "get_ai_messages_repo", lambda session=None: msg)
    monkeypatch.setattr(backends, "get_ai_runs_repo", lambda session=None: runs)
    monkeypatch.setattr(backends, "get_ai_agent_events_repo", lambda session=None: FakeAgentEventsRepo())
    monkeypatch.setattr(backends, "get_ai_call_logs_repo", lambda session=None: audit_repo)
    monkeypatch.setattr(backends, "get_ai_quota_repo", lambda session=None: FakeQuotaRepo())
    monkeypatch.setattr(backends, "get_ai_prompt_audit_repo", lambda session=None: FakePromptAuditRepo())
    monkeypatch.setattr(backends, "get_users_repo", lambda session=None: FakeUsersRepo())

    async def _unlocked(_user_oid: str) -> bool:
        return True

    async def _resolve_key(_entry: dict) -> str:
        return SECRET

    monkeypatch.setattr(agent_unlock, "is_unlocked", _unlocked)
    monkeypatch.setattr(credentials, "resolve_api_key", _resolve_key)

    entries = [
        _entry("siliconflow", "a" * 24, models=("gpt-4o-mini", "glm-4", "Qwen/Qwen2.5-7B-Instruct")),
        _entry("openai", "b" * 24, models=("gpt-4o-mini", "Qwen/Qwen2.5-7B-Instruct")),
    ]

    async def _catalog(_user_oid: str) -> list[dict]:
        return [dict(e) for e in entries]

    monkeypatch.setattr(credentials, "catalog", _catalog)

    async def _allowed(*_args, **_kwargs):
        return safety_guard.ALLOWED

    monkeypatch.setattr(safety_guard, "screen", _allowed)

    return SimpleNamespace(conv=conv, msg=msg, runs=runs, audit=audit_repo, entries=entries)


def _conv_client() -> TestClient:
    app = FastAPI()
    app.include_router(ai_conversations_router.router, prefix="/api/ai")
    app.dependency_overrides[get_current_user] = lambda: {"id": ADMIN_OID, "per": ["admin"]}
    return TestClient(app)


def _chat_client() -> TestClient:
    app = FastAPI()
    app.include_router(ai_router.router, prefix="/api/ai")
    identity = lambda: {"id": ADMIN_OID, "per": ["admin"]}  # noqa: E731
    app.dependency_overrides[get_current_user] = identity
    app.dependency_overrides[ai_router.get_ai_client] = identity
    app.dependency_overrides[inject_log] = lambda: StubLog()
    return TestClient(app)


# ---------------------------------------------------------------------------
# P0-1：自动模式故障转移恢复 vs 直调 /v1 与 agent 显式 provider 硬锁
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_agent_auto_mode_preferred_provider_in_cooldown_falls_back_with_bare_model(
    env, monkeypatch
) -> None:
    """agent 自动模式下首选渠道冷却时，自动回退到同一无前缀模型名的另一渠道，且发给上游的是无前缀模型名。"""
    env.conv.seed("siliconflow/gpt-4o-mini")
    for _ in range(routing.FAILURE_THRESHOLD):
        await routing.mark_failure(f"shared:{'a' * 24}")

    seen: list[tuple[str, str]] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        seen.append((entry["name"], payload["model"]))
        return {"choices": [{"message": {"content": "兜底成功"}}], "usage": {"total_tokens": 5}}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    res = _conv_client().post(
        f"/api/ai/conversations/{CONV_OID}/runs",
        json={"content": "检查"},
    )
    assert res.status_code == 202
    run_id = res.json()["data"]["run_id"]
    claimed = await env.runs.claim_next()
    assert claimed is not None
    await run_queue._execute(claimed, asyncio.Semaphore(1))

    assert seen == [("openai", "gpt-4o-mini")]
    assert env.runs.rows[run_id]["status"] == "succeeded"
    assert [(r["provider"], r["model"], r["status"]) for r in env.audit.rows] == [
        ("openai", "openai/gpt-4o-mini", "success")
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error_code",
    ["AI_UPSTREAM_ERROR", "AI_UPSTREAM_RATE_LIMIT", "AI_TIMEOUT"],
)
async def test_agent_auto_mode_retries_other_provider_on_transient_failure(
    env, monkeypatch, error_code: str
) -> None:
    """agent 自动模式下 qualified 模型遇到 502/429/超时 时，自动故障转移到同一无前缀模型名的备选渠道。"""
    seen: list[tuple[str, str]] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        seen.append((entry["name"], payload["model"]))
        if entry["name"] == "siliconflow":
            raise routing.RouteError(error_code, "transient", 502)
        return {"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 7}}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)

    result = await executor.run(
        user={"id": ADMIN_OID, "per": ["admin"]},
        messages=[{"role": "user", "content": "hi"}],
        model="siliconflow/gpt-4o-mini",
    )

    assert seen == [("siliconflow", "gpt-4o-mini"), ("openai", "gpt-4o-mini")]
    assert result["provider"] == "openai"
    assert result["requested_provider"] is None
    assert env.audit.rows[-1]["provider"] == "openai"
    assert env.audit.rows[-1]["model"] == "openai/gpt-4o-mini"


@pytest.mark.asyncio
async def test_v1_chat_explicit_qualified_model_does_not_cross_provider(
    env, monkeypatch
) -> None:
    """直接 /v1/chat/completions 显式传 qualified model 时硬锁，失败或冷却绝不跨 provider。"""
    seen: list[str] = []

    async def _fail(payload: dict, entry: dict, api_key: str) -> dict:
        seen.append(entry["name"])
        raise routing.RouteError("AI_UPSTREAM_ERROR", "boom", 502)

    monkeypatch.setattr(providers, "chat_completion", _fail)

    res = _chat_client().post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "siliconflow/gpt-4o-mini",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res.status_code == 502
    assert seen == ["siliconflow"]

    for _ in range(routing.FAILURE_THRESHOLD):
        await routing.mark_failure(f"shared:{'a' * 24}")
    cooldown_res = _chat_client().post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "siliconflow/gpt-4o-mini",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert cooldown_res.status_code == 503
    assert cooldown_res.json()["error"]["code"] == "provider_unavailable"


def test_v1_chat_explicit_qualified_model_with_mismatched_provider_still_400(env) -> None:
    """直接 /v1/chat/completions 显式 qualified 与 provider 冲突仍返回 400 model_provider_mismatch。"""
    res = _chat_client().post(
        "/api/ai/v1/chat/completions",
        json={
            "model": "siliconflow/gpt-4o-mini",
            "provider": "openai",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "model_provider_mismatch"


@pytest.mark.asyncio
async def test_agent_explicit_provider_does_not_cross_provider(env, monkeypatch) -> None:
    """agent run 显式指定 provider 时硬锁，失败或冷却不跨 provider。"""
    seen: list[str] = []

    async def _fail(payload: dict, entry: dict, api_key: str) -> dict:
        seen.append(entry["name"])
        raise routing.RouteError("AI_UPSTREAM_RATE_LIMIT", "limited", 502)

    monkeypatch.setattr(providers, "chat_completion", _fail)

    with pytest.raises(AgentError) as exc_run:
        await executor.run(
            user={"id": ADMIN_OID, "per": ["admin"]},
            messages=[{"role": "user", "content": "hi"}],
            model="siliconflow/gpt-4o-mini",
            provider="siliconflow",
        )
    assert exc_run.value.code == "AI_UPSTREAM_RATE_LIMIT"
    assert seen == ["siliconflow"]


# ---------------------------------------------------------------------------
# P1-2：存量会话 qualified model + 显式 provider 切换
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_p12_qualified_seed_switch_provider_e2e_and_locked_to_target(
    env, monkeypatch
) -> None:
    """会话 model=siliconflow/gpt-4o-mini 时显式切 provider=openai：按无前缀模型名重新解析并锁定 openai。"""
    env.conv.seed("siliconflow/gpt-4o-mini")
    seen: list[tuple[str, str]] = []

    async def _fake_chat(payload: dict, entry: dict, api_key: str) -> dict:
        seen.append((entry["name"], payload["model"]))
        return {"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 8}}

    monkeypatch.setattr(providers, "chat_completion", _fake_chat)
    monkeypatch.setattr(run_queue, "kick", lambda: asyncio.sleep(0))

    client = _conv_client()
    submit_res = client.post(
        f"/api/ai/conversations/{CONV_OID}/runs",
        json={"content": "用 openai 跑", "provider": "openai"},
    )
    assert submit_res.status_code == 202, submit_res.text
    run_id = submit_res.json()["data"]["run_id"]
    assert submit_res.json()["data"]["provider"] == "openai"

    claimed = await env.runs.claim_next()
    assert claimed is not None
    await run_queue._execute(claimed, asyncio.Semaphore(1))

    assert seen == [("openai", "gpt-4o-mini")]
    assert env.runs.rows[run_id]["status"] == "succeeded"

    # 目标 provider openai 冷却时，应报 503 provider_unavailable，不回退到 siliconflow。
    for _ in range(routing.FAILURE_THRESHOLD):
        await routing.mark_failure(f"shared:{'b' * 24}")
    with pytest.raises(AgentError) as excinfo:
        await executor._resolve_run_model(
            user_oid=ADMIN_OID,
            roles=["admin"],
            model="siliconflow/gpt-4o-mini",
            provider="openai",
            request_id="req-cool",
            snapshot="admin",
        )
    assert excinfo.value.code == "provider_unavailable"
    assert excinfo.value.status_code == 503


@pytest.mark.asyncio
async def test_p12_resolve_run_model_handles_slash_bare_name_and_rejects_empty_bare_name(
    env,
) -> None:
    """含斜杠的无前缀模型名可跨 provider 重解析；bare name 为空或目标无该模型时明确报错。"""
    chosen, candidates, requested = await executor._resolve_run_model(
        user_oid=ADMIN_OID,
        roles=["admin"],
        model="siliconflow/Qwen/Qwen2.5-7B-Instruct",
        provider="openai",
        request_id="req-slash",
        snapshot="admin",
    )
    assert chosen == "openai/Qwen/Qwen2.5-7B-Instruct"
    assert [c["name"] for c in candidates] == ["openai"]
    assert requested == "openai"

    with pytest.raises(AgentError) as empty_bare:
        await executor._resolve_run_model(
            user_oid=ADMIN_OID,
            roles=["admin"],
            model="siliconflow/",
            provider="openai",
            request_id="req-empty-bare",
            snapshot="admin",
        )
    assert empty_bare.value.code == "model_not_found"
    assert empty_bare.value.status_code == 404

    with pytest.raises(AgentError) as missing_on_target:
        await executor._resolve_run_model(
            user_oid=ADMIN_OID,
            roles=["admin"],
            model="siliconflow/glm-4",
            provider="openai",
            request_id="req-missing-target",
            snapshot="admin",
        )
    assert missing_on_target.value.code == "model_not_found"
    assert missing_on_target.value.status_code == 404
