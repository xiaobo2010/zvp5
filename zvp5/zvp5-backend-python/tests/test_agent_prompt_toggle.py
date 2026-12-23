"""系统提示词注入开关（``ai.agent_system_prompt_enabled``）。"""

from __future__ import annotations

from services import settings_runtime
from services.agent import context, prompt


def test_system_prompt_enabled_by_default() -> None:
    assert prompt.system_prompt_for_roles(["admin"]) == prompt.ADMIN_SYSTEM_PROMPT
    assert prompt.system_prompt_for_roles(["department"]) == prompt.SYSTEM_PROMPT
    assert prompt.system_prompt_for({"per": ["student"]}) == prompt.SYSTEM_PROMPT


def test_system_prompt_injection_can_be_turned_off(monkeypatch) -> None:
    def fake_get_sync(key: str):
        if key == prompt.SYSTEM_PROMPT_SETTING:
            return False
        return settings_runtime.registry()[key].default

    monkeypatch.setattr(settings_runtime, "get_sync", fake_get_sync)

    assert prompt.system_prompt_enabled() is False
    assert prompt.system_prompt_for_roles(["admin"]) == ""
    assert prompt.system_prompt_for_roles(["department"]) == ""
    assert prompt.system_prompt_for({"per": ["admin"]}) == ""


def test_empty_system_prompt_is_omitted_from_built_messages() -> None:
    messages = context.build_messages(
        "",
        "早期摘要",
        [{"role": "user", "content": "你好"}],
        [{"role": "user", "content": "继续"}],
    )
    assert [item["role"] for item in messages] == ["system", "user", "user"]
    assert "早期摘要" in messages[0]["content"]
    assert all(item.get("content") != "" for item in messages)
