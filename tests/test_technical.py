from copy import deepcopy
from datetime import date, datetime, timedelta
import json

import pytest

from app.market_schedule import AShareMarketSchedule
from features.index_regime import compact_context, index_state
from features.technical import attach_technical, bars_with_volume, technical_history


def series(closes, start=date(2026, 1, 1), volume=100):
    return [{"date": (start + timedelta(days=i)).isoformat(), "open": c,
             "high": c + 1, "low": c - 1, "close": c, "volume": volume}
            for i, c in enumerate(closes)]


def box():
    # Repeated upper/lower tests, 40-session range 90..110, average span 2.
    return series([91, 95, 100, 105, 109, 105, 100, 95] * 5)


def append_bar(rows, **kwargs):
    day = date.fromisoformat(rows[-1]["date"]) + timedelta(days=1)
    rows.append({"date": day.isoformat(), "open": 100, "high": 101,
                 "low": 99, "close": 100, "volume": 100, **kwargs})
    return rows


def test_wilder_rsi_reference_values_and_warmup():
    # Published Wilder example: first RSI 70.464135, following RSI 66.249619.
    closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42,
              45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28, 46.00]
    history = technical_history(series(closes))
    assert all(r["rsi14"] is None for r in history[:14])
    assert history[14]["rsi14"] == pytest.approx(70.464135, abs=1e-6)
    assert history[15]["rsi14"] == pytest.approx(66.249619, abs=1e-6)


@pytest.mark.parametrize("closes,expected", [([100] * 30, 50), (range(100, 130), 100), (range(130, 100, -1), 0)])
def test_rsi_flat_one_sided_and_no_nan(closes, expected):
    history = technical_history(series(closes))
    assert history[-1]["rsi14"] == expected
    json.dumps(history, allow_nan=False)


@pytest.mark.parametrize("values,trend,phrase", [
    (range(100, 180), "up", "超买不单独作为卖出依据"),
    (range(180, 100, -1), "down", "不直接认定买点"),
])
def test_summary_interprets_oscillators_in_trend_context(values, trend, phrase):
    raw = series(values)
    row = attach_technical({**index_state(raw), "quality": "fresh"}, raw, raw[-1]["date"])
    assert row["technical"]["latest"]["trend"] == trend
    assert phrase in "".join(row["technical"]["notes"])


@pytest.mark.parametrize("bar,event", [
    ({"open": 91, "low": 88, "high": 96, "close": 95, "volume": 150}, "spring"),
    ({"open": 109, "low": 104, "high": 112, "close": 105, "volume": 150}, "ut"),
    ({"open": 109, "low": 108, "high": 114, "close": 113, "volume": 180}, "sos"),
    ({"open": 91, "low": 86, "high": 92, "close": 87, "volume": 180}, "sow"),
])
def test_wyckoff_candidates_use_previous_range_and_volume(bar, event):
    history = technical_history(append_bar(box(), **bar))
    last = history[-1]
    assert last["event"] == event
    assert (last["support"], last["resistance"]) == (90, 110)
    assert last["volume_ratio"] == pytest.approx(bar["volume"] / 100)
    assert "候选" in last["event_label"]
    assert last["evidence"] and last["invalidation"]


def test_breakout_without_volume_is_not_sos():
    last = technical_history(append_bar(box(), open=109, low=108, high=114, close=113, volume=100))[-1]
    assert last["event"] is None


@pytest.mark.parametrize("missing", [None, 0, -1, float("nan"), float("inf")])
def test_invalid_volume_disables_wyckoff_not_rsi(missing):
    rows = append_bar(box(), open=91, low=88, high=96, close=95, volume=150)
    rows[-2]["volume"] = missing
    last = technical_history(rows)[-1]
    assert last["rsi14"] is not None
    assert last["wyckoff_quality"] == "unavailable"
    assert last["event"] is None and last["volume_ratio"] is None
    json.dumps(last, allow_nan=False)


@pytest.mark.parametrize("anchor,followup,event", [
    ({"open": 91, "low": 88, "high": 96, "close": 95, "volume": 150},
     {"open": 91, "low": 90, "high": 95, "close": 94, "volume": 60}, "test"),
    ({"open": 109, "low": 108, "high": 114, "close": 113, "volume": 180},
     {"open": 110, "low": 109, "high": 113, "close": 112, "volume": 60}, "lps"),
])
def test_tests_are_anchored_to_original_event_and_invalidated_by_support_loss(anchor, followup, event):
    rows = append_bar(box(), **anchor)
    anchor_date = rows[-1]["date"]
    valid = technical_history(append_bar(deepcopy(rows), **followup))[-1]
    assert valid["event"] == event
    assert valid["anchor_date"] == anchor_date
    append_bar(rows, open=89, low=86, high=90, close=88, volume=90)
    invalid = technical_history(append_bar(rows, **followup))[-1]
    assert invalid["event"] not in {"test", "lps"}


def test_future_bars_do_not_repaint_history_and_provisional_is_excluded():
    rows = append_bar(box(), open=109, low=108, high=114, close=113, volume=180)
    prefix = technical_history(rows)
    expected = rows[-1]["date"]
    append_bar(rows, open=115, low=114, high=121, close=120, volume=200)
    assert technical_history(rows)[:-1] == prefix
    row = attach_technical({"quality": "fresh"}, rows, expected)
    assert row["technical"]["history"] == prefix


def test_close_only_legacy_snapshots_do_not_invent_ohlc_or_volume():
    raw = [{"date": r["date"], "close": r["close"]} for r in series(range(100, 180))]
    result = attach_technical({"quality": "cached", "history": raw})["technical"]
    assert result["latest"]["rsi14"] == 100
    assert result["latest"]["open"] is None
    assert result["latest"]["volume"] is None
    assert result["latest"]["event"] is None
    assert result["partial"] and result["quality"] == "cached"


def test_cached_stale_and_invalid_data_never_get_a_current_conclusion():
    raw = series(range(100, 180))
    row = attach_technical({"quality": "fresh"}, raw, raw[-1]["date"])
    row["quality"] = "cached"
    cached = attach_technical(deepcopy(row))["technical"]
    assert "暂停" in cached["headline"]
    row["quality"] = "fresh"
    stale = attach_technical(row, expected="2026-10-23")["technical"]
    assert stale["quality"] == "stale" and "暂停" in stale["headline"]
    bad = attach_technical({"quality": "fresh", "k": 21}, [{"date": "bad", "close": 100}])
    assert bad["k"] == 21 and bad["technical"]["quality"] == "unavailable"


def test_index_provider_carries_volume_and_dashboard_can_upgrade_old_snapshot(tmp_path):
    from data.index_regime import TencentIndexRegimeProvider
    from storage.sqlite import SQLiteRepository
    from web.dashboard import DashboardService

    days = [date(2026, 6, 1) + timedelta(days=i) for i in range(145)]
    raw = [{**series([100 + i * .1])[0], "date": day.isoformat()}
           for i, day in enumerate(days) if day.weekday() < 5 and day <= date(2026, 10, 23)]

    class Provider:
        def fetch_history(self, code, **kwargs):
            return raw, "fixture_daily"

    class NoHourly:
        def fetch_history(self, *args, **kwargs):
            raise RuntimeError("no hourly fixture")

    provider = TencentIndexRegimeProvider(kline=Provider(), intraday_kline=NoHourly(),
                                        now=lambda: datetime(2026, 10, 24, 12))
    context = provider.fetch()
    assert len(context["indexes"]) == 5
    for row in context["indexes"].values():
        assert row["technical"]["latest"]["volume_ratio"] == 1
        assert row["technical"]["date"] == "2026-10-23"
        del row["technical"]  # Legacy database snapshot with phase_bars.
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    repo.save_market_context(context, "2026-10-24T12:00:00+08:00")
    service = DashboardService(tmp_path / "db.sqlite")
    result = service.market_context()
    assert all(r["technical"]["latest"]["rsi14"] == 100 for r in result["indexes"].values())


def test_stock_snapshots_do_not_duplicate_chart_histories():
    raw = series(range(100, 180))
    row = attach_technical({"quality": "fresh", "phase_bars": raw, "history": raw}, raw)
    compact = compact_context({"indexes": {"sh000001": row}})["indexes"]["sh000001"]
    assert "history" not in compact and "phase_bars" not in compact
    assert "history" not in compact["technical"] and "method" not in compact["technical"]
    assert compact["technical"]["latest"] == row["technical"]["latest"]
    assert len(row["technical"]["history"]) == 80


def test_volume_normalization_preserves_sorting_and_trading_date_cutoff():
    rows = list(reversed(series(range(100, 120))))
    result = bars_with_volume(rows, date(2026, 1, 15))
    assert result[-1]["date"] == "2026-01-15"
    assert all(r["volume"] == 100 for r in result)
