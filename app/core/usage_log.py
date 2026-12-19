"""持久化图片 API 操作日志及按本地日期范围汇总。"""

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterator, Mapping
from urllib.parse import urlsplit


OPERATION_LABELS = {
    "text_to_image": "文生图",
    "image_edit": "图片编辑",
    "local_retouch": "局部修图",
}


def _decimal_text(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if len(str(value)) > 128:
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not number.is_finite() or len(str(value)) > 128:
        return None
    return format(number, "f")


def _safe_text(value: Any, limit: int = 160) -> str | None:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return None
    text = str(value).strip()
    return text[:limit] or None


def _safe_usage_value(value: Any) -> Any:
    if isinstance(value, str):
        return value[:160]
    if isinstance(value, bool) or value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if Decimal(str(value)).is_finite() else None
    return None


def extract_response_usage(payload: Any, headers: Mapping[str, Any], status_code: int | None) -> dict:
    """提取可安全记录的响应元数据；不把 token usage 推断为费用或额度消耗。"""
    response = payload if isinstance(payload, dict) else {}
    usage = response.get("usage")
    if not isinstance(usage, dict):
        usage = {}

    normalized_headers = {str(key).lower(): value for key, value in headers.items()}
    request_id = next(
        (
            _safe_text(normalized_headers.get(key))
            for key in ("x-request-id", "request-id", "openai-request-id")
            if _safe_text(normalized_headers.get(key))
        ),
        None,
    )
    if request_id is None:
        # OpenAI-compatible `id` is commonly a completion ID, not an HTTP request ID.
        request_id = _safe_text(response.get("request_id"))

    def first_value(sources: tuple[dict, ...], keys: tuple[str, ...]) -> Any:
        for source in sources:
            for key in keys:
                if key in source and source[key] is not None:
                    return source[key]
        return None

    sources = (usage, response)
    quota_value = _decimal_text(first_value(
        sources, ("actual_quota_consumed", "quota_consumed", "consumed_quota")
    ))
    quota_unit = _safe_text(first_value(sources, ("quota_unit", "consumption_unit")), 48)
    # A generic `currency` field may describe account balance or another value;
    # only associate explicitly named quota currency with quota consumption.
    quota_currency = _safe_text(first_value(sources, ("quota_currency",)), 12)
    if quota_value is None or quota_unit is None:
        quota_value = None
        quota_unit = None
        quota_currency = None

    cost_value = _decimal_text(first_value(sources, ("actual_cost", "cost_actual")))
    # Do not infer the currency of a cost from a generic response currency.
    cost_currency = _safe_text(first_value(sources, ("actual_cost_currency",)), 12)
    if cost_value is None or cost_currency is None:
        cost_value = None
        cost_currency = None

    cost_cny = _decimal_text(first_value(sources, ("actual_cost_cny", "actual_fee_cny")))
    if cost_cny is None and cost_value is not None and cost_currency and cost_currency.upper() == "CNY":
        cost_cny = cost_value

    safe_usage = {
        key: usage[key]
        for key in (
            "prompt_tokens", "completion_tokens", "total_tokens", "input_tokens",
            "output_tokens", "actual_quota_consumed", "quota_consumed", "consumed_quota",
            "quota_unit", "consumption_unit", "quota_currency", "actual_cost",
            "cost_actual", "actual_cost_currency", "actual_cost_cny", "actual_fee_cny",
            "currency",
        )
        if key in usage and isinstance(usage[key], (str, int, float, bool, type(None)))
    }
    root_usage = {
        key: response[key]
        for key in (
            "actual_quota_consumed", "quota_consumed", "consumed_quota", "quota_unit",
            "consumption_unit", "quota_currency", "actual_cost", "cost_actual",
            "actual_cost_currency", "actual_cost_cny", "actual_fee_cny", "currency",
        )
        if key in response and isinstance(response[key], (str, int, float, bool, type(None)))
    }
    try:
        safe_usage = {key: _safe_usage_value(value) for key, value in safe_usage.items()}
        root_usage = {key: _safe_usage_value(value) for key, value in root_usage.items()}
        details = json.dumps(
            {"usage": safe_usage, "billing": root_usage, "http_status": status_code},
            ensure_ascii=False,
            separators=(",", ":"),
        )
    except (TypeError, ValueError):
        details = "{}"

    return {
        "request_id": request_id,
        "quota_consumed": quota_value,
        "quota_unit": quota_unit,
        "quota_currency": quota_currency,
        "actual_cost": cost_value,
        "actual_cost_currency": cost_currency,
        "actual_cost_cny": cost_cny,
        "usage_details_json": details,
        "http_status": status_code,
    }


def operation_type_for_mode(mode: str) -> str:
    if mode == "text_to_image":
        return "text_to_image"
    if mode == "inpaint":
        return "local_retouch"
    return "image_edit"


def provider_origin(base_url: str) -> str:
    """保留服务主机用于区分统计口径，不包含 API Key 或路径。"""
    try:
        parsed = urlsplit(base_url)
        host = (parsed.hostname or "").lower()
        port = parsed.port
        origin = f"{host}:{port}" if port is not None else host
        return origin[:255]
    except Exception:
        return ""


def aggregate_response_usage(events: list[dict]) -> dict:
    """同一次操作仅在所有请求都返回兼容的实际值时汇总，避免部分/跨单位误加。"""
    result = {
        "request_ids": [],
        "response_usage_json": json.dumps(events, ensure_ascii=False, separators=(",", ":")),
        "api_quota_consumed": None,
        "api_quota_unit": None,
        "api_quota_currency": None,
        "actual_cost": None,
        "actual_cost_currency": None,
        "actual_cost_cny": None,
    }
    result["request_ids"] = list(dict.fromkeys(
        event["request_id"] for event in events if event.get("request_id")
    ))
    if not events:
        return result

    quota_values = [event.get("quota_consumed") for event in events]
    quota_units = {event.get("quota_unit") for event in events}
    quota_currencies = {event.get("quota_currency") for event in events}
    if (
        all(value is not None for value in quota_values)
        and len(quota_units) == 1
        and None not in quota_units
        and len(quota_currencies) == 1
    ):
        try:
            result["api_quota_consumed"] = format(
                sum((Decimal(value) for value in quota_values), Decimal(0)), "f"
            )
            result["api_quota_unit"] = next(iter(quota_units))
            result["api_quota_currency"] = next(iter(quota_currencies))
        except (InvalidOperation, TypeError):
            pass

    costs = [event.get("actual_cost") for event in events]
    currencies = {event.get("actual_cost_currency") for event in events}
    if all(value is not None for value in costs) and len(currencies) == 1 and None not in currencies:
        try:
            result["actual_cost"] = format(
                sum((Decimal(value) for value in costs), Decimal(0)), "f"
            )
            result["actual_cost_currency"] = next(iter(currencies))
        except (InvalidOperation, TypeError):
            pass

    cny_costs = [event.get("actual_cost_cny") for event in events]
    if all(value is not None for value in cny_costs):
        try:
            result["actual_cost_cny"] = format(
                sum((Decimal(value) for value in cny_costs), Decimal(0)), "f"
            )
        except (InvalidOperation, TypeError):
            pass
    return result


class UsageLogStore:
    """SQLite 操作日志。每条用户操作使用 UUID 主键保证写入幂等。"""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS usage_operations (
                    operation_id TEXT PRIMARY KEY,
                    completed_at_utc TEXT NOT NULL,
                    operation_type TEXT NOT NULL,
                    image_count INTEGER,
                    succeeded INTEGER NOT NULL CHECK (succeeded IN (0, 1)),
                    provider_origin TEXT NOT NULL DEFAULT '',
                    api_quota_consumed TEXT,
                    api_quota_unit TEXT,
                    api_quota_currency TEXT,
                    actual_cost TEXT,
                    actual_cost_currency TEXT,
                    actual_cost_cny TEXT,
                    duration_seconds REAL,
                    estimated_cost_cny TEXT,
                    request_ids_json TEXT NOT NULL DEFAULT '[]',
                    response_usage_json TEXT NOT NULL DEFAULT '[]'
                )
                """
            )
            existing_columns = {row["name"] for row in connection.execute("PRAGMA table_info(usage_operations)")}
            for name, declaration in (("duration_seconds", "REAL"), ("estimated_cost_cny", "TEXT")):
                if name not in existing_columns:
                    connection.execute(f"ALTER TABLE usage_operations ADD COLUMN {name} {declaration}")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_usage_completed_at "
                "ON usage_operations(completed_at_utc)"
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def record_operation(self, record: dict) -> bool:
        """新增一条操作；相同 operation_id 重复提交时忽略。"""
        with self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO usage_operations (
                    operation_id, completed_at_utc, operation_type, image_count,
                    succeeded, provider_origin, api_quota_consumed, api_quota_unit,
                    api_quota_currency, actual_cost, actual_cost_currency,
                    actual_cost_cny, duration_seconds, estimated_cost_cny, request_ids_json, response_usage_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["operation_id"], record["completed_at_utc"], record["operation_type"],
                    record.get("image_count"), int(bool(record["succeeded"])),
                    record.get("provider_origin", ""), record.get("api_quota_consumed"),
                    record.get("api_quota_unit"), record.get("api_quota_currency"),
                    record.get("actual_cost"), record.get("actual_cost_currency"),
                    record.get("actual_cost_cny"), record.get("duration_seconds"),
                    record.get("estimated_cost_cny"), record.get("request_ids_json", "[]"),
                    record.get("response_usage_json", "[]"),
                ),
            )
            return cursor.rowcount == 1

    @staticmethod
    def _period_bounds(period: str, selected_day: date) -> tuple[str, str]:
        local_tz = datetime.now().astimezone().tzinfo
        if period == "week":
            start_day = selected_day - timedelta(days=selected_day.weekday())
        elif period == "month":
            start_day = selected_day.replace(day=1)
        else:
            start_day = selected_day
        if period == "month":
            end_day = (start_day.replace(day=28) + timedelta(days=4)).replace(day=1)
        else:
            end_day = start_day + timedelta(days=7 if period == "week" else 1)
        start = datetime.combine(start_day, time.min, tzinfo=local_tz).astimezone(timezone.utc)
        end = datetime.combine(end_day, time.min, tzinfo=local_tz).astimezone(timezone.utc)
        return start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")

    def get_report(self, period: str, selected_day: date) -> dict:
        """返回汇总、按类型统计、异单位消耗分组及明细。"""
        if period not in {"day", "week", "month"}:
            raise ValueError("period must be day, week or month")
        start, end = self._period_bounds(period, selected_day)
        with self._connection() as connection:
            rows = connection.execute(
                """SELECT * FROM usage_operations
                   WHERE completed_at_utc >= ? AND completed_at_utc < ?
                   ORDER BY completed_at_utc DESC""",
                (start, end),
            ).fetchall()

        by_type = {
            key: {"total": 0, "success": 0, "failure": 0, "images": 0, "images_unknown": 0}
            for key in OPERATION_LABELS
        }
        successful = failed = image_total = image_unknown = quota_unknown = cny_unknown = cost_unknown = 0
        quota_groups: dict[tuple[str, str, str], Decimal] = {}
        cost_groups: dict[tuple[str, str], Decimal] = {}
        cny_groups: dict[str, Decimal] = {}
        for row in rows:
            operation_type = row["operation_type"]
            if operation_type not in by_type:
                operation_type = "image_edit"
            group = by_type[operation_type]
            group["total"] += 1
            if row["succeeded"]:
                successful += 1
                group["success"] += 1
            else:
                failed += 1
                group["failure"] += 1
            if row["image_count"] is None:
                image_unknown += 1
                group["images_unknown"] += 1
            else:
                image_total += row["image_count"]
                group["images"] += row["image_count"]
            if row["api_quota_consumed"] is None:
                quota_unknown += 1
            else:
                key = (
                    row["provider_origin"],
                    row["api_quota_unit"] or "unit unknown",
                    row["api_quota_currency"] or "currency unknown",
                )
                quota_groups[key] = quota_groups.get(key, Decimal(0)) + Decimal(row["api_quota_consumed"])
            if row["actual_cost"] is not None and row["actual_cost_currency"]:
                key = (row["provider_origin"], row["actual_cost_currency"].upper())
                cost_groups[key] = cost_groups.get(key, Decimal(0)) + Decimal(row["actual_cost"])
            elif row["actual_cost_cny"] is not None:
                key = (row["provider_origin"], "CNY")
                cost_groups[key] = cost_groups.get(key, Decimal(0)) + Decimal(row["actual_cost_cny"])
            else:
                cost_unknown += 1
            if row["actual_cost_cny"] is None:
                cny_unknown += 1
            else:
                provider = row["provider_origin"]
                cny_groups[provider] = cny_groups.get(provider, Decimal(0)) + Decimal(row["actual_cost_cny"])

        return {
            "start": start,
            "end": end,
            "total": len(rows),
            "success": successful,
            "failure": failed,
            "images": image_total,
            "images_unknown": image_unknown,
            "quota_unknown": quota_unknown,
            "cost_unknown": cost_unknown,
            "cny_unknown": cny_unknown,
            "by_type": by_type,
            "quota_groups": [
                {"provider": key[0], "unit": key[1], "currency": key[2], "value": value}
                for key, value in sorted(quota_groups.items())
            ],
            "cost_groups": [
                {"provider": key[0], "currency": key[1], "value": value}
                for key, value in sorted(cost_groups.items())
            ],
            "cny_groups": [
                {"provider": provider, "value": value} for provider, value in sorted(cny_groups.items())
            ],
            "rows": [dict(row) for row in rows],
        }
