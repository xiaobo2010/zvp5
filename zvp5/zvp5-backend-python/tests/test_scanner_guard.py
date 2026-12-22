"""扫描器自动处置的状态机：告警合并窗口、IP 分类与封禁节流。"""

from __future__ import annotations

import asyncio

import pytest

from services import scanner_guard


@pytest.fixture(autouse=True)
def _reset_state():
    scanner_guard.reset_state()


def test_same_ip_and_reason_is_deduplicated_inside_window() -> None:
    assert scanner_guard.should_log_alert("203.0.113.7", "scanner_decoy", now=100.0) == (True, 0)
    assert scanner_guard.should_log_alert("203.0.113.7", "scanner_decoy", now=110.0) == (False, 0)
    assert scanner_guard.should_log_alert("203.0.113.7", "scanner_decoy", now=120.0) == (False, 0)
    # 窗口过期后的第一条日志回填上次被合并的次数
    assert scanner_guard.should_log_alert("203.0.113.7", "scanner_decoy", now=401.0) == (True, 2)
    # 不同原因 / 不同 IP 互不影响
    assert scanner_guard.should_log_alert("203.0.113.7", "honeypot", now=401.0) == (True, 0)
    assert scanner_guard.should_log_alert("203.0.113.8", "scanner_decoy", now=401.0) == (True, 0)


def test_loopback_and_non_global_ips_never_enter_ban_queue() -> None:
    assert scanner_guard.classify_ip("127.0.0.1") == ("", "skipped_loopback")
    assert scanner_guard.classify_ip("127.0.0.2") == ("", "skipped_loopback")
    assert scanner_guard.classify_ip("::1") == ("", "skipped_loopback")
    assert scanner_guard.classify_ip("10.0.0.5") == ("", "skipped_non_global")
    assert scanner_guard.classify_ip("not-an-ip") == ("", "skipped_invalid")
    assert scanner_guard.classify_ip("") == ("", "skipped_no_ip")
    assert scanner_guard.classify_ip("203.0.113.7") == ("", "skipped_non_global")
    assert scanner_guard.classify_ip("8.8.8.8") == ("8.8.8.8", "eligible")


@pytest.mark.asyncio
async def test_schedule_auto_ban_throttles_each_ip(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []

    async def fake_run(ip: str, reason: str) -> None:
        calls.append((ip, reason))

    monkeypatch.setattr(scanner_guard, "_run_auto_ban", fake_run)

    assert scanner_guard.schedule_auto_ban("8.8.8.8", "honeypot", now=100.0) == "queued"
    assert scanner_guard.schedule_auto_ban("8.8.8.8", "honeypot", now=110.0) == "throttled"
    await asyncio.sleep(0)
    assert calls == [("8.8.8.8", "honeypot")]
    assert scanner_guard.schedule_auto_ban("127.0.0.1", "honeypot") == "skipped_loopback"
