from decimal import Decimal

from app.core.quota import USD_TO_CNY_RATE, estimate_balance_cost_cny, estimate_cny, estimate_usd


def test_quota_points_convert_to_usd_then_fixed_cny_rate():
    quota = 189_374
    conversion_info = {
        "quota_per_unit": 500_000,
        "quota_display_type": "USD",
        "usd_exchange_rate": 7.3,
    }

    assert estimate_usd(quota, conversion_info) == Decimal("0.3787")
    assert USD_TO_CNY_RATE == Decimal("6.75")
    assert estimate_cny(quota, conversion_info) == Decimal("2.56")


def test_quota_conversion_requires_server_points_per_usd_value():
    assert estimate_usd(189_374, {"usd_exchange_rate": 6.75}) is None
    assert estimate_cny(189_374, {"quota_per_unit": 0}) is None
    assert estimate_cny(189_374, None) is None


def test_balance_difference_is_an_estimate_with_sub_cent_precision():
    before = {"total_available": 189_374, "unlimited_quota": False}
    after = {"total_available": 188_374, "unlimited_quota": False}
    assert estimate_balance_cost_cny(before, after, {"quota_per_unit": 500_000}) == Decimal("0.013500")
    assert estimate_balance_cost_cny(after, before, {"quota_per_unit": 500_000}) is None
    assert estimate_balance_cost_cny(before, {"unlimited_quota": True}, {"quota_per_unit": 500_000}) is None
    assert estimate_balance_cost_cny(before, after, None) is None
