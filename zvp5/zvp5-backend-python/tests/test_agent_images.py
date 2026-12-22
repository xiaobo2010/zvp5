"""管理员 ZVAgent 图片附件：落库形状、可见性、执行期展开与降级。

图片本体永远留在 FILES 表，消息里只存 oid；只有「最后一条 user 消息」在送上游
前才换成 data URL。历史图片降级成占位文本，避免 base64 每轮重复计费。学生会
既不能上传也不能读 agent 用途的图片。
"""

from __future__ import annotations

import base64
import io
import json

import pytest
from PIL import Image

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
    """用户手打的 ``["hello"]`` 是普通文本，不能被误判为附件消息。"""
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


def _inline_png_data_url() -> tuple[str, bytes]:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 6), (255, 0, 0)).save(buffer, format="PNG")
    raw = buffer.getvalue()
    encoded = base64.b64encode(raw).decode("ascii")
    return f"data:image/png;base64,{encoded}", raw


def test_agent_content_inline_image_parts_keep_only_metadata() -> None:
    data_url, _raw = _inline_png_data_url()
    prepared = [
        {
            "id": "img-0001",
            "mime": "image/png",
            "width": 8,
            "height": 6,
            "size": 123,
            "data_url": data_url,
        }
    ]
    raw = run_queue._agent_content("看图", [], prepared)
    parts = json.loads(raw)
    assert parts == [
        {"type": "text", "text": "看图"},
        {"type": "inline_image", "id": "img-0001", "mime": "image/png", "width": 8, "height": 6},
    ]
    assert data_url not in raw


@pytest.mark.asyncio
async def test_validate_agent_inline_images_accepts_compressed_images(files_repo) -> None:
    data_url, raw = _inline_png_data_url()
    items = [{"id": "img-0001", "data_url": data_url}]

    with pytest.raises(AgentError) as caught:
        await run_queue._validate_agent_inline_images(DEPARTMENT, items)
    assert caught.value.status_code == 403

    prepared = await run_queue._validate_agent_inline_images(ADMIN, items)
    assert len(prepared) == 1
    assert prepared[0]["id"] == "img-0001"
    assert prepared[0]["mime"] == "image/png"
    assert prepared[0]["width"] == 8
    assert prepared[0]["height"] == 6
    assert prepared[0]["size"] == len(raw)
    assert prepared[0]["data_url"].startswith("data:image/png;base64,")


@pytest.mark.asyncio
async def test_validate_agent_inline_images_rejects_bad_payloads(files_repo) -> None:
    data_url, _raw = _inline_png_data_url()
    bad_cases = [
        [{"id": "short", "data_url": data_url}],
        [{"id": "img-0001", "data_url": "data:text/plain;base64,AAAA"}],
        [{"id": "img-0001", "data_url": "data:image/png;base64,AAAA"}],
        [{"id": "img-0001", "data_url": data_url}, {"id": "img-0001", "data_url": data_url}],
        [{"id": f"img-{i:04d}", "data_url": data_url} for i in range(5)],
    ]
    for items in bad_cases:
        with pytest.raises(AgentError) as caught:
            await run_queue._validate_agent_inline_images(ADMIN, items)
        assert caught.value.status_code == 400


@pytest.mark.asyncio
async def test_inline_images_expand_only_for_latest_user_and_owner(monkeypatch) -> None:
    run_queue._inline_images.clear()
    data_url, raw = _inline_png_data_url()
    prepared = await run_queue._validate_agent_inline_images(
        ADMIN, [{"id": "img-0001", "data_url": data_url}]
    )
    run_queue._remember_inline_images(OWNER, prepared)
    try:
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "旧图"},
                    {"type": "inline_image", "id": "img-old", "mime": "image/png"},
                ],
                "seq": 1,
            },
            {"role": "assistant", "content": "收到", "seq": 2},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "新图"},
                    {"type": "inline_image", "id": "img-0001", "mime": "image/png"},
                ],
                "seq": 3,
            },
        ]
        out = await run_queue._expand_agent_images(messages, ADMIN)
        assert out[0]["content"][1] == {"type": "text", "text": run_queue.IMAGE_OMITTED_TEXT}
        url = out[2]["content"][1]["image_url"]["url"]
        assert url.startswith("data:image/png;base64,")
        assert base64.b64decode(url.split(",", 1)[1]) == raw

        # 别人拿到同一个 id 也读不到当前用户的内联图。
        other_admin = {"id": OTHER, "per": ["admin"]}
        out_other = await run_queue._expand_agent_images(messages, other_admin)
        assert out_other[2]["content"][1] == {
            "type": "text",
            "text": run_queue.IMAGE_OMITTED_TEXT,
        }
    finally:
        run_queue._inline_images.clear()
