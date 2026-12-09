from types import SimpleNamespace
from datetime import datetime

import pytest
from sqlalchemy.sql import visitors
from sqlalchemy.sql.elements import BindParameter

from db.repos.oracle import app_logs as app_logs_module
from db.repos.oracle.app_logs import OracleAppLogsRepo
from typings import log
from misc.apply_ddl import split_statements


def test_default_timestamp_is_evaluated_per_log(monkeypatch):
    times = iter([datetime(2026, 10, 17, 1), datetime(2026, 10, 17, 2)])
    monkeypatch.setattr(log, "datetime", SimpleNamespace(now=lambda: next(times)))
    assert log.ZVMSLog().timestamp != log.ZVMSLog().timestamp


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        ("activity_create", "info"),
        ("attachment_view", "info"),
        ("attachment_status", "info"),
        ("attachment_verify", "info"),
        ("system_db_read", "info"),
        ("system_db_query", "info"),
        ("ai_prompt_access", "info"),
        ("login_fail", "warning"),
        ("ai_safety_guard_error", "error"),
    ],
)
def test_event_type_supplies_default_severity(event, expected):
    entry = log.ZVMSLog(type=event)
    assert entry.effective_level() == expected


def test_explicit_severity_is_preserved_and_historical_migration_is_rerunnable():
    assert log.ZVMSLog(type="activity_create", level="error").effective_level() == "error"
    migration = (
        __import__("pathlib").Path(__file__).parents[1]
        / "db/oracle/ddl/V056__classify_app_log_levels.sql"
    ).read_text(encoding="utf-8")
    statements = split_statements(migration)
    assert len(statements) == 4
    code_lines = [
        next(
            line.strip().upper()
            for line in statement.splitlines()
            if line.strip() and not line.strip().startswith("--")
        )
        for statement in statements
    ]
    assert [line.split(maxsplit=1)[0] for line in code_lines] == [
        "UPDATE",
        "UPDATE",
        "UPDATE",
        "COMMIT",
    ]


def test_safety_guard_error_migration_corrects_previously_mislabeled_rows():
    migration = (
        __import__("pathlib").Path(__file__).parents[1]
        / "db/oracle/ddl/V057__correct_safety_guard_error_level.sql"
    ).read_text(encoding="utf-8").lower()

    assert "set log_level = 'error'" in migration
    assert "where ltype = 'ai_safety_guard_error'" in migration
    assert "log_level <> 'error'" in migration
    assert "set data" not in migration


def test_audit_event_migration_promotes_debug_rows_to_info_and_keeps_alerts():
    migration = (
        __import__("pathlib").Path(__file__).parents[1]
        / "db/oracle/ddl/V058__classify_audit_reads_as_info.sql"
    ).read_text(encoding="utf-8").lower()
    statements = split_statements(migration)

    assert len(statements) == 2
    assert "set log_level = 'info'" in migration
    assert "log_level is null or log_level in ('debug', 'info')" in migration
    for event in (
        "attachment_view",
        "attachment_status",
        "attachment_verify",
        "system_db_read",
        "system_db_query",
        "ai_prompt_access",
    ):
        assert f"'{event}'" in migration
    assert "log_level = 'warning'" not in migration
    assert "log_level = 'error'" not in migration


@pytest.mark.asyncio
async def test_unicode_audit_data_is_split_without_loss_and_headers_fit_columns():
    rows = []

    async def execute(statement):
        rows.append(statement.compile().params)

    session = SimpleNamespace(execute=execute)
    text = "用户批量修改记录🙂" * 500
    await OracleAppLogsRepo(session).insert("x" * 600, "actor", text, 1.0, "change", "info", "9" * 100)
    assert "".join(row["data"] for row in rows) == text
    assert all(len(row["data"].encode()) <= 2000 for row in rows)
    assert all(len(row["url"].encode()) <= 512 and len(row["xuehai_id"]) <= 32 for row in rows)


# ---------------------------------------------------------------------------
# 保留期清理的豁免名单
# ---------------------------------------------------------------------------


def _purge_predicate_literals(cutoff: datetime) -> set[str]:
    """保留期谓词里出现的字符串字面量（即 ``ltype NOT IN (...)`` 的名单）。"""
    values: set[str] = set()
    for condition in app_logs_module._expired_conds(cutoff):
        for element in visitors.iterate(condition):
            if not isinstance(element, BindParameter):
                continue
            value = element.value
            if isinstance(value, (tuple, list, set)):
                values.update(item for item in value if isinstance(item, str))
            elif isinstance(value, str):
                values.add(value)
    return values


def test_ssh_command_logs_are_never_purged() -> None:
    """SSH 命令全文是 root 级操作的追责证据，必须落在清理谓词之外。

    它写的是 ``level="info"``（``routers/system_ssh_router.py``），唯一挡在
    保留期前面就是 ``PROTECTED_LTYPES``。
    """
    protected = _purge_predicate_literals(datetime(2026, 10, 17, 0, 0, 0))

    assert "system_ssh_command" in protected
    # 反证：普通登录日志可以被清理，说明取到的是真实谓词而不是空集合。
    assert "user_login" not in protected
