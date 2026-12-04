"""管理员 ZVAgent 图片附件：落库形状、可见性、执行期展开与降级。

图片本体永远留在 FILES 表，消息里只存 oid；只有「最后一条 user 消息」在送上游
前才换成 data URL。历史图片降级成占位文本，避免 base64 每轮重复计费。学生会
既不能上传也不能读 agent 用途的图片。
"""

from __future__ import annotations

import base64
import json

import pytest

from services.agent import run_queue
from services.agent.tool_impl import AgentError
from util.attachment import can_read_attachment

OWNER = "0" * 24
OTHER = "1" * 24
ADMIN = {"id": OWNER, "per": ["admin"]}
DEPARTMENT = {"id": OWNER, "per": ["department"]}
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 32


class FakeFilesRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def add(self, oid: str, **overrides) -> None:
        row = {
            "_id": oid,
            "owner_oid": OWNER,
            "purpose": "agent",
            "status": "stored",
            "mime": "image/png",
            "size_bytes": len(PNG),
        }
        row.update(overrides)
        self.rows[oid] = row

    async def get_meta(self, oid: str):
        return self.rows.get(oid)

    async def get_content(self, oid: str):
        return PNG if oid in self.rows else None


@pytest.fixture
def files_repo(monkeypatch) -> FakeFilesRepo:
    repo = FakeFilesRepo()
    monkeypatch.setattr(run_queue.backends, "get_files_repo", lambda: repo)
    return repo


def test_agent_content_wraps_only_when_images_are_present() -> None:
    assert run_queue._agent_content("看图", []) == "看图"

    raw = run_queue._agent_content("看图", ["a1", "b2"])
    assert json.loads(raw) == [
        {"type": "text", "text": "看图"},
        {"type": "attachment", "oid": "a1"},
        {"type": "attachment", "oid": "b2"},
    ]


def test_user_content_ignores_plain_json_that_is_not_our_part_shape() -> None:
    """用户手打的 ``["hello"]`` 是普通文本，不能被当成附件消息吞掉。"""
    assert run_queue._user_content('["hello"]') == '["hello"]'
    assert run_queue._user_content("普通文本") == "普通文本"
    assert run_queue._user_content("[not json") == "[not json"


def test_user_content_round_trips_attachment_parts() -> None:
    raw = run_queue._agent_content("看图", ["a1"])
    assert run_queue._user_content(raw) == json.loads(raw)


@pytest.mark.asyncio
async def test_validate_agent_attachments_requires_admin(files_repo) -> None:
    files_repo.add("a1")

    with pytest.raises(AgentError) as caught:
        await run_queue._validate_agent_attachments(DEPARTMENT, ["a1"])
    assert caught.value.status_code == 403

    assert await run_queue._validate_agent_attachments(ADMIN, ["a1"]) == ["a1"]


@pytest.mark.asyncio
async def test_validate_agent_attachments_rejects_foreign_or_non_agent(files_repo) -> None:
    files_repo.add("mine")
    files_repo.add("foreign", owner_oid=OTHER)
    files_repo.add("order", purpose="volunteer_order")

    for oid in ("foreign", "order"):
        with pytest.raises(AgentError):
            await run_queue._validate_agent_attachments(ADMIN, [oid])


@pytest.mark.asyncio
async def test_expand_agent_images_only_sends_the_latest_user_message(files_repo) -> None:
    files_repo.add("old")
    files_repo.add("new")
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "第一张"},
                {"type": "attachment", "oid": "old"},
            ],
            "seq": 1,
        },
        {"role": "assistant", "content": "收到", "seq": 2},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "第二张"},
                {"type": "attachment", "oid": "new"},
            ],
            "seq": 3,
        },
    ]

    out = await run_queue._expand_agent_images(messages, ADMIN)

    old_parts = out[0]["content"]
    assert old_parts[0] == {"type": "text", "text": "第一张"}
    assert old_parts[1] == {"type": "text", "text": run_queue.IMAGE_OMITTED_TEXT}

    new_url = out[2]["content"][1]["image_url"]["url"]
    assert new_url.startswith("data:image/png;base64,")
    assert base64.b64decode(new_url.split(",", 1)[1]) == PNG


@pytest.mark.asyncio
async def test_agent_images_are_hidden_from_department_but_visible_to_admin() -> None:
    row = {"purpose": "agent", "owner_oid": OTHER}

    assert (
        await can_read_attachment({"id": OWNER, "per": ["admin"]}, row, None)
    ) is True
    assert (
        await can_read_attachment({"id": OWNER, "per": ["department"]}, row, None)
    ) is False
    # 本人上传的附件不受用途限制（虽然学生会没有上传入口，读判定仍保持一致）。
    assert (
        await can_read_attachment({"id": OTHER, "per": ["department"]}, row, None)
    ) is True
