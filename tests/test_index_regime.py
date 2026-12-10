from datetime import date, datetime, timedelta

import pytest
import requests

from app.market_schedule import AShareMarketSchedule
from data.index_regime import (TencentIndexDailyProvider, TencentIndexHourlyProvider,
                               completed_session, daily_provisional_from_intraday)
from features.index_regime import (
    INDEXES,
    calculate_index_history,
    calculate_intraday_index_history,
    combine_index_regime,
    combine_intraday_regime,
    index_state,
)


def bars(closes, start=date(2026, 1, 1)):
    result = []
    for i, close in enumerate(closes):
        close = float(close)
        result.append({
            "date": date.fromordinal(start.toordinal() + i).isoformat(),
            "open": close, "high": close * 1.01, "low": close * .99, "close": close,
        })
    return result


def fresh_rows(**overrides):
    rows = {}
    for code, name, weight in INDEXES:
        rows[code] = {
            "code": code, "name": name, "weight": weight, "quality": "fresh",
            "state": "neutral", "label": "中性", "date": "2026-10-12",
            "oversold": False, "overbought": False, "oversold_days": 0,
            "overbought_days": 0, "recent_oversold": False, "recent_overbought": False,
            "oversold_strength": 0, "overbought_strength": 0,
            "bottom_confirmed": False, "top_confirmed": False,
        }
        rows[code].update(overrides.get(code, {}))
    return rows


def test_kdj_uses_full_window_and_unrounded_values():
    row = calculate_index_history(bars([10, 11, 12, 13, 14, 13, 12, 11, 12]))[0]
    rsv = (12 - 9.9) / (14.14 - 9.9) * 100
    expected_k = (2 * 50 + rsv) / 3
    expected_d = (2 * 50 + expected_k) / 3
    assert row["rsv"] == pytest.approx(rsv)
    assert row["k"] == pytest.approx(expected_k)
    assert row["d"] == pytest.approx(expected_d)
    assert row["j"] == pytest.approx(3 * expected_k - 2 * expected_d)


def test_flat_window_retains_previous_rsv_and_future_bars_do_not_change_prefix():
    prefix = bars([10] * 9 + [10.5, 10.2, 10.8] * 20)
    first = calculate_index_history(prefix[:20])
    extended = calculate_index_history(prefix + bars([40, 41, 42], date(2027, 1, 1)))
    assert first[-1] == extended[len(first) - 1]
    assert first[0]["rsv"] == 50


def test_decision_is_unavailable_until_sixty_bars():
    assert index_state(bars(range(10, 70)))["state"] != "unavailable"
    assert index_state(bars(range(10, 69)))["state"] == "unavailable"


def test_four_indexes_include_star_and_use_configured_weights():
    rows = fresh_rows(**{
        code: {"state": "oversold_watch", "oversold": True, "oversold_days": 2,
               "recent_oversold": True, "oversold_strength": 100}
        for code, _, _ in INDEXES
    })
    result = combine_index_regime(rows)
    assert result["state"] == "bottom_watch"
    assert result["bottom_area_score"] == 100
    assert result["weights"]["sh000688"] == pytest.approx(.20)
    assert set(result["indexes"]) == {code for code, _, _ in INDEXES}


def test_confirmation_requires_recent_region_and_weighted_fifty_percent():
    rows = fresh_rows(**{
        code: {"state": "bottom_confirming", "recent_oversold": True,
               "bottom_confirmed": code in {"sh000001", "sh000300"}}
        for code, _, _ in INDEXES
    })
    result = combine_index_regime(rows)
    assert result["state"] == "bottom_confirming"
    assert result["bottom_confirm_score"] == pytest.approx(55)


def test_divergence_has_priority_and_missing_date_disables_composite():
    rows = fresh_rows(**{
        "sh000001": {"oversold": True, "state": "oversold_entering"},
        "sh000300": {"overbought": True, "state": "overbought_entering"},
    })
    assert combine_index_regime(rows)["state"] == "divergent"
    rows["sh000688"]["date"] = "2026-10-11"
    result = combine_index_regime(rows)
    assert result["quality"] == "unavailable"
    assert result["state"] == "unavailable"
    assert result["bottom_area_score"] is None


def test_completed_session_respects_close_time_weekend_and_holiday():
    schedule = AShareMarketSchedule(holidays={date(2026, 10, 1), date(2026, 10, 2)})
    assert completed_session(datetime(2026, 10, 12, 14, 0), schedule) == date(2026, 10, 9)
    assert completed_session(datetime(2026, 10, 12, 15, 6), schedule) == date(2026, 10, 12)
    assert completed_session(datetime(2026, 10, 11, 12, 0), schedule) == date(2026, 10, 9)
    assert completed_session(datetime(2026, 10, 2, 16, 0), schedule) == date(2026, 9, 30)


def test_tencent_provider_uses_explicit_exchange_symbol():
    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": {"sh000688": {"day": [["2026-10-12", "1", "1.1", "1.2", "0.9"]]}}}

    class Session:
        def __init__(self):
            self.url = None
            self.params = None

        def get(self, url, **kwargs):
            self.url = url
            self.params = kwargs["params"]
            return Response()

    session = Session()
    rows, source = TencentIndexDailyProvider(session=session).fetch_history("sh000688")
    assert session.url.endswith("/appstock/app/fqkline/get")
    assert session.params["param"].startswith("sh000688,day,,,")
    assert session.params["param"].endswith(",qfq")
    assert rows[0]["date"] == "2026-10-12"
    assert source == "tencent_index_daily"
    with pytest.raises(ValueError):
        TencentIndexDailyProvider(session=session).fetch_history("sz000688")


def test_tencent_provider_accepts_shenzhen_composite_display_index():
    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": {"sz399001": {"day": [["2026-10-12", "1", "1.1", "1.2", "0.9"]]}}}

    class Session:
        def get(self, url, **kwargs):
            assert kwargs["params"]["param"].startswith("sz399001,day,,,")
            return Response()

    rows, source = TencentIndexDailyProvider(session=Session()).fetch_history("sz399001")
    assert rows[0]["date"] == "2026-10-12"
    assert source == "tencent_index_daily"


@pytest.mark.parametrize("failure", ["http501", "timeout", "html", "api_error", "wrong_symbol", "invalid_bar"])
def test_daily_provider_falls_back_without_substituting_index(failure):
    good = {"code": 0, "data": {"sh000688": {"day": [["2026-10-12", "1", "1.1", "1.2", "0.9"]]}}}

    class Response:
        def __init__(self, failed):
            self.failed = failed

        def raise_for_status(self):
            if self.failed and failure == "http501":
                raise requests.HTTPError("501 WAF")

        def json(self):
            if self.failed:
                if failure == "html":
                    raise ValueError("not JSON")
                if failure == "api_error":
                    return {"code": -1, "msg": "API error", "data": good["data"]}
                if failure == "wrong_symbol":
                    return {"data": {"sz000688": good["data"]["sh000688"]}}
                if failure == "invalid_bar":
                    return {"data": {"sh000688": {"day": [["2026-10-12", "1", "2", "1.2", "0.9"]]}}}
            return good

    class Session:
        def __init__(self):
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append((url, kwargs["params"]["param"]))
            if len(self.calls) == 1 and failure == "timeout":
                raise requests.Timeout("timed out")
            return Response(len(self.calls) == 1)

    session = Session()
    rows, source = TencentIndexDailyProvider(session=session).fetch_history("sh000688")
    assert rows[0]["close"] == "1.1"
    assert source == "tencent_index_daily"
    assert len(session.calls) == 2
    assert session.calls[0][0] != session.calls[1][0]
    assert all(param == "sh000688,day,,,320,qfq" for _, param in session.calls)


def test_daily_provider_reports_both_hosts_when_unavailable():
    class Session:
        def get(self, url, **kwargs):
            raise requests.HTTPError("501 WAF")

    with pytest.raises(RuntimeError) as error:
        TencentIndexDailyProvider(session=Session()).fetch_history("sh000001")
    assert "ifzq.gtimg.cn: 501" in str(error.value)
    assert "web.ifzq.gtimg.cn: 501" in str(error.value)


def test_daily_provider_falls_back_to_eastmoney_index():
    class Response:
        def __init__(self, url):
            self.url = url

        def raise_for_status(self):
            if "eastmoney" not in self.url:
                raise requests.HTTPError("501 WAF")

        def json(self):
            if "eastmoney" not in self.url:
                return {}
            return {"rc": 0, "data": {"code": "000688", "klines": [
                "2026-10-22,1,1.1,1.2,0.9,100"
            ]}}

    class Session:
        def get(self, url, **kwargs):
            return Response(url)

    rows, source = TencentIndexDailyProvider(session=Session()).fetch_history("sh000688")
    assert rows[0]["close"] == "1.1"
    assert source == "eastmoney_index_daily"


def test_intraday_hourly_kdj_is_separate_and_provisional():
    rows = []
    for i in range(25):
        close = 100 + (i % 5) * 2
        stamp = datetime(2026, 10, 1, 9, 30) + timedelta(hours=i)
        rows.append({"date": stamp.isoformat(), "open": close, "high": close + 1,
                     "low": close - 1, "close": close})
    history = calculate_intraday_index_history(rows)
    assert len(history) == 17
    assert history[-1]["date"].startswith("2026-10-02")
    assert history[-1]["sample_days"] == 25


@pytest.mark.parametrize("symbol", ["sh000001", "sh000300", "sz399006", "sh000688", "sz399001"])
def test_daily_provider_falls_back_to_sina_with_exact_index(symbol):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return [{"day": "2026-10-23", "open": "100", "high": "103",
                     "low": "99", "close": "102"}]

    class Session:
        def get(self, url, **kwargs):
            if "money.finance.sina.com.cn" not in url:
                raise requests.ConnectionError("upstream unavailable")
            assert kwargs["params"]["symbol"] == symbol
            assert kwargs["params"]["scale"] == "240"
            return Response()

    rows, source = TencentIndexDailyProvider(session=Session()).fetch_history(symbol)
    assert rows[-1]["date"] == "2026-10-23"
    assert rows[-1]["close"] == 102
    assert source == "sina_index_daily"


@pytest.mark.parametrize("payload", [None, {}, [], [None], [{"day": "2026-10-23"}],
    [{"day": "2026-10-23", "open": "100", "high": "103", "low": "99", "close": "104"}],
    [{"day": "2026-10-23", "open": "100", "high": "103", "low": "99", "close": "NaN"}]])
def test_daily_provider_rejects_invalid_sina_data(payload):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return payload

    class Session:
        def get(self, url, **kwargs):
            if "money.finance.sina.com.cn" not in url:
                raise requests.ConnectionError("upstream unavailable")
            return Response()

    with pytest.raises(RuntimeError, match="sina:"):
        TencentIndexDailyProvider(session=Session()).fetch_history("sh000001")


def test_hourly_provider_aggregates_explicit_m5_rows():
    rows = [
        ["202610121005", "10", "11", "12", "9", "100"],
        ["202610121010", "11", "10", "11", "9.5", "200"],
        ["202610121105", "10", "13", "14", "10", "300"],
    ]
    result = TencentIndexHourlyProvider._hourly(rows, now=datetime(2026, 10, 12, 12, 0))
    assert len(result) == 2
    assert result[0]["open"] == 10
    assert result[0]["close"] == 10
    assert result[0]["high"] == 12
    assert result[0]["volume"] == 300


def daily_fallback_fixture():
    closed = [bar for bar in bars([179] * 180, start=date(2026, 5, 1))
              if date.fromisoformat(bar["date"]).weekday() < 5]
    stamps = [datetime(2026, 10, 28, 9, 35) + timedelta(minutes=5*i) for i in range(12)]
    raw = [[s.strftime('%Y%m%d%H%M'), '179', '182', '183', '178', '100'] for s in stamps]
    intraday = TencentIndexHourlyProvider._hourly(raw, datetime(2026, 10, 28, 10, 30))
    return closed, intraday


def test_daily_provisional_uses_today_intraday_when_daily_source_stops_at_yesterday():
    closed, intraday = daily_fallback_fixture()
    result = daily_provisional_from_intraday(
        closed, intraday, datetime(2026, 10, 28, 10, 30), AShareMarketSchedule(),
        source="tencent_index_60m_daily_estimate",
    )
    assert result is not None
    assert result["date"] == "2026-10-28"
    assert result["close"] == 182
    assert result["quality"] == "provisional"
    assert result["source"] == "tencent_index_60m_daily_estimate"
    assert result["quote_time"].startswith("2026-10-28T10:30")
    expected = calculate_index_history(closed + [result["ohlc"]])[-1]
    assert result["k"] == expected["k"]
    assert result["d"] == expected["d"]
    assert closed[-1]["date"] == "2026-10-27"


@pytest.mark.parametrize('case', ['old', 'gap', 'missing_open', 'future', 'bad_ohlc', 'stale_daily', 'missing_stamps', 'closed'])
def test_daily_fallback_rejects_incomplete_or_old_data(case):
    closed, intraday = daily_fallback_fixture()
    now = datetime(2026, 10, 28, 10, 40)
    if case == 'old':
        now = datetime(2026, 10, 28, 11, 1)
    elif case == 'gap':
        intraday[0]['sample_times'].pop(1)
    elif case == 'missing_open':
        intraday.pop(0)
    elif case == 'future':
        now = datetime(2026, 10, 28, 10, 20)
    elif case == 'bad_ohlc':
        intraday[0]['low'] = float('nan')
    elif case == 'stale_daily':
        closed.pop()
    elif case == 'missing_stamps':
        for bar in intraday:
            bar.pop('sample_times')
    elif case == 'closed':
        now = datetime(2026, 10, 28, 16)
    assert daily_provisional_from_intraday(closed, intraday, now, AShareMarketSchedule()) is None


def test_provider_fills_missing_daily_estimate_and_preserves_direct_daily():
    from data.index_regime import TencentIndexRegimeProvider
    from features.index_advice import index_advice
    closed, intraday = daily_fallback_fixture()
    class Daily:
        def fetch_history(self, code):
            return closed, 'sina_index_daily'
    class Hourly:
        def fetch_history(self, code, now=None):
            return intraday, 'tencent_index_60m'
    now = datetime(2026, 10, 28, 10, 40)
    schedule = AShareMarketSchedule()
    provider = TencentIndexRegimeProvider(kline=Daily(), intraday_kline=Hourly(),
                                         schedule=schedule, now=lambda: now, ttl_seconds=0)
    row = provider.fetch()['indexes']['sh000001']
    assert row['daily_provisional']['close'] == 182
    assert row['date'] == row['technical']['date'] == row['phase_bars'][-1]['date'] == '2026-10-27'
    advice = index_advice(row, {}, now, schedule)
    assert advice['quality'] == 'provisional'
    assert advice['price'] == 182
    assert advice['levels'] is not None
    assert advice['price_source'] == 'tencent_index_60m_daily_estimate'
    closed.append({'date': '2026-10-28', 'open': 179, 'high': 190, 'low': 175, 'close': 185})
    row = provider.fetch()['indexes']['sh000001']
    assert row['daily_provisional']['close'] == 185
    assert row['daily_provisional']['source'] == 'sina_index_daily'


def test_daily_provisional_ignores_yesterday_intraday():
    closed = bars(range(100, 180), start=date(2026, 1, 1))
    intraday = [{"date": "2026-10-27T10:00:00", "open": 179, "high": 181,
                 "low": 178, "close": 180}]
    assert daily_provisional_from_intraday(
        closed, intraday, datetime(2026, 10, 28, 10, 30), AShareMarketSchedule()
    ) is None


def test_intraday_composite_is_provisional_and_does_not_replace_daily_state():
    rows = {code: {"quality": "provisional", "state": "neutral", "date": "2026-10-12T10:00:00"}
            for code, _, _ in INDEXES}
    rows["sh000001"].update(oversold=True, state="oversold_watch")
    rows["sh000300"].update(oversold=True, state="oversold_watch")
    result = combine_intraday_regime(rows)
    assert result["quality"] == "provisional"
    assert result["state"] == "bottom_watch"
    assert result["timeframe"] == "60m"


def test_index_provider_refreshes_every_ten_minutes_and_forces_0940_anchor():
    from data.index_regime import TencentIndexRegimeProvider

    class Kline:
        def __init__(self):
            self.daily = 0
            self.intraday = 0

        def fetch_history(self, code):
            self.daily += 1
            return bars(range(100, 180)), "fixture"

    class Intraday:
        def fetch_history(self, code, now=None):
            return [], "fixture"

    current = [datetime(2026, 10, 13, 9, 35)]
    kline = Kline()
    provider = TencentIndexRegimeProvider(
        kline=kline, intraday_kline=Intraday(),
        schedule=AShareMarketSchedule(), now=lambda: current[0], ttl_seconds=600,
    )
    provider.fetch()
    provider.fetch()
    assert kline.daily == 5
    current[0] = datetime(2026, 10, 13, 9, 40)
    provider.fetch()
    assert kline.daily == 10
