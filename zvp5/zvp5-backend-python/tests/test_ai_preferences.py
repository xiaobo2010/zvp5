"""用户默认模型偏好端点（``/api/ai/me/default-model``）与 defaults 解析，离线。

被固化的契约：

1. GET 返回**显式存储**的默认模型：未设置 / 存储值失效均回 null（前端视为
   「跟随可用列表第一项」）；
2. PUT 空值清空偏好；非空校验属于当前可见目录并规范化为合格 ID 后落库；PUT
   只返回实际保存的规范值（空值回 null）；
3. PUT 不可用模型回 400 ``AI_DEFAULT_MODEL_NOT_AVAILABLE`` 且不触碰仓储；
4. ``defaults.default_model_for`` 仍按「有效存储值优先 → 目录第一项」解析，
   对目录/仓储异常都 best-effort 不抛。

离线机制：假仓储 monkeypatch ``backends.get_users_repo``，目录映射与凭据条目
monkeypatch ``ai_config.allowed_models_for`` / ``credentials.catalog``；TestClient
只注册 preferences router，认证依赖用 ``app.dependency_overrides`` 注入。

    cd <repo root> && .venv/bin/python -m pytest tests/test_ai_preferences.py -q
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from db import backends
from routers.ai import preferences
from services.ai import config as ai_config
from services.ai import credentials, defaults

PREFIX = "/api/ai"
USER = {"id": "000000000000000000000001", "per": ["student"]}


def _entry(name: str = "lab", models: tuple[str, ...] = ("gpt-x", "gpt-y")) -> dict:
    return {
        "key": f"shared:{name}",
        "scope": "shared",
        "owner_oid": credentials.SHARED_OWNER,
        "name": name,
        "kind": "openai_compat",
        "base_url": f"https://{name}.example.com/v1",
        "models": list(models),
        "enabled": True,
        "oid": "b" * 24,
    }


class _FakeUsersRepo:
    def __init__(self, model: str | None = None) -> None:
        self.model = model
        self.set_calls: list[tuple[str, str | None]] = []

    async def get_default_model(self, oid: str) -> str | None:
        return self.model

    async def set_default_model(self, oid: str, model: str | None) -> None:
        self.set_calls.append((oid, model))
        self.model = model


@pytest.fixture()
def env(monkeypatch):
    """返回 ``(repo, client)``；目录默认包含 ``lab/gpt-x`` 与 ``lab/gpt-y``。"""

    repo = _FakeUsersRepo()
    entries = [_entry()]
    available = {"lab/gpt-x": "shared:lab", "lab/gpt-y": "shared:lab"}

    async def allowed(_user_oid):
        return dict(available)

    async def catalog(_user_oid):
        return [dict(item) for item in entries]

    monkeypatch.setattr(backends, "get_users_repo", lambda *a, **k: repo)
    monkeypatch.setattr(ai_config, "allowed_models_for", allowed)
    monkeypatch.setattr(credentials, "catalog", catalog)

    app = FastAPI()
    app.include_router(preferences.router, prefix=PREFIX)
    app.dependency_overrides[preferences.get_current_user] = lambda: USER
    return repo, TestClient(app)


def test_get_returns_null_when_unset(env) -> None:
    repo, client = env

    response = client.get(f"{PREFIX}/me/default-model")

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "status": "ok",
        "code": 200,
        "data": {"model": None},
    }
    assert repo.set_calls == []


def test_get_returns_stored_model_when_still_available(env) -> None:
    repo, client = env
    repo.model = "lab/gpt-y"

    body = client.get(f"{PREFIX}/me/default-model").json()

    assert body["data"]["model"] == "lab/gpt-y"


def test_get_returns_null_when_stored_model_is_gone(env) -> None:
    repo, client = env
    repo.model = "lab/removed"

    body = client.get(f"{PREFIX}/me/default-model").json()

    assert body["data"]["model"] is None


def test_get_returns_null_when_no_model_is_available(env, monkeypatch) -> None:
    _repo, client = env

    async def none_allowed(_user_oid):
        return {}

    monkeypatch.setattr(ai_config, "allowed_models_for", none_allowed)

    body = client.get(f"{PREFIX}/me/default-model").json()

    assert body["data"]["model"] is None


def test_put_saves_qualified_model_id(env) -> None:
    repo, client = env

    response = client.put(
        f"{PREFIX}/me/default-model", json={"model": " lab/gpt-y "}
    )

    assert response.status_code == 200
    assert repo.set_calls == [(USER["id"], "lab/gpt-y")]
    assert response.json()["data"]["model"] == "lab/gpt-y"


def test_put_resolves_unique_bare_alias_to_qualified_id(env, monkeypatch) -> None:
    repo, client = env

    async def allowed(_user_oid):
        return {
            "lab/gpt-x": "shared:lab",
            "lab/gpt-y": "shared:lab",
            "gpt-y": "shared:lab",
        }

    monkeypatch.setattr(ai_config, "allowed_models_for", allowed)

    response = client.put(f"{PREFIX}/me/default-model", json={"model": "gpt-y"})

    assert response.status_code == 200
    assert repo.set_calls == [(USER["id"], "lab/gpt-y")]
    assert response.json()["data"]["model"] == "lab/gpt-y"


@pytest.mark.parametrize("payload", [{"model": None}, {"model": ""}, {"model": "   "}, {}])
def test_put_blank_or_null_clears_the_preference(env, payload) -> None:
    repo, client = env
    repo.model = "lab/gpt-y"

    response = client.put(f"{PREFIX}/me/default-model", json=payload)

    assert response.status_code == 200
    assert repo.set_calls == [(USER["id"], None)]
    # PUT 只回显保存值：清空后回 null（由调用方解释为跟随目录第一项）。
    assert response.json()["data"]["model"] is None


def test_put_rejects_unavailable_model_and_does_not_write(env) -> None:
    repo, client = env

    response = client.put(
        f"{PREFIX}/me/default-model", json={"model": "lab/not-there"}
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "AI_DEFAULT_MODEL_NOT_AVAILABLE"
    assert repo.set_calls == []


def test_put_rejects_model_from_another_users_catalog(env, monkeypatch) -> None:
    repo, client = env

    async def foreign_catalog(_user_oid):
        return [_entry(name="personal", models=("gpt-x",))]

    monkeypatch.setattr(credentials, "catalog", foreign_catalog)

    response = client.put(
        f"{PREFIX}/me/default-model", json={"model": "personal/gpt-x"}
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "AI_DEFAULT_MODEL_NOT_AVAILABLE"
    assert repo.set_calls == []


@pytest.mark.asyncio
async def test_defaults_falls_back_to_first_when_unset(monkeypatch) -> None:
    async def allowed(_user_oid):
        return {"lab/gpt-x": "shared:lab", "lab/gpt-y": "shared:lab"}

    repo = _FakeUsersRepo()
    monkeypatch.setattr(ai_config, "allowed_models_for", allowed)
    monkeypatch.setattr(backends, "get_users_repo", lambda *a, **k: repo)

    assert await defaults.default_model_for(USER["id"]) == "lab/gpt-x"
    assert await defaults.stored_default_model_for(USER["id"]) is None


@pytest.mark.asyncio
async def test_defaults_prefers_valid_stored_model(monkeypatch) -> None:
    async def allowed(_user_oid):
        return {"lab/gpt-x": "shared:lab", "lab/gpt-y": "shared:lab"}

    repo = _FakeUsersRepo(model="lab/gpt-y")
    monkeypatch.setattr(ai_config, "allowed_models_for", allowed)
    monkeypatch.setattr(backends, "get_users_repo", lambda *a, **k: repo)

    assert await defaults.default_model_for(USER["id"]) == "lab/gpt-y"
    assert await defaults.stored_default_model_for(USER["id"]) == "lab/gpt-y"


@pytest.mark.asyncio
async def test_defaults_falls_back_when_repo_lacks_method(monkeypatch) -> None:
    async def allowed(_user_oid):
        return {"lab/gpt-x": "shared:lab", "lab/gpt-y": "shared:lab"}

    monkeypatch.setattr(ai_config, "allowed_models_for", allowed)
    monkeypatch.setattr(backends, "get_users_repo", lambda *a, **k: object())

    assert await defaults.default_model_for(USER["id"]) == "lab/gpt-x"


@pytest.mark.asyncio
async def test_defaults_falls_back_when_repo_raises(monkeypatch) -> None:
    class BrokenRepo:
        async def get_default_model(self, oid: str) -> str | None:
            raise RuntimeError("db down")

    async def allowed(_user_oid):
        return {"lab/gpt-x": "shared:lab"}

    monkeypatch.setattr(ai_config, "allowed_models_for", allowed)
    monkeypatch.setattr(backends, "get_users_repo", lambda *a, **k: BrokenRepo())

    assert await defaults.default_model_for(USER["id"]) == "lab/gpt-x"


@pytest.mark.asyncio
async def test_defaults_returns_none_when_catalog_fails(monkeypatch) -> None:
    async def boom(_user_oid):
        raise RuntimeError("catalog down")

    monkeypatch.setattr(ai_config, "allowed_models_for", boom)

    assert await defaults.default_model_for(USER["id"]) is None
