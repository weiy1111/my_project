from datetime import date, datetime, timedelta
import requests

from data.etf_regime import ETFRegimeService, ETF_UNIVERSE
from data.index_regime import completed_session
from app.market_schedule import AShareMarketSchedule


def _bars(end=None):
    schedule = AShareMarketSchedule()
    end = end or completed_session(datetime.now(schedule.timezone), schedule)
    rows = []
    for i in range(80):
        close = 100 + (i % 7) * 0.4
        rows.append({"date": (end - timedelta(days=79 - i)).isoformat(), "open": close, "high": close + 1, "low": close - 1, "close": close})
    return rows


class FakeProvider:
    def daily(self, code):
        return _bars()

    def intraday(self, code, now=None):
        return [{"date": f"2026-10-13T09:{i:02d}:00", "open": 100 + i, "high": 101 + i, "low": 99 + i, "close": 100.5 + i} for i in range(25)]


def test_etf_service_returns_all_configured_rows_and_intraday_state():
    service = ETFRegimeService(FakeProvider(), schedule=AShareMarketSchedule())
    result = service.fetch()
    assert len(result["etfs"]) == len(ETF_UNIVERSE)
    assert all(row["quality"] == "fresh" for row in result["etfs"])
    assert all(row["intraday"]["quality"] == "provisional" for row in result["etfs"])
    assert {row["rank"] for row in result["etfs"]} == set(range(1, len(ETF_UNIVERSE) + 1))


def test_etf_universe_covers_expanded_mainstream_sectors():
    codes = [code for code, _, _ in ETF_UNIVERSE]
    sectors = {sector for _, _, sector in ETF_UNIVERSE}
    assert len(ETF_UNIVERSE) >= 40
    assert len(codes) == len(set(codes))
    assert {
        "大盘蓝筹", "红利", "人工智能", "金融", "有色金属", "地产", "基建",
        "农业", "粮食", "养殖", "农产品", "食品饮料", "航空航天",
    } <= sectors


def test_etf_service_cache_avoids_repeated_fetches():
    class Counting(FakeProvider):
        def __init__(self):
            self.calls = 0

        def daily(self, code):
            self.calls += 1
            return super().daily(code)

    provider = Counting()
    service = ETFRegimeService(provider, schedule=AShareMarketSchedule())
    service.fetch()
    first = provider.calls
    service.fetch()
    assert provider.calls == first


def test_tencent_etf_provider_falls_back_to_eastmoney_daily():
    from data.etf_regime import TencentETFProvider

    rows = [
        f"2026-10-{day:02d},{100 + day / 100:.2f},{100 + day / 100:.2f},{101 + day / 100:.2f},{99 + day / 100:.2f},1000,100000,0,0,0,0"
        for day in range(1, 11)
    ]

    class Response:
        def __init__(self, url):
            self.url = url

        def raise_for_status(self):
            if "eastmoney" not in self.url:
                raise requests.HTTPError("Tencent endpoint unavailable")

        def json(self):
            if "eastmoney" not in self.url:
                return {}
            return {"rc": 0, "data": {"code": "510050", "klines": rows}}

    class Session:
        def get(self, url, **kwargs):
            return Response(url)

    provider = TencentETFProvider(session=Session())
    result, source = provider.daily_with_source("510050")
    assert source == "eastmoney_etf_daily"
    assert len(result) == 10
    assert result[-1]["date"] == "2026-10-10"
    assert result[-1]["volume"] == 1000


def test_etf_service_preserves_fallback_source():
    class FallbackProvider(FakeProvider):
        def daily_with_source(self, code):
            return super().daily(code), "eastmoney_etf_daily"

    service = ETFRegimeService(FallbackProvider(), schedule=AShareMarketSchedule())
    result = service.fetch()
    assert all(row["source"] == "eastmoney_etf_daily" for row in result["etfs"])


def test_etf_sina_fallback_uses_working_finance_host():
    from data.etf_regime import TencentETFProvider

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return [{"day": "2026-10-23", "open": "1.03", "high": "1.064",
                     "low": "1.007", "close": "1.061", "volume": "368070456"}]

    class Session:
        def get(self, url, **kwargs):
            if "sina" not in url:
                raise requests.HTTPError("upstream unavailable")
            assert url.startswith("https://money.finance.sina.com.cn/")
            assert kwargs["params"]["symbol"] == "sh512660"
            assert kwargs["params"]["scale"] == "240"
            return Response()

    rows, source = TencentETFProvider(session=Session()).daily_with_source("512660")
    assert rows[-1]["date"] == "2026-10-23"
    assert source == "sina_etf_daily"
    assert rows[-1]["volume"] == 368070456


def test_etf_service_uses_disk_cache_when_daily_source_fails(tmp_path):
    import json

    cached = {"code": "510050", "name": "上证50ETF", "sector": "大盘蓝筹",
              "quality": "fresh", "source": "eastmoney_etf_daily", "date": "2026-10-13",
              "history": [{"date": "2026-10-13", "close": 100, "k": 10, "d": 20, "j": -10}]}
    path = tmp_path / "etf.json"
    path.write_text(json.dumps({"etfs": [cached]}), encoding="utf-8")

    class Broken(FakeProvider):
        def daily(self, code):
            if code == "510050":
                raise RuntimeError("source down")
            return super().daily(code)

    result = ETFRegimeService(Broken(), schedule=AShareMarketSchedule(), cache_path=path).fetch()
    row = next(x for x in result["etfs"] if x["code"] == "510050")
    assert row["quality"] == "cached"
    assert row["history"]
    assert row["technical"]["quality"] == "cached"


def test_tencent_fallback_preserves_etf_volume():
    from data.etf_regime import TencentETFProvider

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": {"sh510050": {"qfqday": [["2026-10-23", "1", "1.1", "1.2", ".9", "1234"]]}}}

    class Session:
        def get(self, url, **kwargs):
            if "eastmoney" in url:
                raise requests.HTTPError("unavailable")
            return Response()

    bars, source = TencentETFProvider(session=Session()).daily_with_source("510050")
    assert source == "tencent_etf_daily"
    assert float(bars[-1]["volume"]) == 1234


def test_etf_technical_keeps_closed_volume_and_survives_disk_fallback(tmp_path, monkeypatch):
    import data.etf_regime as module
    from datetime import datetime

    class Clock(datetime):
        current = datetime(2026, 10, 23, 14)

        @classmethod
        def now(cls, tz=None):
            return cls.current.replace(tzinfo=tz)

    class Provider(FakeProvider):
        broken = False

        def daily(self, code):
            if self.broken:
                raise RuntimeError("offline")
            return [{**r, "volume": 1000} for r in _bars(date(2026, 10, 23))]

    monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setattr(module, "ETF_UNIVERSE", ETF_UNIVERSE[:1])
    provider = Provider()
    path = tmp_path / "etfs.json"
    service = ETFRegimeService(provider, cache_path=path)
    row = service.fetch()["etfs"][0]
    assert row["technical"]["date"] == "2026-10-22"
    assert row["daily_provisional"]["date"] == "2026-10-23"
    assert row["technical"]["latest"]["volume_ratio"] == 1
    Clock.current = datetime(2026, 10, 23, 15, 6)
    closed = service.fetch()["etfs"][0]  # Session changes even within TTL.
    assert closed["technical"]["date"] == "2026-10-23"
    provider.broken = True
    fallback = ETFRegimeService(provider, cache_path=path).fetch()["etfs"][0]
    assert fallback["technical"]["quality"] == "cached"
    assert "暂停" in fallback["technical"]["headline"]
    assert fallback["technical"]["history"] == closed["technical"]["history"]
