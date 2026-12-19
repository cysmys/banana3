from datetime import date, datetime, timezone
import sqlite3

from app.core.usage_log import UsageLogStore, aggregate_response_usage, extract_response_usage


def _record(operation_id: str, **overrides):
    local_midday = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)
    record = {
        "operation_id": operation_id,
        "completed_at_utc": local_midday.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "operation_type": "text_to_image",
        "image_count": 1,
        "succeeded": True,
        "provider_origin": "api.example.test",
        "request_ids_json": "[]",
        "response_usage_json": "[]",
    }
    record.update(overrides)
    return record


def test_standard_token_usage_is_not_treated_as_quota_or_cost():
    metadata = extract_response_usage(
        {"id": "completion-1", "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}},
        {"x-request-id": "request-1"},
        200,
    )

    assert metadata["request_id"] == "request-1"
    assert metadata["quota_consumed"] is None
    assert metadata["actual_cost"] is None
    assert metadata["actual_cost_cny"] is None
    assert '"total_tokens":14' in metadata["usage_details_json"]

    completion_id_only = extract_response_usage({"id": "completion-2"}, {}, 200)
    assert completion_id_only["request_id"] is None


def test_only_explicit_actual_values_are_aggregated():
    first = extract_response_usage(
        {"usage": {"quota_consumed": "12.5", "quota_unit": "quota_points", "actual_cost_cny": "0.03"}},
        {},
        200,
    )
    second = extract_response_usage(
        {"usage": {"quota_consumed": "7.5", "quota_unit": "quota_points", "actual_cost_cny": "0.02"}},
        {},
        200,
    )
    aggregate = aggregate_response_usage([first, second])

    assert aggregate["api_quota_consumed"] == "20.0"
    assert aggregate["api_quota_unit"] == "quota_points"
    assert aggregate["actual_cost_cny"] == "0.05"


def test_explicit_zero_consumption_is_known_and_units_do_not_mix():
    zero = extract_response_usage(
        {
            "usage": {
                "quota_consumed": 0,
                "quota_unit": "credits",
                "actual_cost": 0,
                "actual_cost_currency": "USD",
            }
        },
        {},
        200,
    )
    assert zero["quota_consumed"] == "0"
    assert zero["actual_cost"] == "0"

    other_unit = extract_response_usage(
        {
            "usage": {
                "quota_consumed": "2",
                "quota_unit": "tokens",
                "actual_cost": "3",
                "actual_cost_currency": "EUR",
            }
        },
        {},
        200,
    )
    aggregate = aggregate_response_usage([zero, other_unit])
    assert aggregate["api_quota_consumed"] is None
    assert aggregate["actual_cost"] is None
    assert aggregate["actual_cost_cny"] is None


def test_sqlite_log_is_idempotent_and_unknown_failure_is_counted(tmp_path):
    store = UsageLogStore(tmp_path / "outputs" / "usage_logs.sqlite3")
    success = _record("operation-1", api_quota_consumed="100", api_quota_unit="points")
    failed = _record("operation-2", operation_type="local_retouch", succeeded=False, image_count=None)

    assert store.record_operation(success)
    assert not store.record_operation(success)
    assert store.record_operation(failed)

    for period in ("day", "week", "month"):
        report = store.get_report(period, datetime.now().date())
        assert report["total"] == 2
        assert report["success"] == 1
        assert report["failure"] == 1
        assert report["images"] == 1
        assert report["images_unknown"] == 1
        assert report["quota_unknown"] == 1
        assert report["by_type"]["local_retouch"]["failure"] == 1
        assert len(report["quota_groups"]) == 1


def test_week_and_month_bounds_cross_year_and_month_edges():
    week_start, week_end = UsageLogStore._period_bounds("week", date(2021, 1, 1))
    assert datetime.fromisoformat(week_start).astimezone().date() == date(2020, 12, 28)
    assert datetime.fromisoformat(week_end).astimezone().date() == date(2021, 1, 4)

    month_start, month_end = UsageLogStore._period_bounds("month", date(2020, 12, 31))
    assert datetime.fromisoformat(month_start).astimezone().date() == date(2020, 12, 1)
    assert datetime.fromisoformat(month_end).astimezone().date() == date(2021, 1, 1)


def test_existing_database_gains_duration_and_estimated_cost_columns(tmp_path):
    path = tmp_path / "usage.sqlite3"
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            """CREATE TABLE usage_operations (
                operation_id TEXT PRIMARY KEY, completed_at_utc TEXT NOT NULL,
                operation_type TEXT NOT NULL, image_count INTEGER, succeeded INTEGER NOT NULL,
                provider_origin TEXT NOT NULL DEFAULT '', api_quota_consumed TEXT,
                api_quota_unit TEXT, api_quota_currency TEXT, actual_cost TEXT,
                actual_cost_currency TEXT, actual_cost_cny TEXT,
                request_ids_json TEXT NOT NULL DEFAULT '[]', response_usage_json TEXT NOT NULL DEFAULT '[]'
            )"""
        )
        old = _record("old")
        connection.execute(
            "INSERT INTO usage_operations (operation_id, completed_at_utc, operation_type, succeeded) VALUES (?, ?, ?, ?)",
            (old["operation_id"], old["completed_at_utc"], old["operation_type"], 1),
        )
        connection.commit()
    finally:
        connection.close()

    store = UsageLogStore(path)
    assert store.record_operation(_record("new", duration_seconds=12.5, estimated_cost_cny="0.013500"))
    rows = {row["operation_id"]: row for row in store.get_report("day", datetime.now().date())["rows"]}
    assert rows["old"]["duration_seconds"] is None
    assert rows["new"]["duration_seconds"] == 12.5
    assert rows["new"]["estimated_cost_cny"] == "0.013500"
