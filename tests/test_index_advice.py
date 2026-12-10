from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from app.market_schedule import AShareMarketSchedule
from features.index_advice import index_advice


def fixture():
    rows = []
    day = datetime(2026, 9, 1)
    while day <= datetime(2026, 10, 27):
        if day.weekday() < 5:
            rows.append({"date": day.date().isoformat(), "open": 100, "high": 110,
                         "low": 90, "close": 100})
        day += timedelta(days=1)
    rows[-1].update(close=105, high=120, low=89)
    row = {"code": "sz399006", "quality": "fresh", "date": "2026-10-27", "close": 105,
           "source": "fixture", "k": 55, "d": 45, "phase_bars": rows,
           "technical": {"quality": "fresh", "latest": {
               "date": "2026-10-27", "rsi14": 55, "trend": "up", "trend_label": "上行趋势",
               "event": None, "event_label": "无候选事件", "wyckoff_quality": "available"}}}
    breadth = {"date": "2026-10-27", "quality": "fresh", "trin": {
        "date": "2026-10-27", "groups": {"chinext": {"trin": .6, "advances": 800, "declines": 500}}}}
    return row, breadth


def advice(row, breadth, now=datetime(2026, 10, 27, 16)):
    return index_advice(row, breadth, now, AShareMarketSchedule())


def test_conditional_entry_levels_exclude_current_extremes_and_do_not_mutate():
    row, breadth = fixture()
    original = deepcopy(row)
    result = advice(row, breadth)
    assert "小仓试仓" in result["action"]
    assert result["levels"]["support"] == 90
    assert result["levels"]["resistance"] == 110
    assert result["levels"]["confirmation"] == 101
    assert result["next_refresh_at"].startswith("2026-10-27T16:30")
    assert row == original


@pytest.mark.parametrize("case", ["declines", "downtrend", "missing_volume", "missing_breadth", "stale_breadth", "overbought"])
def test_low_trin_alone_never_enables_entry(case):
    row, breadth = fixture()
    if case == "declines":
        breadth["trin"]["groups"]["chinext"].update(advances=108, declines=1300)
    elif case == "downtrend":
        row["technical"]["latest"]["trend"] = "down"
    elif case == "missing_volume":
        row["technical"]["latest"]["wyckoff_quality"] = "unavailable"
    elif case == "missing_breadth":
        breadth = {}
    elif case == "stale_breadth":
        breadth["quality"] = "partial"
    else:
        row["technical"]["latest"]["rsi14"] = 80
    assert "小仓试仓" not in advice(row, breadth)["action"]
    if case == "overbought":
        assert "减仓" not in advice(row, breadth)["action"]


def test_breakdown_and_wyckoff_weakness_prioritize_risk():
    row, breadth = fixture()
    row["close"] = 85
    assert "减仓" in advice(row, breadth)["action"]
    row["close"] = 105
    row["technical"]["latest"]["event"] = "ut"
    assert "减仓" in advice(row, breadth)["action"]


def test_unavailable_daily_or_missing_ohlc_hides_trade_levels():
    row, breadth = fixture()
    for quality in ["stale", "cached", "unavailable"]:
        row["quality"] = quality
        assert advice(row, breadth)["levels"] is None
    row["quality"] = "fresh"
    del row["phase_bars"][-2]["low"]
    assert advice(row, breadth)["levels"] is None


def test_intraday_requires_recent_today_price_and_breadth():
    row, breadth = fixture()
    now = datetime(2026, 10, 28, 10)
    assert advice(row, breadth, now)["levels"] is None
    row["daily_provisional"] = {"quality": "provisional", "date": "2026-10-28",
                                "close": 106, "fetched_at": "2026-10-28T09:50:00+08:00"}
    result = advice(row, breadth, now)
    assert result["quality"] == "provisional"
    assert result["price"] == 106
    assert result["daily_date"] == "2026-10-27"
    assert "小仓试仓" not in result["action"]
    breadth.update(date="2026-10-28", quality="provisional", quote_time_min="2026-10-28T09:45:00+08:00")
    breadth["trin"]["date"] = "2026-10-28"
    assert "小仓试仓" in advice(row, breadth, now)["action"]
    row["daily_provisional"]["fetched_at"] = "2026-10-28T09:00:00+08:00"
    assert advice(row, breadth, now)["levels"] is None
    row["daily_provisional"]["fetched_at"] = "2026-10-28T10:10:00+08:00"
    assert advice(row, breadth, now)["levels"] is None


def test_trading_day_rollover_invalidates_old_close_and_csi_proxy_is_explicit():
    row, breadth = fixture()
    assert advice(row, breadth, datetime(2026, 10, 28, 16))["levels"] is None
    row["code"] = "sh000300"
    breadth["trin"]["groups"]["total"] = breadth["trin"]["groups"].pop("chinext")
    assert "并非300只成分股" in "".join(advice(row, breadth)["reasons"])


def test_live_kdj_and_quote_time_drive_advice_without_mixing_hourly_signal():
    row, breadth = fixture()
    now = datetime(2026, 10, 28, 10)
    breadth.update(date="2026-10-28", quality="provisional", quote_time_min="2026-10-28T09:50:00+08:00")
    breadth["trin"]["date"] = "2026-10-28"
    row["daily_provisional"] = {"quality": "provisional", "date": "2026-10-28",
        "close": 106, "k": 20, "d": 30, "source": "tencent_index_60m_daily_estimate",
        "fetched_at": "2026-10-28T09:55:00+08:00", "quote_time": "2026-10-28T09:50:00+08:00"}
    row["intraday"] = {"k": 90, "d": 80}
    result = advice(row, breadth, now)
    assert "小仓试仓" not in result["action"]
    assert "日线预估K/D 20.00/30.00" in result["reasons"][0]
    assert result["price_at"] == row["daily_provisional"]["quote_time"]
    row["daily_provisional"].update(k=40)
    assert "小仓试仓" in advice(row, breadth, now)["action"]
    row["daily_provisional"]["quote_time"] = "2026-10-28T09:00:00+08:00"
    assert advice(row, breadth, now)["levels"] is None


def test_morning_estimate_remains_valid_during_lunch_break():
    row, breadth = fixture()
    row["daily_provisional"] = {"quality": "provisional", "date": "2026-10-28",
        "close": 106, "k": 40, "d": 30, "source": "intraday",
        "fetched_at": "2026-10-28T12:00:00+08:00", "quote_time": "2026-10-28T11:30:00+08:00"}
    breadth.update(date="2026-10-28", quality="provisional", quote_time_min="2026-10-28T09:50:00+08:00")
    breadth["trin"]["date"] = "2026-10-28"
    result = advice(row, breadth, datetime(2026, 10, 28, 12, 30))
    assert result["quality"] == "provisional"
    assert result["price"] == 106
