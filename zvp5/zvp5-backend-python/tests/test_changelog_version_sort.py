from db.repos.oracle.changelog import _sort_entries, _version_sort_key


def test_version_sort_key_orders_multi_digit_patch_numerically() -> None:
    versions = ["v5.0.7", "v5.0.10", "v5.0.9", "v5.0.0-alpha", "v4.3.0-7"]
    assert sorted(versions, key=_version_sort_key) == [
        "v4.3.0-7",
        "v5.0.0-alpha",
        "v5.0.7",
        "v5.0.9",
        "v5.0.10",
    ]


def test_sort_entries_puts_latest_same_day_version_first() -> None:
    rows = [
        {"_id": "a", "version": "v5.0.7", "date": "2026-12-22", "items": []},
        {"_id": "b", "version": "v5.0.10", "date": "2026-12-22", "items": []},
        {"_id": "c", "version": "v5.0.9", "date": "2026-12-22", "items": []},
    ]
    assert [row["version"] for row in _sort_entries(rows)] == [
        "v5.0.10",
        "v5.0.9",
        "v5.0.7",
    ]


def test_sort_entries_keeps_newer_date_first_across_dates() -> None:
    rows = [
        {"_id": "a", "version": "v5.0.10", "date": "2026-12-21", "items": []},
        {"_id": "b", "version": "v5.0.7", "date": "2026-12-22", "items": []},
    ]
    assert [row["version"] for row in _sort_entries(rows)] == ["v5.0.7", "v5.0.10"]
