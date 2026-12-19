"""额度点数、美元估算和人民币估算。"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

USD_TO_CNY_RATE = Decimal("6.75")


def parse_finite_decimal(value: Any) -> Decimal | None:
    """将 JSON 数值解析为有限 Decimal，拒绝 bool、NaN 和无穷值。"""
    if isinstance(value, bool) or value is None:
        return None
    if len(str(value)) > 128:
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return parsed if parsed.is_finite() and abs(parsed.adjusted()) <= 100 else None


def format_raw_quota(value: Any) -> str:
    """格式化 API 原始额度，同时不丢失非整数精度。"""
    parsed = parse_finite_decimal(value)
    if parsed is None:
        return "数据异常"
    normalized = format(parsed, "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    whole, dot, fraction = normalized.partition(".")
    sign = "-" if whole.startswith("-") else ""
    digits = whole.lstrip("-")
    grouped = f"{sign}{int(digits):,}"
    return grouped + (dot + fraction if dot else "")


def estimate_usd(raw_quota: Any, conversion_info: Any) -> Decimal | None:
    """按中转站公开的 quota_per_unit（点数/美元）估算美元额度。

    未获取有效的 quota_per_unit 时不使用默认比例，避免误报金额。
    """
    if not isinstance(conversion_info, dict):
        return None
    quota = parse_finite_decimal(raw_quota)
    quota_per_unit = parse_finite_decimal(conversion_info.get("quota_per_unit"))
    if quota is None or quota_per_unit is None:
        return None
    if quota_per_unit <= 0:
        return None
    try:
        return (quota / quota_per_unit).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
    except InvalidOperation:
        return None


def estimate_cny(raw_quota: Any, conversion_info: Any) -> Decimal | None:
    """按点数/美元比例和用户指定的 1 USD = 6.75 CNY 估算人民币。"""
    if not isinstance(conversion_info, dict):
        return None
    quota = parse_finite_decimal(raw_quota)
    quota_per_unit = parse_finite_decimal(conversion_info.get("quota_per_unit"))
    if quota is None or quota_per_unit is None or quota_per_unit <= 0:
        return None
    try:
        return (quota / quota_per_unit * USD_TO_CNY_RATE).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    except InvalidOperation:
        return None


def estimate_balance_cost_cny(before: Any, after: Any, conversion_info: Any) -> Decimal | None:
    """用同一令牌的前后余额差估算费用，保留小额费用精度。"""
    if not isinstance(before, dict) or not isinstance(after, dict) or not isinstance(conversion_info, dict):
        return None
    if before.get("unlimited_quota") is True or after.get("unlimited_quota") is True:
        return None
    before_value = before.get("total_available", before.get("remain_quota"))
    after_value = after.get("total_available", after.get("remain_quota"))
    # Some gateways return total_available as null and provide remain_quota instead.
    if before_value is None:
        before_value = before.get("remain_quota")
    if after_value is None:
        after_value = after.get("remain_quota")
    start = parse_finite_decimal(before_value)
    end = parse_finite_decimal(after_value)
    per_usd = parse_finite_decimal(conversion_info.get("quota_per_unit"))
    if start is None or end is None or per_usd is None or per_usd <= 0 or end > start:
        return None
    try:
        return ((start - end) / per_usd * USD_TO_CNY_RATE).quantize(
            Decimal("0.000001"), rounding=ROUND_HALF_UP
        )
    except InvalidOperation:
        return None
