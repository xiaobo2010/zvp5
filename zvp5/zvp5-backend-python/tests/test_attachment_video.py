"""视频附件：上传落库、通知用途可读、签名直链与 Range 分段读取。

离线：files/users 仓储与日志使用测试桩；真实的 multipart 解析、魔数识别、
``process_upload`` 与路由响应都在链路上。
"""

from __future__ import annotations

import hashlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from db import backends
from routers import attachments_router
from typings.log import inject_log
from util import attachment
from util.object_id import get_current_user, optional_current_user

PREFIX = "/api/attachments"
ADMIN_OID = "64b7f0c2e1a3b4c5d6e7b001"
STUDENT_OID = "64b7f0c2e1a3b4c5d6e7b002"
FILE_OID = "64b7f0c2e1a3b4c5d6e7b010"

MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2avc1mp41" + b"\x00" * 64
WEBM = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\xf7\x81\x01\x42\xf2\x81\x04\x42\xf3\x81\x08\x42\x82\x84webm" + b"\x00" * 32


class _FakeLog:
    def with_text(self, *_args, **_kwargs):
        return self

    async def insert_log(self) -> None:
        return None


class _FakeUsersRepo:
    async def get_by_oid(self, oid: str):
        per = ["admin"] if oid == ADMIN_OID else ["student"]
        return {"_id": oid, "id": oid, "per": per, "banned": False}


class _FakeFilesRepo:
    def __init__(self) -> None:
        self.created: list[dict] = []
        self.rows: dict[str, dict] = {}
        self.events: list[tuple] = []
        self._seq = 0

    async def find_by_sha256(self, owner_oid, sha256, kind):
        return None

    async def create(self, owner_oid, kind, parent_oid, mime, size_bytes, width,
                     height, sha256, content, original_name, purpose) -> str:
        self._seq += 1
        oid = FILE_OID if self._seq == 1 else f"{FILE_OID[:-2]}{self._seq:02d}"
        row = {
            "_id": oid,
            "owner_oid": owner_oid,
            "kind": kind,
            "parent_oid": parent_oid,
            "mime": mime,
            "size_bytes": size_bytes,
            "width": width,
            "height": height,
            "sha256": sha256,
            "original_name": original_name,
            "purpose": purpose,
            "status": "stored",
            "ocr_status": "pending",
            "created_at": None,
            "_content": content,
        }
        self.created.append(row)
        self.rows[oid] = row
        return oid

    async def get_meta(self, oid: str):
        row = self.rows.get(oid)
        return {k: v for k, v in row.items() if k != "_content"} if row else None

    async def get_content(self, oid: str):
        row = self.rows.get(oid)
        return row.get("_content") if row else None

    async def set_entity(self, oid, entity_type, entity_oid) -> None:
        return None

    async def add_event(self, *args) -> str:
        self.events.append(args)
        return "64b7f0c2e1a3b4c5d6e7bfff"


def _client(user: dict) -> TestClient:
    app = FastAPI()
    app.include_router(attachments_router.router, prefix=PREFIX)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[optional_current_user] = lambda: user
    app.dependency_overrides[inject_log] = lambda: _FakeLog()
    return TestClient(app)


def _admin() -> dict:
    return {"_id": ADMIN_OID, "id": ADMIN_OID, "per": ["admin"]}


def _student() -> dict:
    return {"_id": STUDENT_OID, "id": STUDENT_OID, "per": ["student"], "class_id": None}


def _patch(monkeypatch) -> _FakeFilesRepo:
    repo = _FakeFilesRepo()
    monkeypatch.setattr(backends, "get_files_repo", lambda *a, **k: repo)
    monkeypatch.setattr(backends, "get_users_repo", lambda *a, **k: _FakeUsersRepo())
    monkeypatch.setattr(attachments_router, "ZVMSLog", _FakeLog)
    return repo


def test_mp4_upload_is_stored_as_original_without_thumb(monkeypatch) -> None:
    monkeypatch.setattr(attachment, "_quota", {})
    monkeypatch.setattr(attachment, "_quota_day", None)
    repo = _patch(monkeypatch)

    response = _client(_admin()).post(
        PREFIX,
        files={"file": ("zvp5-intro.mp4", MP4, "video/mp4")},
        data={"purpose": "notification", "original_name": "zvp5-intro.mp4"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == 201
    data = body["data"]
    assert data["_id"] == FILE_OID
    assert data["mime"] == "video/mp4"
    assert data["size_bytes"] == len(MP4)
    assert data["width"] is None and data["height"] is None
    assert data["sha256"] == hashlib.sha256(MP4).hexdigest()
    assert data["thumb_oid"] is None
    assert [row["kind"] for row in repo.created] == ["original"]
    assert repo.rows[FILE_OID]["_content"] == MP4


def test_webm_is_recognized_by_magic(monkeypatch) -> None:
    monkeypatch.setattr(attachment, "_quota", {})
    monkeypatch.setattr(attachment, "_quota_day", None)
    _patch(monkeypatch)

    response = _client(_admin()).post(
        PREFIX,
        files={"file": ("clip.webm", WEBM, "video/webm")},
        data={"purpose": "notification"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"]["mime"] == "video/webm"


def test_image_container_brand_does_not_get_treated_as_video(monkeypatch) -> None:
    monkeypatch.setattr(attachment, "_quota", {})
    monkeypatch.setattr(attachment, "_quota_day", None)
    repo = _patch(monkeypatch)
    heic_like = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 32

    response = _client(_admin()).post(
        PREFIX,
        files={"file": ("photo.heic", heic_like, "image/heic")},
        data={"purpose": "notification"},
    )

    assert response.status_code == 422, response.text
    assert repo.created == []


def test_notification_video_is_readable_and_signable_by_any_logged_in_user(monkeypatch) -> None:
    repo = _patch(monkeypatch)
    repo.rows[FILE_OID] = {
        "_id": FILE_OID,
        "owner_oid": ADMIN_OID,
        "kind": "original",
        "mime": "video/mp4",
        "size_bytes": len(MP4),
        "sha256": "c" * 64,
        "original_name": "promo.mp4",
        "purpose": "notification",
        "status": "stored",
        "ocr_status": "pending",
        "created_at": None,
        "_content": MP4,
    }
    client = _client(_student())

    meta = client.get(f"{PREFIX}/{FILE_OID}/meta")
    assert meta.status_code == 200, meta.text
    assert meta.json()["data"]["mime"] == "video/mp4"

    link = client.post(f"{PREFIX}/{FILE_OID}/link")
    assert link.status_code == 200, link.text
    url = link.json()["data"]["url"]
    assert url.startswith(f"/api/attachments/{FILE_OID}?")
    assert "sig=" in url


def test_regular_attachment_is_still_not_linkable_by_stranger(monkeypatch) -> None:
    repo = _patch(monkeypatch)
    repo.rows[FILE_OID] = {
        "_id": FILE_OID,
        "owner_oid": ADMIN_OID,
        "kind": "original",
        "mime": "video/mp4",
        "size_bytes": len(MP4),
        "sha256": "c" * 64,
        "original_name": "private.mp4",
        "purpose": "volunteer_order",
        "status": "stored",
        "ocr_status": "pending",
        "created_at": None,
        "_content": MP4,
    }

    response = _client(_student()).post(f"{PREFIX}/{FILE_OID}/link")
    assert response.status_code == 403, response.text


def test_byte_range_serving_and_invalid_range(monkeypatch) -> None:
    _patch(monkeypatch)
    payload = b"0123456789"
    repo = backends.get_files_repo()
    repo.rows[FILE_OID] = {
        "_id": FILE_OID,
        "owner_oid": ADMIN_OID,
        "kind": "original",
        "mime": "video/mp4",
        "size_bytes": len(payload),
        "sha256": "c" * 64,
        "original_name": "promo.mp4",
        "purpose": "notification",
        "status": "stored",
        "ocr_status": "pending",
        "created_at": None,
        "_content": payload,
    }
    client = _client(_student())

    partial = client.get(f"{PREFIX}/{FILE_OID}", headers={"Range": "bytes=2-5"})
    assert partial.status_code == 206, partial.text
    assert partial.content == b"2345"
    assert partial.headers["content-range"] == "bytes 2-5/10"
    assert partial.headers["accept-ranges"] == "bytes"
    assert partial.headers["content-type"].startswith("video/mp4")

    suffix = client.get(f"{PREFIX}/{FILE_OID}", headers={"Range": "bytes=-3"})
    assert suffix.status_code == 206
    assert suffix.content == b"789"

    invalid = client.get(f"{PREFIX}/{FILE_OID}", headers={"Range": "bytes=99-"})
    assert invalid.status_code == 416
    assert invalid.headers["content-range"] == "bytes */10"
