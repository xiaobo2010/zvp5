"""个人 key 调用不计入 AI 调用审计流水。"""

from __future__ import annotations

import asyncio

from db import backends
from services.ai import audit


def test_audit_record_skips_personal_scope(monkeypatch) -> None:
    rows: list[dict] = []

    class Repo:
        async def insert(self, **fields) -> str:
            rows.append(fields)
            return "a" * 24

    monkeypatch.setattr(backends, "get_ai_call_logs_repo", lambda session=None: Repo())

    asyncio.run(
        audit.record(
            user_oid="a" * 24,
            capability="chat",
            endpoint=audit.ENDPOINT_CHAT,
            key_scope="personal",
            status="success",
        )
    )
    assert rows == []

    asyncio.run(
        audit.record(
            user_oid="a" * 24,
            capability="chat",
            endpoint=audit.ENDPOINT_CHAT,
            key_scope="shared",
            status="success",
        )
    )
    assert [row["key_scope"] for row in rows] == ["shared"]
