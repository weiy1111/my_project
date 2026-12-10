from __future__ import annotations

from datetime import datetime

from etf_t0.recorder import CN_TZ
from etf_t0.report import build_report, daily_premiums
from etf_t0.store import FactorStore


def _row(symbol, price, pct, **extra):
    base = {"symbol": symbol, "name": symbol, "source": "test", "source_time": None, "price": price,
            "pct_change": pct}
    return {**base, **extra}


def test_report_without_database(tmp_path):
    payload = build_report(tmp_path / "missing.db")
    assert payload["available"] is False and "run_etf_recorder" in payload["message"]


def test_report_builds_minute_series_premium_stats_and_freshness(tmp_path):
    db = tmp_path / "f.db"
    store = FactorStore(db)
    store.upsert_nav("513310", [{"date": "2026-12-08", "nav": 3.5, "pct_change": 0},
                                {"date": "2026-12-09", "nav": 3.46, "pct_change": -1.1}])
    store.append("2026-12-10T09:31:05+08:00", [
        _row("sh513310", 3.80, 1.9, iopv=3.50, nav=3.46, premium_pct=8.6, bid1=3.799, ask1=3.80),
        _row("kr000660", 1000.0, 2.0, source_time="2026-12-10T10:31:00.5+09:00"),
    ])
    store.append("2026-12-10T09:31:45+08:00", [_row("sh513310", 3.82, 2.4, iopv=3.52, nav=3.46, premium_pct=8.5,
                                                    bid1=3.819, ask1=3.82, bid1_volume=1000, ask1_volume=2000)])
    store.append("2026-12-10T09:32:10+08:00", [_row("sh513310", 3.81, 2.1, iopv=3.51, nav=3.46, premium_pct=8.4,
                                                    bid1=3.809, ask1=3.811)])
    store.append("2026-12-09T14:00:00+08:00", [_row("sh513310", 3.70, 0.0)])  # previous day, excluded

    bars = [{"date": "2026-12-08", "close": 3.85}, {"date": "2026-12-09", "close": 3.73}]
    now = datetime(2026, 12, 10, 9, 33, tzinfo=CN_TZ)
    p = build_report(db, bars, now=now)

    assert p["available"] and p["date"] == "2026-12-10"
    assert [r["t"] for r in p["intraday"]] == ["09:31", "09:32"]
    assert p["intraday"][0]["price"] == 3.82                      # last value within the minute wins
    assert p["factors"]["iopv"][-1]["v"] == round((3.51 / 3.46 - 1) * 100, 3)
    assert p["factors"]["kr000660"] == [{"t": "09:31", "v": 2.0}]
    assert p["target"]["spread"] == 0.002 and p["target"]["price"] == 3.81

    st = p["premium_stats"]
    assert st["current"] == 8.4 and st["day_min"] == 8.4 and st["day_max"] == 8.5
    assert st["hist_days"] == 2 and st["hist_percentile"] == 50.0  # 10.0% (12-08) and 7.8% (12-09)
    assert [r["premium"] for r in p["daily_premium"]] == [10.0, 7.8]

    status = {r["symbol"]: r for r in p["latest"]}
    assert status["sh513310"]["age_seconds"] == 50.0
    assert status["kr000660"]["age_seconds"] == 115.0
    assert status["kr000660"]["source_time"] == "2026-12-10T09:31:00+08:00"  # Korean time shown as Beijing
    assert status["b_KOSPI"]["age_seconds"] is None                # not recorded yet
    assert p["status"]["recording"] is True and p["status"]["rows"] == 4


def test_daily_premiums_skips_days_without_nav():
    rows = daily_premiums([{"date": "2026-12-09", "nav": 3.46}],
                          [{"date": "2026-12-08", "close": 3.8}, {"date": "2026-12-09", "close": 3.73}])
    assert rows == [{"date": "2026-12-09", "close": 3.73, "nav": 3.46, "premium": 7.8}]
