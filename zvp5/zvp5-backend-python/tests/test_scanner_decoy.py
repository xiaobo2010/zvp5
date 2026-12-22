"""未登录目录扫描诱饵：路径归一化、字典命中、canary 边界与中间件实测。

这些用例走真实的 ``main.app``，但不连 ADB：418 分支的审计写库用空日志类
使用测试桩；诱饵分支本身不写库。
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

import app_setup
import main
from services import scanner_decoy, scanner_guard
from util.cert import jwt_encode

MOZ = {"User-Agent": "Mozilla/5.0 (scanner-decoy harness)"}
DIRSEARCH = {"User-Agent": "dirsearch/0.4.3"}


class _NullLog:
    def __init__(self, **_kwargs) -> None:
        pass

    async def insert_log(self) -> None:
        return None


class _CaptureLog:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs

    async def insert_log(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _stub_audit(monkeypatch):
    scanner_guard.reset_state()
    monkeypatch.setattr(main, "ZVMSLog", _NullLog)


@pytest.fixture
def client():
    http = TestClient(main.app)
    try:
        yield http
    finally:
        http.close()


def _enable(monkeypatch, body: str = "CUSTOM\nBODY") -> None:
    monkeypatch.setattr(scanner_decoy, "_enabled", lambda: True)
    monkeypatch.setattr(scanner_decoy, "_body", lambda: body)


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------

def test_normalize_path_decodes_and_collapses() -> None:
    assert scanner_decoy.normalize_path("/%2eenv") == "/.env"
    assert scanner_decoy.normalize_path("//wp-admin///") == "/wp-admin"
    assert scanner_decoy.normalize_path("/foo/../.git/config") == "/.git/config"
    assert scanner_decoy.normalize_path("/WP-Admin?x=1#frag") == "/wp-admin"


def test_dictionary_is_not_empty() -> None:
    assert len(scanner_decoy.PATHS) > 100


def test_high_signal_paths_match() -> None:
    for path in (
        "/.env",
        "/.git/config",
        "/wp-admin/",
        "/phpmyadmin",
        "/actuator/env",
        "/server-status?auto",
        "/api/.env",
        "/api/wp-login.php",
    ):
        assert scanner_decoy.is_scanner_path(path), path


def test_public_paths_are_allowlisted() -> None:
    for path in (
        "/",
        "/assets/index-abc.js",
        "/themes.json",
        "/theme-switcher.js",
        "/api/health",
        "/api/version",
        "/api/cert",
        "/api/v1/themes/server-time",
        "/api/ai/v1/models",
        "/api/logs",
        "/api/users",
        "/api/system",
        "/themes/canary-pro/.env",
    ):
        assert not scanner_decoy.is_scanner_path(path), path


def test_body_and_switch_read_from_settings(monkeypatch) -> None:
    values = {
        "security.scanner_decoy_enabled": False,
        "security.scanner_decoy_body": "第一行\n第二行",
    }
    monkeypatch.setattr(
        scanner_decoy.settings_runtime,
        "get_sync",
        lambda key: values[key],
    )

    assert scanner_decoy._enabled() is False
    assert scanner_decoy._body() == "第一行\n第二行"


def test_honeypot_default_path_matches() -> None:
    assert scanner_decoy.is_honeypot_path("/database.db.jpg")
    assert scanner_decoy.is_honeypot_path("/database.db.jpg?download=1")
    assert not scanner_decoy.is_honeypot_path("/database.db.jpg.bak")
    assert not scanner_decoy.is_honeypot_path("/api/health")


def test_honeypot_paths_are_configurable(monkeypatch) -> None:
    values = {"security.honeypot_paths": "/db.txt\n/backup.sql"}
    monkeypatch.setattr(
        scanner_decoy.settings_runtime,
        "get_sync",
        lambda key: values[key],
    )

    assert scanner_decoy.is_honeypot_path("/db.txt")
    assert scanner_decoy.is_honeypot_path("/backup.sql")
    assert not scanner_decoy.is_honeypot_path("/database.db.jpg")


# ---------------------------------------------------------------------------
# 中间件实测
# ---------------------------------------------------------------------------

def test_default_body_is_neutral_and_switch_is_on(client) -> None:
    response = client.get("/.env", headers=DIRSEARCH)

    assert response.status_code == 200
    assert response.text == "Not Found"


def test_anonymous_scanner_gets_200_and_editable_body(monkeypatch, client) -> None:
    _enable(monkeypatch)

    response = client.get("/.env", headers=DIRSEARCH)

    assert response.status_code == 200
    assert response.text == "CUSTOM\nBODY"
    assert response.headers["content-type"].startswith("text/plain")
    assert response.headers["cache-control"] == "no-store"


def test_api_prefixed_scanner_path_matches(monkeypatch, client) -> None:
    _enable(monkeypatch, "api decoy")

    response = client.get("/api/.env", headers=DIRSEARCH)

    assert response.status_code == 200
    assert response.text == "api decoy"


def test_old_shield_path_pattern_is_converted_to_decoy(monkeypatch, client) -> None:
    """``SEC_PATTERN`` 命中但字典没有的路径，也走诱饵而不是 418。"""
    _enable(monkeypatch, "pattern decoy")

    response = client.get("/api/system/legacy.sql", headers=MOZ)

    assert response.status_code == 200
    assert response.text == "pattern decoy"


def test_decoy_hit_is_written_to_security_log(monkeypatch, client) -> None:
    _enable(monkeypatch, "logged decoy")
    captured: list[_CaptureLog] = []
    monkeypatch.setattr(app_setup, "_spawn_security_audit", captured.append)
    monkeypatch.setattr(main, "ZVMSLog", _CaptureLog)

    response = client.get(
        "/.env?probe=1",
        headers={**DIRSEARCH, "Referer": "https://zvp.example/"},
    )

    assert response.status_code == 200
    assert len(captured) == 1
    log = captured[0].kwargs
    payload = json.loads(log["data"])
    assert payload["reason"] == "scanner_decoy"
    assert payload["path"] == "/.env"
    assert payload["query"] == "probe=1"
    assert payload["method"] == "GET"
    assert payload["referer"] == "https://zvp.example/"
    assert "authorization" not in {key.lower() for key in payload["headers"]}
    assert "dirsearch/0.4.3" in payload["headers"].values()
    assert log["type"] == "security_alert"
    assert log["level"] == "warning"
    assert log["client_ip"]
    assert log["user_agent"] == "dirsearch/0.4.3"


def test_honeypot_hit_is_logged_even_with_decoy_disabled(monkeypatch, client) -> None:
    """钓鱼文件独立于扫描器诱饵开关；登录用户下载也要记。"""
    monkeypatch.setattr(scanner_decoy, "_enabled", lambda: False)
    captured: list[_CaptureLog] = []
    monkeypatch.setattr(app_setup, "_spawn_security_audit", captured.append)
    monkeypatch.setattr(main, "ZVMSLog", _CaptureLog)
    token = jwt_encode("0" * 24, [], ["student"], type="long")

    response = client.get(
        "/database.db.jpg?download=1",
        headers={**MOZ, "Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert len(captured) == 1
    log = captured[0].kwargs
    payload = json.loads(log["data"])
    assert payload["reason"] == "honeypot"
    assert payload["match"] == "/database.db.jpg"
    assert payload["path"] == "/database.db.jpg"
    assert payload["query"] == "download=1"
    assert log["type"] == "security_alert"
    assert log["user_agent"].startswith("Mozilla/5.0")


def test_honeypot_path_can_be_changed_in_settings(monkeypatch, client) -> None:
    def fake_get_sync(key: str):
        return {
            "security.honeypot_paths": "/db.txt",
            "security.scanner_decoy_body": "fake db",
        }.get(key, "Not Found")

    monkeypatch.setattr(scanner_decoy.settings_runtime, "get_sync", fake_get_sync)
    captured: list[_CaptureLog] = []
    monkeypatch.setattr(app_setup, "_spawn_security_audit", captured.append)
    monkeypatch.setattr(main, "ZVMSLog", _CaptureLog)

    response = client.get("/db.txt")

    assert response.status_code == 200
    assert response.text == "fake db"
    assert len(captured) == 1
    payload = json.loads(captured[0].kwargs["data"])
    assert payload["reason"] == "honeypot"
    assert payload["path"] == "/db.txt"


def test_pro_referer_is_not_decoyed(monkeypatch, client) -> None:
    _enable(monkeypatch)

    response = client.get(
        "/.env",
        headers={**MOZ, "Referer": "https://zvp.example/themes/canary-pro/"},
    )

    assert response.status_code == 418


def test_themes_path_is_not_decoyed(monkeypatch, client) -> None:
    _enable(monkeypatch)

    response = client.get("/themes/canary-pro/.env", headers=MOZ)

    assert response.status_code == 418


def test_authenticated_user_is_not_decoyed(monkeypatch, client) -> None:
    _enable(monkeypatch)
    token = jwt_encode("0" * 24, [], ["student"], type="long")

    response = client.get(
        "/.env",
        headers={**MOZ, "Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 418


def test_post_is_not_decoyed(monkeypatch, client) -> None:
    _enable(monkeypatch)

    response = client.post("/wp-admin", headers=MOZ)

    assert response.status_code == 404


def test_disabled_switch_restores_old_behaviour(monkeypatch, client) -> None:
    monkeypatch.setattr(scanner_decoy, "_enabled", lambda: False)
    monkeypatch.setattr(scanner_decoy, "_body", lambda: "unused")

    response = client.get("/.env", headers=MOZ)

    assert response.status_code == 418


def test_repeated_hits_are_deduplicated_and_auto_ban_is_reported(
    monkeypatch, client
) -> None:
    _enable(monkeypatch, "dedupe")
    captured: list[_CaptureLog] = []
    bans: list[tuple[str, str]] = []
    monkeypatch.setattr(app_setup, "_spawn_security_audit", captured.append)
    monkeypatch.setattr(main, "ZVMSLog", _CaptureLog)
    monkeypatch.setattr(
        scanner_guard,
        "schedule_auto_ban",
        lambda ip, reason: bans.append((ip, reason)) or "queued",
    )
    headers = {**DIRSEARCH, "X-Real-IP": "203.0.113.7"}

    first = client.get("/.env", headers=headers)
    second = client.get("/.git/config", headers=headers)

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(captured) == 1
    assert len(bans) == 1
    assert bans[0][0] == "203.0.113.7"
    payload = json.loads(captured[0].kwargs["data"])
    assert payload["reason"] == "scanner_decoy"
    assert payload["auto_ban"] == "queued"
    assert "x-zvp-edge-auth" not in payload["headers"]


def test_loopback_hit_is_not_auto_banned(client, monkeypatch) -> None:
    monkeypatch.setattr(scanner_guard, "schedule_auto_ban", scanner_guard.schedule_auto_ban)
    assert scanner_guard.classify_ip("127.0.0.1") == ("", "skipped_loopback")
    assert scanner_guard.classify_ip("::1") == ("", "skipped_loopback")
    status = scanner_guard.schedule_auto_ban("127.0.0.1", "honeypot")
    assert status == "skipped_loopback"


def test_decoy_payload_does_not_copy_proxy_auth_headers(monkeypatch, client) -> None:
    _enable(monkeypatch, "compact")
    captured: list[_CaptureLog] = []
    monkeypatch.setattr(app_setup, "_spawn_security_audit", captured.append)
    monkeypatch.setattr(main, "ZVMSLog", _CaptureLog)

    response = client.get(
        "/.env",
        headers={
            **DIRSEARCH,
            "X-Zvp-Edge-Auth": "zvr_secret_value",
            "X-Real-IP": "203.0.113.8",
        },
    )

    assert response.status_code == 200
    payload = json.loads(captured[0].kwargs["data"])
    assert "zvr_secret_value" not in json.dumps(payload)
    assert "x-zvp-edge-auth" not in payload["headers"]
