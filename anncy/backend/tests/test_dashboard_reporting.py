from datetime import date, datetime, timezone

from app.routers.dashboard import _period_bounds, _series


def test_period_bounds_for_day_week_and_month():
    assert _period_bounds("day", date(2024, 2, 29)) == (date(2024, 2, 29), date(2024, 2, 29))
    assert _period_bounds("week", date(2024, 2, 29)) == (date(2024, 2, 26), date(2024, 3, 3))
    assert _period_bounds("month", date(2024, 2, 29)) == (date(2024, 2, 1), date(2024, 2, 29))


def test_day_and_week_series_sum_active_invoice_values_by_bucket():
    invoices = [
        {"created_at": datetime(2026, 1, 12, 10, tzinfo=timezone.utc), "total": 12.345},
        {"created_at": datetime(2026, 1, 13, 11, tzinfo=timezone.utc), "total": 7.655},
        {"created_at": datetime(2026, 1, 5, 9, tzinfo=timezone.utc), "total": 3},
    ]

    daily = _series(invoices, "day", date(2026, 1, 14))
    weekly = _series(invoices, "week", date(2026, 1, 14))

    assert len(daily) == 7
    assert daily[0]["date"] == "2026-01-12"
    assert daily[0]["sales"] == 12.345
    assert daily[1]["sales"] == 7.655
    assert len(weekly) == 7
    assert weekly[-1]["date"] == "2026-01-12"
    assert weekly[-1]["sales"] == 20


def test_month_series_groups_by_month_for_twelve_months():
    invoices = [
        {"created_at": datetime(2025, 12, 2, tzinfo=timezone.utc), "total": 8},
        {"created_at": datetime(2026, 1, 5, tzinfo=timezone.utc), "total": 13},
    ]

    monthly = _series(invoices, "month", date(2026, 1, 15))

    assert len(monthly) == 12
    assert monthly[-2]["date"] == "2025-12-01"
    assert monthly[-2]["sales"] == 8
    assert monthly[-1]["date"] == "2026-01-01"
    assert monthly[-1]["sales"] == 13
