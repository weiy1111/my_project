from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.market_schedule import AShareMarketSchedule
from features.market_phase import (
    INDEX_CODES, build_cycle_kline, build_market_phase, classify, confirm_stages, index_metrics,
    sector_participation, summarize_breadth, trin_stats,
)


def daily(count=340, rising=True):
    day, rows = date(2025, 1, 1), []
    while len(rows) < count:
        if day.weekday() < 5:
            i = len(rows)
            rows.append({"date": day.isoformat(), "close": 100 + i if rising else 500 - i,
                         "volume": 1000 + i})
        day += timedelta(days=1)
    return rows


def context(rows):
    return {"indexes": {code: {"code": code, "name": code, "quality": "fresh",
                               "date": rows[-1]["date"], "source": "fixture", "phase_bars": rows}
                        for code in INDEX_CODES}}


@pytest.mark.parametrize("rising,score,phase", [(True, 100, "bull"), (False, 0, "bear")])
def test_trend_score_and_stages(rising, score, phase):
    bars = daily(rising=rising)
    row = index_metrics(bars, bars[-1]["date"], AShareMarketSchedule())[-1]
    assert row["score"] == score
    assert sum(c["points"] for c in row["components"]) == score
    assert row["phase"] == phase
    assert row["ma250"] == pytest.approx(sum(b["close"] for b in bars[-250:]) / 250)
    assert row["volume_ratio20"] == pytest.approx(bars[-1]["volume"] / (sum(b["volume"] for b in bars[-20:]) / 20))


def test_future_and_unfinished_bars_do_not_change_past_metrics():
    bars = daily()
    cutoff = bars[-12]["date"]
    a = index_metrics(bars[:-11], cutoff, AShareMarketSchedule())
    b = index_metrics(bars, cutoff, AShareMarketSchedule())
    assert a == b
    assert index_metrics(bars, bars[-1]["date"], AShareMarketSchedule())[:len(a)] == a


def test_weekly_filter_and_short_holiday_week():
    bars = daily()
    thursday = next(b["date"] for b in reversed(bars) if date.fromisoformat(b["date"]).weekday() == 3)
    row = index_metrics(bars, thursday, AShareMarketSchedule())[-1]
    assert row["weekly_date"] < thursday
    assert date.fromisoformat(row["weekly_date"]).weekday() == 4
    friday = date.fromisoformat(thursday) + timedelta(days=1)
    shortened = index_metrics(bars, thursday, AShareMarketSchedule({friday}))[-1]
    assert shortened["weekly_date"] == thursday


def test_insufficient_history_does_not_substitute_shorter_ma():
    bars = daily(269)
    assert index_metrics(bars, bars[-1]["date"], AShareMarketSchedule()) == []
    result = build_market_phase(context(bars), {}, {}, bars[-1]["date"], AShareMarketSchedule(), {"消费"})
    assert result["quality"] == "unavailable"
    assert result["phase"] == "unavailable"


def test_confirmation_counts_trading_days_not_polls_and_resets_after_gap():
    rows = [{"date": b["date"], "candidate": "bull"} for b in daily(8)]
    result = confirm_stages(rows, AShareMarketSchedule())
    assert [r["phase"] for r in result[:3]] == ["unavailable", "unavailable", "bull"]
    assert result[2]["since"] == rows[2]["date"]
    rows[-2]["candidate"] = rows[-1]["candidate"] = "bear"
    pending = confirm_stages(rows, AShareMarketSchedule())[-1]
    assert pending["phase"] == "bull" and pending["candidate_days"] == 2 and pending["pending"]
    gap = confirm_stages(rows[:3] + rows[4:5], AShareMarketSchedule())[-1]
    assert gap["phase"] == "unavailable" and gap["candidate_days"] == 1


@pytest.mark.parametrize("score,ret5,ret20,above,weekly,recent,expected", [
    (30, -1, -1, False, False, [80], "weakening"),
    (75, 1, 1, True, True, [], "bull"),
    (50, 1, 1, True, False, [], "repair"),
    (20, 1, 0, False, False, [], "base"),
    (20, -1, -1, False, False, [], "bear"),
    (50, -1, -1, False, False, [], "range"),
])
def test_phase_rules(score, ret5, ret20, above, weekly, recent, expected):
    assert classify(dict(score=score, ret5=ret5, ret20=ret20, above_ma60=above,
                         below_ma60=not above, weekly_bull=weekly), recent) == expected


@pytest.mark.parametrize("quality", ["cached", "stale", "unavailable"])
def test_one_failed_index_disables_current_composite_but_keeps_details(quality):
    bars = daily()
    payload = context(bars)
    payload["indexes"][INDEX_CODES[0]]["quality"] = quality
    result = build_market_phase(payload, {}, {}, bars[-1]["date"], AShareMarketSchedule(), {"消费"})
    assert result["phase"] == "unavailable"
    assert result["indexes"][1]["phase"] == "bull"
    assert result["history"]


def test_expired_snapshot_is_not_current_even_if_stored_as_fresh():
    bars = daily()
    next_day = date.fromisoformat(bars[-1]["date"]) + timedelta(days=3)
    result = build_market_phase(context(bars), {}, {}, next_day.isoformat(), AShareMarketSchedule(), set())
    assert result["phase"] == "unavailable"
    assert all(r["quality"] == "stale" for r in result["indexes"])


def test_sector_groups_are_equal_weight_and_exclude_unusable_data():
    day = "2026-10-23"
    def etf(sector, close, quality="fresh"):
        return {"sector": sector, "quality": quality, "history": [{"date": day, "close": close, "ma60": 10}]}
    payload = {"etfs": [etf("消费", 11), etf("消费", 11), etf("军工", 9),
                         etf("农业", 15, "cached"), etf("大盘宽基", 12)]}
    result = sector_participation(payload, day, {"消费", "军工", "农业"})
    assert result["above_ma60_pct"] == 50
    assert result["available"] == 2
    assert result["quality"] == "partial"
    assert sector_participation(payload, "2026-10-22", {"消费"})["above_ma60_pct"] is None


def test_divergence_uses_deterioration_in_same_sector_set():
    bars = daily()
    payload = context(bars)
    sector_history = [{"date": b["date"], "close": 11 if i < len(bars)-5 else 9, "ma60": 10}
                      for i, b in enumerate(bars)]
    etfs = {"etfs": [{"sector": "消费", "quality": "fresh", "history": sector_history}]}
    result = build_market_phase(payload, etfs, {}, bars[-1]["date"], AShareMarketSchedule(), {"消费"})
    assert result["phase"] == "divergence"
    assert result["sectors"]["above_ma60_change20"] == -100
    etfs["etfs"][0]["quality"] = "cached"
    result = build_market_phase(payload, etfs, {}, bars[-1]["date"], AShareMarketSchedule(), {"消费"})
    assert result["phase"] == "bull"


def test_breadth_uses_quote_dates_and_counts_before_hot_filter():
    stamp = datetime(2026, 10, 23, 15, 0)
    def quote(code, pct, timestamp=stamp):
        return SimpleNamespace(code=code, pct_change=pct, price=10, amount=1e8,
                               stale=False, timestamp=timestamp)
    rows = [quote("600001", 3), quote("600002", -1), quote("600003", 0),
            quote("600004", 5, datetime(2026, 10, 22, 15, 0))]
    result = summarize_breadth(rows + rows[:1], 2, 3, True, AShareMarketSchedule())
    assert result["date"] == "2026-10-23"
    assert result["samples"] == 3
    assert result["advances"] == result["declines"] == result["unchanged"] == 1
    assert result["amount"] == 3e8
    assert result["quality"] == "partial"
    assert result["median_return"] == 0


def test_breadth_intraday_is_never_labeled_closed():
    rows = [SimpleNamespace(code=f"60{i:04d}", pct_change=1, price=10, amount=1e8,
                            stale=False, timestamp=datetime(2026, 10, 23, 10, 0)) for i in range(3000)]
    result = summarize_breadth(rows, 40, 40, True, AShareMarketSchedule())
    assert result["quality"] == "provisional"
    assert not result["closed"]


def test_trin_excludes_beijing_stale_suspended_and_zero_turnover():
    stamp = datetime(2026, 10, 23, 15, 0)
    def quote(code, pct, amount=100, price=10, stale=False, metadata=None, timestamp=stamp):
        return SimpleNamespace(code=code, pct_change=pct, price=price, amount=amount,
                               stale=stale, metadata=metadata or {}, timestamp=timestamp)
    rows = [quote("600001", 2, 300), quote("600002", 1, 100),
            quote("000001", -1, 100), quote("300001", -2, 100),
            quote("688001", 0, 50), quote("830001", 5, 100),
            quote("600003", 1, 0), quote("600004", -1, 100, metadata={"suspended": True}),
            quote("600005", -1, 100, stale=True)]
    result = trin_stats(rows, "2026-10-23")
    total = result["groups"]["total"]
    # 2 up, 2 down, one unchanged: (2/2)/(400/200)=0.5.
    assert total["samples"] == 5
    assert total["advances"] == 2 and total["declines"] == 2 and total["unchanged"] == 1
    assert total["trin"] == pytest.approx((2 / 2) / (400 / 200))
    assert result["excluded"] == {"beijing": 1, "suspended": 2, "invalid": 0, "stale": 1}
    assert result["groups"]["chinext"]["samples"] == 1
    assert result["groups"]["star"]["samples"] == 1


def test_breadth_carries_same_day_trin_and_market_phase_renders_it():
    stamp = datetime(2026, 10, 23, 15, 0)
    q = lambda code, pct: SimpleNamespace(code=code, pct_change=pct, price=10,
                                          amount=100, stale=False, metadata={}, timestamp=stamp)
    breadth = summarize_breadth([q("600001", 1), q("000001", -1)], 1, 1, True,
                                AShareMarketSchedule())
    assert breadth["trin"]["date"] == "2026-10-23"
    assert breadth["trin"]["groups"]["total"]["trin"] == pytest.approx(1)


def test_cycle_kline_starts_at_latest_confirmed_bull_run_and_lists_segments():
    history = []
    for i, phase in enumerate(["bear"] * 3 + ["repair"] * 2 + ["bull"] * 4 + ["divergence"] * 2 + ["weakening"]):
        close = 100 + i * 2
        history.append({"date": f"2026-01-{i + 1:02d}", "open": close - 1,
                        "high": close + 2, "low": close - 2, "close": close,
                        "phase": phase, "label": phase, "score": i})
    result = build_cycle_kline(history)
    assert result["cycle_start"] == "2026-01-04"
    assert "规则启动日" in result["cycle_start_reason"]
    assert result["cycle_kline"][0]["close"] == 106
    assert result["cycle_kline"][-1]["phase"] == "weakening"
    assert [(row["phase"], row["days"]) for row in result["cycle_segments"]] == [
        ("repair", 2), ("bull", 4), ("divergence", 2), ("weakening", 1)]


def test_cycle_kline_labels_missing_bull_start_instead_of_fabricating_one():
    rows = [{"date": "2026-01-01", "open": 99, "high": 101, "low": 98, "close": 100,
             "phase": "bear", "label": "熊市下跌"}]
    result = build_cycle_kline(rows)
    assert result["cycle_start"] is None
    assert result["cycle_display_start"] == "2026-01-01"
    assert "未找到" in result["cycle_start_reason"]


def test_cycle_never_fabricates_ohlc_for_legacy_close_only_history():
    result = build_cycle_kline([{"date": "2026-01-01", "close": 100, "phase": "bull", "label": "扩张"}])
    assert result["cycle_start"] is None
    assert not result["cycle_kline"][0]["ohlc_available"]
    assert result["cycle_kline"][0]["open"] is None


def test_market_phase_page_and_api_route_without_network(tmp_path, monkeypatch):
    from web.dashboard import DashboardService, Handler, INDEX_HTML
    from storage.sqlite import SQLiteRepository
    from app.config import Settings
    from pathlib import Path

    path = tmp_path / "monitor.db"
    repo = SQLiteRepository(path)
    bars = daily()
    repo.save_market_context(context(bars), bars[-1]["date"])
    service = DashboardService(path)
    monkeypatch.setattr(service.etfs, "_read_disk_cache", lambda: {})
    monkeypatch.setattr(service.etfs, "fetch", lambda: pytest.fail("page must not fetch ETFs"))
    original_read = Path.read_text
    def read(path, *args, **kwargs):
        if path == Path(Settings().universe_cache_path).with_suffix(".breadth.json"):
            return "{}"
        return original_read(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", read)
    handler = object.__new__(Handler)
    handler.service = service
    sent = []
    handler._send = lambda body, *args, **kwargs: sent.append((body, kwargs.get("status", 200)))
    for route in ("/market-phase", "/api/market-phase"):
        handler.path = route
        handler.do_GET()
        assert sent[-1][1] == 200
    import json
    result = json.loads(sent[-1][0])
    assert len(result["indexes"]) == 5
    assert '/api/market-phase' in INDEX_HTML
    assert 'href="/market-phase"' in INDEX_HTML
    assert '${marketPhaseBanner(phase)}' in INDEX_HTML
