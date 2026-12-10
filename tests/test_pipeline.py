from __future__ import annotations

from pathlib import Path

from app.pipeline import MonitorPipeline
from data.artifacts import SnapshotStore
from data.fixture import FixtureProvider
from decision.rule import RuleDecisionProvider
from notification.console import ConsoleNotifier
from recommendation.baseline import BaselineStrategy
from storage.sqlite import SQLiteRepository


def test_pipeline_runs_with_fixture(tmp_path: Path):
    repository = SQLiteRepository(tmp_path / "monitor.db")
    snapshot_store = SnapshotStore(tmp_path / "snapshots")
    pipeline = MonitorPipeline(
        provider=FixtureProvider(Path(__file__).parent / "fixtures" / "quotes.json"),
        strategy=BaselineStrategy(),
        decision_provider=RuleDecisionProvider(),
        notifiers=[ConsoleNotifier()],
        repository=repository,
        snapshot_store=snapshot_store,
    )
    result = pipeline.run_once(["600519", "000001"])
    assert len(result["quotes"]) == 2
    assert len(result["recommendations"]) == 2
    assert all(item.features["price"] > 0 for item in result["recommendations"])
    assert all(item.features["timestamp"] for item in result["recommendations"])
    assert all("technical_score" in item.features for item in result["recommendations"])
    assert all("sentiment_score" in item.features for item in result["recommendations"])
    assert (result["snapshot_path"] / "manifest.json").exists()
    assert (result["snapshot_path"] / "recommendation_input.jsonl").exists()
    assert len(result["snapshot"].recommendation_inputs) == 2
    replay = pipeline.run_from_snapshot(result["snapshot_path"])
    assert len(replay["quotes"]) == 2
    assert len(replay["recommendations"]) == 2
    assert result["archive_path"] is None


def test_daily_index_provisional_cross_is_sent_once_to_feishu(tmp_path: Path):
    class IndexProvider:
        def fetch(self):
            return {
                "observed_at": "2026-10-13T10:00:00+08:00",
                "indexes": {
                    "sz399006": {
                        "code": "sz399006", "name": "创业板指",
                        "daily_provisional": {
                            "date": "2026-10-13", "close": 2950,
                            "k": 22, "d": 20, "j": 26,
                            "previous_k": 18, "previous_d": 21,
                            "golden_cross": True, "quality": "provisional",
                        },
                    }
                },
            }

    class FeishuRecorder:
        name = "feishu"

        def __init__(self):
            self.messages = []

        def send_text(self, text, event_id):
            self.messages.append((text, event_id))
            return True

    notifier = FeishuRecorder()
    pipeline = MonitorPipeline(
        provider=FixtureProvider(Path(__file__).parent / "fixtures" / "quotes.json"),
        decision_provider=RuleDecisionProvider(),
        notifiers=[notifier],
        repository=SQLiteRepository(tmp_path / "monitor.db"),
        snapshot_store=SnapshotStore(tmp_path / "snapshots"),
        index_regime_provider=IndexProvider(),
    )
    pipeline.refresh_index_context()
    pipeline.refresh_index_context()
    assert len(notifier.messages) == 1
    assert "日线 K/D/J：22.00 / 20.00 / 26.00" in notifier.messages[0][0]
    assert notifier.messages[0][1] == "index-daily-golden:sz399006:2026-10-13"


def test_daily_etf_low_cross_is_sent_once_to_feishu(tmp_path: Path):
    class ETFProvider:
        def fetch(self):
            return {"etfs": [{
                "code": "512660", "name": "军工ETF", "sector": "军工",
                "daily_provisional": {
                    "date": "2026-10-14", "close": 1.087,
                    "k": 27.86, "d": 21.40, "j": 40.76,
                    "previous_k": 19.61, "previous_d": 18.18,
                    "bottom_confirmed": True, "quality": "provisional",
                },
                "bottom_confirmed": False,
            }]}

    class FeishuRecorder:
        name = "feishu"

        def __init__(self):
            self.messages = []

        def send_text(self, text, event_id):
            self.messages.append((text, event_id))
            return True

    notifier = FeishuRecorder()
    pipeline = MonitorPipeline(
        provider=FixtureProvider(Path(__file__).parent / "fixtures" / "quotes.json"),
        decision_provider=RuleDecisionProvider(),
        notifiers=[notifier],
        repository=SQLiteRepository(tmp_path / "monitor.db"),
        snapshot_store=SnapshotStore(tmp_path / "snapshots"),
        etf_regime_provider=ETFProvider(),
    )
    pipeline._notify_daily_etf_crosses()
    pipeline._notify_daily_etf_crosses()
    assert len(notifier.messages) == 1
    assert "ETF日线低位金叉盘中预估" in notifier.messages[0][0]
    assert notifier.messages[0][1] == "etf-daily-golden:512660:2026-10-14"


def test_index_advice_is_sent_once_for_actionable_state(tmp_path: Path, monkeypatch):
    class FeishuRecorder:
        name = "feishu"

        def __init__(self):
            self.messages = []

        def send_text(self, text, event_id):
            self.messages.append((text, event_id))
            return True

    notifier = FeishuRecorder()
    pipeline = MonitorPipeline(
        provider=FixtureProvider(Path(__file__).parent / "fixtures" / "quotes.json"),
        decision_provider=RuleDecisionProvider(),
        notifiers=[notifier],
        repository=SQLiteRepository(tmp_path / "monitor.db"),
        snapshot_store=SnapshotStore(tmp_path / "snapshots"),
    )
    monkeypatch.setattr(
        "features.index_advice.index_advice",
        lambda row, breadth, now, schedule: {
            "action": "条件配合，等待回踩确认后小仓试仓",
            "quality": "fresh", "daily_date": "2026-10-27", "price": 3000,
            "levels": {"support": 2950, "confirmation": 3020, "resistance": 3100, "invalidation": 2900},
            "reasons": ["K/D与RSI配合"],
        },
    )
    context = {"indexes": {"sz399006": {
        "code": "sz399006", "name": "创业板指", "date": "2026-10-27",
        "k": 35, "d": 30, "j": 45,
        "technical": {"latest": {"rsi14": 42}},
    }}}
    assert pipeline._notify_index_advice(context) == 1
    assert pipeline._notify_index_advice(context) == 0
    assert notifier.messages[0][1] == "index-advice:sz399006:2026-10-27:fresh:buy"
    assert "MA5/MA10确认位：3020.00 点" in notifier.messages[0][0]


def test_snapshot_store_is_versioned_and_readable(tmp_path: Path):
    from data.fixture import FixtureProvider

    quotes = FixtureProvider(Path(__file__).parent / "fixtures" / "quotes.json").fetch(["600519"])
    store = SnapshotStore(tmp_path / "snapshots")
    path = store.write(quotes, [{"code": "600519", "hot_score": 80}], metadata={"mode": "test"})
    snapshot = store.read(path)
    assert snapshot.run_id == path.name
    assert snapshot.quotes[0].code == "600519"
    assert snapshot.universe[0]["hot_score"] == 80
    assert snapshot.recommendation_inputs[0]["quote"]["code"] == "600519"
    assert snapshot.recommendation_inputs[0]["universe"]["hot_score"] == 80
    assert snapshot.metadata["mode"] == "test"


def test_daily_archive_partitions_all_quotes_by_date(tmp_path: Path):
    from data.archive import DailyMarketArchive
    from data.fixture import FixtureProvider

    quotes = FixtureProvider(Path(__file__).parent / "fixtures" / "quotes.json").fetch(["600519", "000001"])
    archive = DailyMarketArchive(tmp_path / "market_data")
    target = archive.append(
        quotes,
        [{"code": quote.code, "hot_score": 80} for quote in quotes],
        [{"code": quote.code, "quote": quote.to_dict()} for quote in quotes],
        "run-test",
        observed_at=__import__("datetime").datetime(2026, 9, 23, 10, 0),
    )
    assert target.name == "2026-09-23"
    assert len((target / "quotes.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    assert len((target / "universe.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    assert len((target / "recommendation_input.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    assert '"run_id":"run-test"' in (target / "quotes.jsonl").read_text(encoding="utf-8")


def test_star_market_is_excluded():
    from universe.filters import eligible_codes

    assert eligible_codes(["688001", "600519", "bad"]) == ["600519"]


def test_tencent_field_mapping():
    from data.normalizer import from_tencent

    fields = [""] * 38
    fields[1] = "测试科技"
    fields[3] = "12.34"
    fields[4] = "12.00"
    fields[5] = "12.10"
    fields[30] = "20260923103000"
    fields[32] = "2.83"
    fields[33] = "12.50"
    fields[34] = "12.01"
    fields[36] = "123456"
    fields[37] = "7890"
    quote = from_tencent("sz000001", fields)
    assert quote is not None
    assert quote.code == "000001"
    assert quote.market == "sz"
    assert quote.amount == 78900000
    assert quote.pct_change == 2.83


def test_tencent_auction_keeps_indicative_quote_when_last_price_is_zero():
    from data.normalizer import from_tencent

    fields = [""] * 38
    fields[1] = "竞价科技"
    fields[3] = "0"
    fields[4] = "10.00"
    fields[5] = "10.30"
    fields[6] = "1200"
    fields[30] = "20260924092000"
    fields[32] = "0"
    fields[33] = "10.30"
    fields[34] = "10.00"
    quote = from_tencent("sz000001", fields, allow_auction=True)
    assert quote is not None
    assert quote.price == 10.3
    assert quote.metadata["auction_price_available"] is False
    assert quote.metadata["auction_price_source"] == "indicative_open"


def test_overheated_realtime_move_waits_for_pullback():
    from datetime import datetime, timezone

    from domain.models import QuoteSnapshot
    from features.realtime import RealtimeFeatureBuilder

    quote = QuoteSnapshot(
        code="000001",
        name="测试",
        market="sz",
        price=11.0,
        pre_close=10.0,
        open=10.0,
        high=11.0,
        low=10.0,
        volume=1000000,
        amount=100000000,
        pct_change=10.0,
        timestamp=datetime.now(timezone.utc),
        source="test",
        metadata={"hot_score": 90, "universe_turnover_rate": 20},
    )
    from recommendation.baseline import BaselineStrategy

    feature = RealtimeFeatureBuilder().build([quote])[0]
    recommendation = BaselineStrategy().recommend([feature])[0]
    assert recommendation.action == "等待回踩"
    assert "技术面或情绪面确认不足" in "；".join(recommendation.reasons)


def test_underwater_stock_with_live_support_can_be_observed():
    from datetime import datetime, timezone
    from domain.models import QuoteSnapshot
    from features.realtime import RealtimeFeatureBuilder
    from recommendation.baseline import BaselineStrategy

    quote = QuoteSnapshot(
        "000001", "承接科技", "sz", 9.4, 10.0, 9.6, 9.8, 9.2, 1000000, 100000000, -6.0,
        datetime.now(timezone.utc), "tencent", metadata={
            "hot_score": 85, "flow_quality": "live", "main_net": 12000000,
            "kline_quality": "live", "kline_count": 80, "kline_trend_score": 78,
            "intraday_quality": "live", "intraday_trend_score": 72,
            "sector_heat_score": 70, "analysis_scope": "technical_sentiment",
            "concept_quality": "live", "news_quality": "live",
        },
    )
    feature = RealtimeFeatureBuilder().build([quote])[0]
    recommendation = BaselineStrategy().recommend([feature])[0]
    assert feature.trend_label == "强势承接"
    assert recommendation.action == "观察"


def test_kline_metrics_capture_trend_and_rsi():
    from data.kline import calculate_metrics

    rows = []
    for index in range(80):
        close = 10.0 + index * 0.1
        rows.append({"date": f"2026-01-{index + 1:02d}", "close": close, "volume": 100 + index})
    metrics = calculate_metrics("000001", rows)
    assert metrics.count == 80
    assert metrics.ma20 > metrics.ma60
    assert metrics.ret20 > 0
    assert metrics.trend_score > 60
    assert metrics.rsi14 > 50


def test_intraday_metrics_capture_live_minute_signal():
    from data.intraday import calculate_intraday_metrics

    rows = [
        {"time": "202609230930", "open": 10, "close": 10.0, "high": 10.1, "low": 9.9, "volume": 100},
        {"time": "202609230931", "open": 10, "close": 10.1, "high": 10.2, "low": 10.0, "volume": 120},
        {"time": "202609230932", "open": 10.1, "close": 10.2, "high": 10.3, "low": 10.1, "volume": 140},
    ]
    metrics = calculate_intraday_metrics("000001", rows)
    assert metrics.count == 3
    assert metrics.trade_date == "2026-09-23"
    assert metrics.last_time == "202609230932"
    assert metrics.ret_from_open > 0
    assert metrics.vwap > 0


def test_intraday_metrics_keep_only_latest_trade_date():
    from data.intraday import calculate_intraday_metrics

    rows = [
        {"time": "202609230930", "open": 20, "close": 21, "high": 22, "low": 19, "volume": 100},
        {"time": "202609231500", "open": 21, "close": 22, "high": 23, "low": 20, "volume": 100},
        {"time": "202609240930", "open": 10, "close": 10, "high": 10.1, "low": 9.9, "volume": 200},
        {"time": "202609240931", "open": 10, "close": 10.1, "high": 10.2, "low": 10, "volume": 200},
    ]
    metrics = calculate_intraday_metrics("000001", rows)
    assert metrics.trade_date == "2026-09-24"
    assert metrics.count == 2
    assert metrics.last_time == "202609240931"
    assert metrics.ret_from_open == 1.0
    assert metrics.vwap == 10.05


def test_tencent_kline_falls_back_after_endpoint_error():
    from data.kline import TencentDailyKlineProvider

    class Response:
        def __init__(self, status, payload=None):
            self.status_code = status
            self._payload = payload

        def raise_for_status(self):
            if self.status_code >= 400:
                import requests
                raise requests.HTTPError(f"HTTP {self.status_code}")

        def json(self):
            return self._payload

    class Session:
        def __init__(self):
            self.headers = {}
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append(url)
            if len(self.calls) == 1:
                return Response(501)
            rows = [[f"2026-09-{index:02d}", "10", str(10 + index / 100), "11", "9", "100"] for index in range(1, 41)]
            return Response(200, {"data": {"sz000001": {"qfqday": rows}}})

    session = Session()
    metrics = TencentDailyKlineProvider(session=session).fetch("000001")
    assert metrics.count == 40
    assert metrics.to_dict()["kline_quality"] == "live"
    assert len(session.calls) == 2


def test_daily_kline_falls_back_to_eastmoney_and_backs_off_tencent():
    from data.kline import TencentDailyKlineProvider

    class Response:
        def __init__(self, status, payload=None):
            self.status_code = status
            self._payload = payload

        def raise_for_status(self):
            if self.status_code >= 400:
                import requests
                raise requests.HTTPError(f"HTTP {self.status_code}")

        def json(self):
            return self._payload

    class Session:
        def __init__(self):
            self.headers = {}
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append(url)
            if "gtimg.cn" in url:
                return Response(501)
            klines = [f"2026-09-{index:02d},10,10.1,11,9,100" for index in range(1, 41)]
            return Response(200, {"rc": 0, "data": {"code": "000001", "klines": klines}})

    session = Session()
    provider = TencentDailyKlineProvider(session=session)
    rows, source = provider.fetch_history("000001")
    assert source == "eastmoney_daily"
    assert len(rows) == 40
    assert provider.fetch("000001").to_dict()["kline_quality"] == "live"
    # 6 Tencent endpoints + 1 Eastmoney on the first fetch; the second fetch
    # skips the blocked Tencent chain entirely (backoff) and calls Eastmoney only.
    assert len(session.calls) == 7 + 1
    assert all("gtimg.cn" not in url for url in session.calls[7:])


def test_daily_kline_falls_back_to_sina_when_eastmoney_also_fails():
    from data.kline import TencentDailyKlineProvider

    class Response:
        def __init__(self, status, payload=None):
            self.status_code = status
            self._payload = payload

        def raise_for_status(self):
            if self.status_code >= 400:
                import requests
                raise requests.HTTPError(f"HTTP {self.status_code}")

        def json(self):
            return self._payload

    class Session:
        def __init__(self):
            self.headers = {}
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append(url)
            if "sina.com.cn" in url:
                rows = [{"day": f"2026-09-{index:02d}", "open": "10", "high": "11",
                         "low": "9", "close": "10.1", "volume": "100"} for index in range(1, 41)]
                return Response(200, rows)
            return Response(501)

    session = Session()
    rows, source = TencentDailyKlineProvider(session=session).fetch_history("000001")
    assert source == "sina_daily"
    assert len(rows) == 40


def test_ifind_batch_missing_row_uses_single_fallback_without_cross_stock_copy():
    from data.ifind import IfindFeatureProvider
    from domain.models import QuoteSnapshot

    class Client:
        def __init__(self):
            self.calls = []

        def call(self, server, tool, params):
            self.calls.append((tool, params))
            query = params.get("query", "")
            if tool == "get_stock_performance" and "000001" in query and "000002" not in query:
                return {"rows": [{"code": "000001", "主力净流入": 1000000}]}
            if tool == "get_stock_performance" and "000002" in query and "000001" not in query:
                return {"rows": [{"code": "000002", "主力净流入": 2000000}]}
            return {"rows": [{"code": "000001", "主力净流入": 1000000}]}

    quotes = [
        QuoteSnapshot("000001", "甲", "sz", 10, 10, 10, 10, 10, 100, 1000, 0),
        QuoteSnapshot("000002", "乙", "sz", 10, 10, 10, 10, 10, 100, 1000, 0),
    ]
    client = Client()
    provider = IfindFeatureProvider(client=client, max_symbols=2, news_limit=0)
    result = {code: {"ifind_enabled": True, "ifind_retry_count": 0} for code in ("000001", "000002")}
    provider._fetch_performance(quotes, result)
    assert result["000001"]["main_net"] == 1000000
    assert result["000002"]["main_net"] == 2000000
    assert result["000002"]["ifind_fallback_single"] is True


def test_enricher_merges_fund_flow_and_breadth():
    from data.enrichment import MarketFeatureEnricher
    from data.kline import calculate_metrics
    from datetime import datetime, timezone
    from domain.models import QuoteSnapshot

    class Kline:
        def fetch(self, code):
            return calculate_metrics(code, [{"date": "2026-01-01", "close": 10 + i * 0.1, "volume": 100} for i in range(30)])

    class Flow:
        def fetch(self, codes):
            return {code: {"flow_source": "tencent_quote_proxy", "flow_quality": "estimated", "main_net": 1000000} for code in codes}

    class Concepts:
        def fetch(self, codes):
            return {code: {"concept_quality": "live", "primary_sector": "人工智能", "concepts": ["AI", "算力"]} for code in codes}

    quotes = [QuoteSnapshot("000001", "A", "sz", 10, 9.9, 10, 10.2, 9.8, 100, 100000000, 1, datetime.now(timezone.utc), "test")]
    enriched = MarketFeatureEnricher(max_symbols=1, kline=Kline(), fund_flow=Flow(), concepts=Concepts()).enrich(quotes, [{"code": "000001", "hot_score": 80}])
    assert enriched[0].metadata["flow_quality"] == "estimated"
    assert enriched[0].metadata["kline_count"] == 30
    assert enriched[0].metadata["market_up_ratio"] == 1.0
    assert enriched[0].metadata["primary_sector"] == "人工智能"
    assert enriched[0].metadata["sector_heat_score"] > 0


def test_tencent_concept_provider_marks_missing_capability():
    from data.concepts import TencentConceptProvider

    result = TencentConceptProvider().fetch(["600519"])["600519"]
    assert result["concept_source"] == "tencent_quote"
    assert result["concept_quality"] == "unavailable"
    assert result["concepts"] == []


def test_tencent_universe_ranks_quote_batches_without_external_vendor(tmp_path: Path):
    from data.universe import TencentUniverseProvider
    from domain.models import QuoteSnapshot

    class Quotes:
        def fetch(self, codes):
            return [
                QuoteSnapshot("000001", "A", "sz", 10, 9, 9.5, 10.2, 9.4, 2_000_000, 2_000_000_000, 5, source="tencent"),
                QuoteSnapshot("600519", "B", "sh", 10, 10, 10, 10.1, 9.9, 100_000, 100_000_000, 1, source="tencent"),
            ]

    provider = TencentUniverseProvider(limit=1, quote_provider=Quotes(), cache_path=tmp_path / "universe.json")
    candidates = provider.fetch()
    assert len(candidates) == 1
    assert candidates[0].code == "000001"
    assert candidates[0].source == "tencent"


def test_dynamic_hot_provider_keeps_theme_seed_codes_in_every_cycle():
    from types import SimpleNamespace

    from data.dynamic import DynamicHotQuoteProvider
    from domain.models import QuoteSnapshot

    class Universe:
        last_mode = "regular"

        def fetch(self):
            return [SimpleNamespace(
                code="000001", hot_score=80, sector="全市场", source="tencent",
                pct_change=1.0, turnover_rate=0.0,
            )]

    class Quotes:
        def __init__(self):
            self.requested = []

        def fetch(self, codes):
            self.requested = list(codes)
            return [
                QuoteSnapshot(code, code, "sh" if code.startswith("6") else "sz", 10, 10, 10, 10, 9.9,
                              1000, 100000000, 1, source="tencent")
                for code in codes
            ]

    quotes = Quotes()
    provider = DynamicHotQuoteProvider(Universe(), quotes, explicit_codes=["600664", "000001"])
    rows = provider.fetch()
    assert quotes.requested == ["000001", "600664"]
    watched = next(row for row in rows if row.code == "600664")
    assert watched.metadata["theme_watch"] is True
    assert watched.metadata["universe_source"] == "local_theme_watchlist"


def test_tencent_proxy_flow_is_explicitly_estimated():
    from data.fund_flow import TencentFundFlowProxyProvider
    from domain.models import QuoteSnapshot

    class Quotes:
        def fetch(self, codes):
            return [QuoteSnapshot("000001", "A", "sz", 11, 10, 10, 11, 9.8, 100, 1000, 10, source="tencent")]

    row = TencentFundFlowProxyProvider(quote_provider=Quotes()).fetch(["000001"])["000001"]
    assert row["flow_source"] == "tencent_quote_proxy"
    assert row["flow_quality"] == "estimated"
    assert row["flow_estimated"] is True


def test_ifind_provider_maps_live_quote_flow_concept_and_news():
    from data.ifind import IfindFeatureProvider
    from domain.models import QuoteSnapshot

    class Client:
        def call(self, server, tool, params):
            if tool == "stock_highfreq_quotes":
                return {"ok": True, "data": {"result": {"content": [{"type": "text", "text": '{"rows":[{"code":"600519","最新价":1510,"涨跌幅":1.2,"成交额":123000000,"换手率":2.1}]}' } ]}}}
            if tool == "get_stock_performance":
                return {"ok": True, "data": {"result": {"content": [{"type": "text", "text": '{"rows":[{"code":"600519","主力净流入":12000000,"主力净流入占成交额":9.8}]}' } ]}}}
            if tool == "get_stock_info":
                return {"ok": True, "data": {"result": {"content": [{"type": "text", "text": '{"rows":[{"code":"600519","所属行业":"白酒","概念":"消费、品牌"}]}' } ]}}}
            if tool == "search_news":
                return {"ok": True, "data": {"result": {"content": [{"type": "text", "text": '{"items":[{"title":"公司净利润同比增长","date":"2026-09-23"}]}' } ]}}}
            raise AssertionError(tool)

    quote = QuoteSnapshot("600519", "贵州茅台", "sh", 1500, 1490, 1495, 1510, 1480, 1000, 100000000, 0.67, source="tencent")
    row = IfindFeatureProvider(client=Client(), max_symbols=1, news_limit=1).fetch([quote])["600519"]
    assert row["ifind_quote_quality"] == "live"
    assert row["ifind_latest_price"] == 1510
    assert row["flow_quality"] == "live"
    assert row["main_net"] == 12000000
    assert row["concept_quality"] == "live"
    assert row["primary_sector"] == "白酒"
    assert row["news_quality"] == "live"
    assert row["news_score"] > 0


def test_ifind_number_parses_chinese_amount_units():
    from data.ifind import _number

    assert _number("1.2亿") == 120000000
    assert _number("8000万") == 80000000


def test_ifind_parser_supports_actual_table_and_markdown_shapes():
    from data.ifind import IfindFeatureProvider, _payload

    realtime = _payload({"data": {"result": {"content": [{"type": "text", "text": '{"data":{"tables":[["证券代码","最新价","涨跌幅"],["600519.SH","1251.24","-0.2"]]}}'}]}}})
    quote = IfindFeatureProvider._quote_fields(realtime, "600519")
    assert quote["ifind_quote_quality"] == "live"
    assert quote["ifind_latest_price"] == 1251.24

    performance = _payload({"data": {"result": {"content": [{"type": "text", "text": '{"data":{"answer":"|证券代码|主力净流入额（单位：元）|\\n|---|---|\\n|600519.SH|106470000|"}}'}]}}})
    flow = IfindFeatureProvider._performance_fields(performance, "600519")
    assert flow["flow_quality"] == "live"
    assert flow["main_net"] == 106470000


def test_ifind_performance_prefers_net_amount_over_net_rate():
    from data.ifind import IfindFeatureProvider

    raw = {"answer": "|证券代码|主力净流入率（金额）（单位：%）|主力净流入额（单位：元）|\n|---|---|---|\n|603067.SH|15.9143|2.8027亿|"}
    fields = IfindFeatureProvider._performance_fields(raw, "603067")
    assert fields["main_pct"] == 15.9143
    assert fields["main_net"] == 280270000


def test_ifind_provider_fails_closed_on_client_error():
    from data.ifind import IfindFeatureProvider
    from domain.models import QuoteSnapshot

    class Client:
        def call(self, *_args, **_kwargs):
            raise RuntimeError("invalid token")

    quote = QuoteSnapshot("000001", "平安银行", "sz", 10, 10, 10, 10, 10, 1000, 1000000, 0, source="tencent")
    row = IfindFeatureProvider(client=Client(), max_symbols=1, news_limit=1).fetch([quote])["000001"]
    assert row["ifind_quote_quality"] == "unavailable"
    assert row["ifind_performance_quality"] == "unavailable"
    assert row["ifind_concept_quality"] == "unavailable"
    assert row["news_quality"] == "unavailable"


def test_ifind_provider_does_not_copy_another_stock_row():
    from data.ifind import IfindFeatureProvider
    from domain.models import QuoteSnapshot

    class Client:
        def call(self, server, tool, params):
            if tool == "stock_highfreq_quotes":
                text = '{"rows":[{"code":"600519","最新价":1510},{"code":"000002","最新价":10}]}'
            elif tool == "get_stock_performance":
                text = '{"rows":[{"code":"600519","主力净流入":12000000},{"code":"000002","主力净流入":-10}]}'
            elif tool == "get_stock_info":
                text = '{"rows":[{"code":"600519","所属行业":"白酒"},{"code":"000002","所属行业":"地产"}]}'
            else:
                text = '{"items":[]}'
            return {"ok": True, "data": {"result": {"content": [{"type": "text", "text": text}]}}}

    quote = QuoteSnapshot("000001", "平安银行", "sz", 10, 10, 10, 10, 10, 1000, 1000000, 0, source="tencent")
    row = IfindFeatureProvider(client=Client(), max_symbols=1, news_limit=0).fetch([quote])["000001"]
    assert row["ifind_quote_quality"] == "unavailable"
    assert row["ifind_performance_quality"] == "unavailable"
    assert row["concept_quality"] == "unavailable"


def test_news_title_classification_and_summary():
    from data.news import classify_title, summarize_news

    positive = classify_title("公司中标重大订单，净利润同比增长")
    assert positive["sentiment"] == "positive"
    assert positive["news_score"] > 0
    assert "订单/中标" in positive["event_types"]

    negative = classify_title("公司收到监管函并拟减持，业绩预亏")
    assert negative["sentiment"] == "negative"
    assert negative["news_score"] < 0

    summary = summarize_news([
        {"title": "公司中标重大订单", "date": "2026-09-23"},
        {"title": "公司收到问询函", "date": "2026-09-22"},
    ])
    assert summary["news_positive_count"] == 1
    assert summary["news_negative_count"] == 1
    assert len(summary["news_events"]) == 2

    accounting = classify_title("公司关于会计政策变更的公告")
    assert accounting["sentiment"] == "neutral"
    assert "政策催化" not in accounting["event_types"]


def test_tencent_news_provider_marks_missing_capability():
    from data.news import TencentNewsProvider
    from domain.models import QuoteSnapshot

    quote = QuoteSnapshot("600519", "贵州茅台", "sh", 10, 10, 10, 10, 10, 100, 1000, 0, source="tencent")
    result = TencentNewsProvider().fetch([quote])["600519"]
    assert result["news_source"] == "tencent"
    assert result["news_quality"] == "unavailable"
    assert result["news_events"] == []


def test_news_research_provider_reads_fresh_verified_evidence(tmp_path: Path):
    from datetime import datetime, timezone
    from data.news_research import NewsResearchProvider
    from domain.models import QuoteSnapshot

    path = tmp_path / "news.jsonl"
    path.write_text(
        '{"code":"sh600519","items":[{"title":"公司中标重大订单","source":"交易所公告","url":"https://example.test/a","published_at":"2026-09-24T08:00:00+08:00","evidence_quality":"live","relevance":0.9}]}'
        + "\n"
        + '{"code":"600519","title":"过期消息","source":"媒体","url":"https://example.test/old","published_at":"2026-09-20T08:00:00+08:00","evidence_quality":"live"}\n',
        encoding="utf-8",
    )
    quote = QuoteSnapshot("600519", "贵州茅台", "sh", 10, 10, 10, 10, 10, 100, 1000, 0, source="tencent")
    provider = NewsResearchProvider(
        path,
        now=lambda: datetime(2026, 9, 24, 1, 0, tzinfo=timezone.utc),
        max_age_seconds=86400,
    )
    row = provider.fetch([quote])["600519"]
    assert row["news_quality"] == "live"
    assert row["news_live_count"] == 1
    assert len(row["news_evidence"]) == 1
    assert row["news_evidence"][0]["url"] == "https://example.test/a"


def test_news_research_provider_downgrades_unverifiable_live_record(tmp_path: Path):
    from data.news_research import NewsResearchProvider
    from domain.models import QuoteSnapshot

    path = tmp_path / "news.jsonl"
    path.write_text(
        '{"code":"600519","title":"公司发布消息","source":"未知来源","evidence_quality":"live"}\n',
        encoding="utf-8",
    )
    quote = QuoteSnapshot("600519", "贵州茅台", "sh", 10, 10, 10, 10, 10, 100, 1000, 0, source="tencent")
    row = NewsResearchProvider(path).fetch([quote])["600519"]
    assert row["news_quality"] == "cached"
    assert row["news_evidence"][0]["evidence_quality"] == "unverified"


def test_news_research_keeps_date_precision_announcement_through_next_day(tmp_path: Path):
    from datetime import datetime, timezone
    from data.news_research import NewsResearchProvider
    from domain.models import QuoteSnapshot

    path = tmp_path / "news.jsonl"
    path.write_text(
        '{"code":"600664","title":"股票交易异常波动公告","source":"巨潮资讯","url":"https://example.test/risk.pdf","published_at":"2026-09-23T00:00:00+08:00","published_precision":"date","evidence_quality":"live","sentiment":"negative","news_score":-12}\n',
        encoding="utf-8",
    )
    quote = QuoteSnapshot("600664", "哈药股份", "sh", 10, 10, 10, 10, 10, 100, 1000, 0, source="tencent")
    provider = NewsResearchProvider(
        path,
        now=lambda: datetime(2026, 9, 24, 3, 30, tzinfo=timezone.utc),
        max_age_seconds=86400,
    )
    row = provider.fetch([quote])["600664"]
    assert row["news_quality"] == "live"
    assert row["news_score"] < 0


def test_command_news_research_provider_refreshes_atomically(tmp_path: Path):
    import json
    import sys
    from data.news_research import CommandNewsResearchProvider
    from domain.models import QuoteSnapshot

    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(
        "import json, sys\n"
        "row = json.load(sys.stdin)[0]\n"
        "print(json.dumps({'code': row['code'], 'title': '公司获得订单', 'source': '公告', 'url': 'https://example.test/order', 'published_at': '2099-01-01T00:00:00+00:00', 'evidence_quality': 'live'}))\n",
        encoding="utf-8",
    )
    evidence = tmp_path / "news.jsonl"
    quote = QuoteSnapshot("600519", "贵州茅台", "sh", 10, 10, 10, 10, 10, 100, 1000, 0, source="tencent")
    provider = CommandNewsResearchProvider(
        f"{sys.executable} {wrapper}", path=evidence, max_age_seconds=0
    )
    row = provider.fetch([quote])["600519"]
    assert row["news_quality"] == "live"
    assert evidence.is_file()
    assert json.loads(evidence.read_text(encoding="utf-8"))["title"] == "公司获得订单"


def test_cninfo_announcement_source_normalizes_verified_risk_event():
    from data.cninfo_announcements import CninfoAnnouncementClient

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "announcements": [{
                    "announcementTitle": "关于收到监管函及股东拟减持的公告",
                    "announcementTime": 1790208000000,
                    "adjunctUrl": "finalpage/2026-09-24/test.PDF",
                    "announcementTypeName": "风险提示",
                }]
            }

    class Session:
        def __init__(self):
            self.request = None

        def post(self, url, **kwargs):
            self.request = (url, kwargs)
            return Response()

    session = Session()
    row = CninfoAnnouncementClient(session=session, org_map={"600519": "gssh0600519"}).fetch("600519", limit=1)[0]
    assert row["source"] == "巨潮资讯"
    assert row["evidence_type"] == "official_announcement"
    assert row["evidence_quality"] == "live"
    assert row["sentiment"] == "negative"
    assert row["news_score"] <= -28
    assert "问询/监管" in row["event_types"]
    assert session.request[1]["data"]["column"] == "sse"
    assert session.request[1]["data"]["stock"] == "600519,gssh0600519"


def test_sector_stats_count_limit_up_down_and_breadth():
    from datetime import datetime, timezone

    from data.enrichment import MarketFeatureEnricher
    from domain.models import QuoteSnapshot

    def quote(code, pct):
        return QuoteSnapshot(code, code, "sz", 10, 10, 10, 10, 10, 100, 1000000, pct, datetime.now(timezone.utc), "test")

    quotes = [quote("000001", 10.0), quote("000002", -10.0), quote("000003", 2.0)]
    MarketFeatureEnricher._attach_sector_stats(quotes)
    stats = quotes[0].metadata["sector_stats"]
    assert stats["limit_up_count"] == 1
    assert stats["limit_down_count"] == 1
    assert stats["breadth_score"] == 38.0


def test_negative_news_increases_risk_score():
    from datetime import datetime, timezone

    from domain.models import QuoteSnapshot
    from features.realtime import RealtimeFeatureBuilder

    base = dict(code="000001", name="测试", market="sz", price=10.0, pre_close=10.0, open=10.0, high=10.2, low=9.9,
                volume=1000, amount=100000000, pct_change=0.5, timestamp=datetime.now(timezone.utc), source="test")
    neutral = QuoteSnapshot(**base, metadata={"news_quality": "live", "news_score": 0})
    negative = QuoteSnapshot(**base, metadata={"news_quality": "live", "news_score": -24})
    neutral_feature = RealtimeFeatureBuilder().build([neutral])[0]
    negative_feature = RealtimeFeatureBuilder().build([negative])[0]
    assert negative_feature.risk_score > neutral_feature.risk_score
    assert "消息面偏谨慎" in negative_feature.extra["warnings"]


def test_estimated_flow_is_audit_only_and_does_not_change_sentiment_signal():
    from datetime import datetime, timezone
    from domain.models import QuoteSnapshot
    from features.realtime import RealtimeFeatureBuilder

    base = dict(
        name="测试", market="sz", price=10.0, pre_close=10.0, open=10.0,
        high=10.2, low=9.9, volume=1000, amount=100000000, pct_change=1.0,
        timestamp=datetime.now(timezone.utc), source="test",
    )
    estimated = QuoteSnapshot(code="000001", **base, metadata={"hot_score": 70, "concept_quality": "unavailable", "flow_quality": "estimated", "main_net": 90000000})
    unavailable = QuoteSnapshot(code="000002", **base, metadata={"hot_score": 70, "concept_quality": "unavailable", "flow_quality": "unavailable", "main_net": 0})
    rows = RealtimeFeatureBuilder().build([estimated, unavailable])
    assert rows[0].sentiment_score == rows[1].sentiment_score
    assert rows[0].extra["flow_signal_used"] is False


def test_limit_move_is_marked_as_execution_rejection_without_pct_band_rule():
    from datetime import datetime, timezone
    from domain.models import QuoteSnapshot
    from features.realtime import RealtimeFeatureBuilder

    quote = QuoteSnapshot(
        "000001", "涨停测试", "sz", 11, 10, 10, 11, 10, 1000, 100000000, 10,
        datetime.now(timezone.utc), "test", metadata={"quality_tier": "technical_core", "quality_score": 80},
    )
    feature = RealtimeFeatureBuilder().build([quote])[0]
    assert "接近涨停，无法按正常价格确认入场" in feature.extra["execution_reject_reasons"]


def test_semif_accepts_technical_core_when_local_evidence_is_sufficient():
    from decision.semif import SemIfDecisionProvider
    from domain.models import Recommendation

    calls = []
    provider = SemIfDecisionProvider(
        scorer=lambda row: (calls.append(row) or {"option_ids": ["allow", "review", "reject"], "probabilities": [0.9, 0.05, 0.05]})
    )
    recommendation = Recommendation(
        code="000001", name="测试", action="观察", score=82, risk_level="中", reasons=[], warnings=[],
        features={"data_quality": "technical_core", "quality_tier": "technical_core", "quality_score": 80, "risk_score": 20},
    )
    decision = provider.decide(recommendation)
    assert calls
    assert decision.raw["quality_ok"] is True
    assert decision.raw["effective_min_pass_probability"] == 0.85
    assert decision.raw["effective_min_combined_score"] == 0.8


def test_sqlite_model_call_cooldown_and_observation_stability(tmp_path: Path):
    from domain.models import Decision, Recommendation

    repository = SQLiteRepository(tmp_path / "monitor.db")
    recommendation = Recommendation("000001", "测试", "观察", 80, "中", [], [], {"risk_score": 20})
    repository.save_run([recommendation], [Decision("000001", "不推送", 0, "中", "测试", raw={"model_called": True})])
    assert repository.model_call_recent("000001", 3600) is True
    for _ in range(2):
        repository.save_run([recommendation], [])
    assert repository.observation_stable("000001", window=5, minimum=3) is True


def test_market_schedule_includes_auctions_and_closes_outside_hours():
    from datetime import datetime

    from app.market_schedule import AShareMarketSchedule, MarketSession

    schedule = AShareMarketSchedule()
    assert schedule.state_at(datetime(2026, 9, 23, 9, 20)).session == MarketSession.PRE_OPEN_AUCTION
    assert schedule.state_at(datetime(2026, 9, 23, 10, 0)).session == MarketSession.MORNING
    assert schedule.state_at(datetime(2026, 9, 23, 12, 0)).session == MarketSession.MIDDAY_BREAK
    assert schedule.state_at(datetime(2026, 9, 23, 14, 58)).session == MarketSession.CLOSING_AUCTION
    assert schedule.state_at(datetime(2026, 9, 23, 15, 2)).session == MarketSession.POST_CLOSE
    assert schedule.state_at(datetime(2026, 9, 23, 16, 0)).session == MarketSession.CLOSED
    assert schedule.state_at(datetime(2026, 9, 26, 10, 0)).session == MarketSession.CLOSED


def test_market_schedule_holiday_and_next_open():
    from datetime import date, datetime

    from app.market_schedule import AShareMarketSchedule, MarketSession

    schedule = AShareMarketSchedule(holidays={date(2026, 9, 23)})
    state = schedule.state_at(datetime(2026, 9, 23, 10, 0))
    assert state.session == MarketSession.CLOSED
    assert state.next_open.date() == date(2026, 9, 24)


def test_semif_gate_combines_model_and_baseline_and_allows_only_observe():
    from decision.semif import SemIfDecisionProvider, SemIfGateConfig
    from domain.models import Recommendation

    recommendation = Recommendation(
        code="000001",
        name="测试",
        action="观察",
        score=80.0,
        risk_level="中",
        reasons=[],
        warnings=[],
        features={"data_quality": "technical_sentiment", "risk_score": 20.0},
    )

    def scorer(row):
        assert row["options"][0]["id"] == "allow"
        return {"option_ids": ["allow", "review", "reject"], "probabilities": [0.85, 0.10, 0.05]}

    provider = SemIfDecisionProvider(
        scorer=scorer,
        config=SemIfGateConfig(model_weight=0.7, baseline_weight=0.3, min_pass_probability=0.7, min_combined_score=0.75),
    )
    decision = provider.decide(recommendation)
    assert decision.action == "重点观察"
    assert decision.raw["notification_allowed"] is True
    assert decision.raw["combined_score"] == 0.835


def test_semif_gate_fails_closed_for_low_probability_or_bad_quality():
    from decision.semif import SemIfDecisionProvider
    from domain.models import Recommendation

    recommendation = Recommendation(
        code="000001", name="测试", action="观察", score=90.0, risk_level="中", reasons=[], warnings=[],
        features={"data_quality": "realtime_proxy", "risk_score": 10.0},
    )
    provider = SemIfDecisionProvider(
        scorer=lambda row: {"option_ids": ["allow", "review", "reject"], "probabilities": [0.95, 0.03, 0.02]}
    )
    decision = provider.decide(recommendation)
    assert decision.action == "不推送"
    assert decision.raw["notification_allowed"] is False
    assert decision.raw["quality_ok"] is False


def test_semif_gate_unavailable_is_fail_closed():
    from decision.semif import SemIfDecisionProvider
    from domain.models import Recommendation

    recommendation = Recommendation(
        code="000001", name="测试", action="观察", score=90.0, risk_level="中", reasons=[], warnings=[],
        features={"data_quality": "technical_sentiment", "risk_score": 10.0},
    )
    provider = SemIfDecisionProvider(scorer=lambda row: (_ for _ in ()).throw(RuntimeError("model offline")))
    decision = provider.decide(recommendation)
    assert decision.action == "不推送"
    assert decision.raw["gate_status"] == "unavailable"
    assert decision.raw["notification_allowed"] is False


def test_pipeline_does_not_notify_when_semif_gate_rejects(tmp_path: Path):
    from decision.semif import SemIfDecisionProvider
    from notification.console import ConsoleNotifier

    repository = SQLiteRepository(tmp_path / "monitor.db")
    snapshot_store = SnapshotStore(tmp_path / "snapshots")
    provider = SemIfDecisionProvider(
        scorer=lambda row: {"option_ids": ["allow", "review", "reject"], "probabilities": [0.05, 0.15, 0.80]}
    )
    pipeline = MonitorPipeline(
        provider=FixtureProvider(Path(__file__).parent / "fixtures" / "quotes.json"),
        strategy=BaselineStrategy(min_score=0),
        decision_provider=provider,
        notifiers=[ConsoleNotifier()],
        repository=repository,
        snapshot_store=snapshot_store,
    )
    result = pipeline.run_once(["600519", "000001"])
    assert result["decisions"]
    assert all(decision.action == "不推送" for decision in result["decisions"])
    assert result["events"] == []


def test_openai_gate_uses_strict_json_and_allows_qualified_candidate():
    import json
    from types import SimpleNamespace

    from decision.openai import OpenAIDecisionProvider
    from domain.models import Recommendation

    class Response:
        output_text = json.dumps({
            "decision": "allow", "confidence": 0.9, "risk_level": "中", "rationale": "多维证据一致"
        }, ensure_ascii=False)
        model = "gpt-5.6-luna"
        id = "resp-test"
        _request_id = "req-test"

        class Usage:
            def model_dump(self, mode="json"):
                return {"total_tokens": 321}

        usage = Usage()

    class Responses:
        def __init__(self):
            self.body = {}

        def create(self, **kwargs):
            self.body = kwargs
            return Response()

    responses = Responses()
    client = SimpleNamespace(responses=responses)
    provider = OpenAIDecisionProvider(api_key="test-key", client=client)
    recommendation = Recommendation(
        code="000001", name="测试", action="观察", score=80, risk_level="中", reasons=[], warnings=[],
        features={"data_quality": "technical_sentiment", "risk_score": 20},
    )
    decision = provider.decide(recommendation)
    assert decision.action == "重点观察"
    assert decision.raw["notification_allowed"] is True
    assert decision.raw["api_request_id"] == "req-test"
    assert decision.raw["api_usage"]["total_tokens"] == 321
    assert responses.body["model"] == "gpt-5.2"
    assert responses.body["reasoning"]["effort"] == "xhigh"
    assert responses.body["text"]["format"]["strict"] is True


def test_mimo_gate_uses_opencode_compatible_chat_api_and_allows_qualified_candidate():
    import json
    from types import SimpleNamespace

    from decision.mimo import MiMoDecisionProvider
    from domain.models import Recommendation

    class Usage:
        def model_dump(self, mode="json"):
            return {"total_tokens": 123}

    class Completions:
        def __init__(self):
            self.body = {}

        def create(self, **kwargs):
            self.body = kwargs
            message = SimpleNamespace(content=json.dumps({
                "decision": "allow",
                "confidence": 0.9,
                "risk_level": "中",
                "rationale": "技术、情绪和风险证据一致",
            }, ensure_ascii=False))
            choice = SimpleNamespace(message=message, finish_reason="stop")
            return SimpleNamespace(
                model="mimo-v2.6-pro",
                choices=[choice],
                usage=Usage(),
                id="chatcmpl-test",
                _request_id="req-test",
            )

    completions = Completions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    provider = MiMoDecisionProvider(client=client)
    recommendation = Recommendation(
        code="000001", name="测试", action="观察", score=80, risk_level="中", reasons=[], warnings=[],
        features={"data_quality": "technical_sentiment", "risk_score": 20},
    )

    decision = provider.decide(recommendation)

    assert decision.action == "重点观察"
    assert decision.raw["notification_allowed"] is True
    assert decision.raw["api_model"] == "mimo-v2.6-pro"
    assert decision.raw["api_usage"]["total_tokens"] == 123
    assert completions.body["model"] == "xiaomi/mimo-v2.6-pro"
    assert completions.body["response_format"]["json_schema"]["strict"] is True
    assert completions.body["temperature"] == 0


def test_openai_gate_skips_api_when_local_precheck_rejects():
    from types import SimpleNamespace

    from decision.openai import OpenAIDecisionProvider
    from domain.models import Recommendation

    class Responses:
        def create(self, **kwargs):
            raise AssertionError("API must not be called")

    provider = OpenAIDecisionProvider(api_key="test-key", client=SimpleNamespace(responses=Responses()))
    recommendation = Recommendation(
        code="000001", name="测试", action="等待回踩", score=70, risk_level="中高", reasons=[], warnings=[],
        features={"data_quality": "technical_sentiment", "risk_score": 20},
    )
    decision = provider.decide(recommendation)
    assert decision.action == "不推送"
    assert decision.raw["gate_status"] == "precheck_reject"
    assert decision.raw["model_called"] is False


def test_feishu_cli_notifier_sends_as_bot_without_shell():
    from types import SimpleNamespace

    from domain.models import Decision, NotificationEvent, Recommendation
    from notification.feishu_cli import FeishuCliNotifier

    calls = []

    def runner(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout='{"ok":true,"data":{"message_id":"om_test"}}', stderr="")

    recommendation = Recommendation(
        code="000001", name="测试;不应执行", action="观察", score=80, risk_level="中",
        reasons=["多维信号达标"], warnings=[], features={"price": 10, "pct_change": 1, "data_quality": "technical_sentiment"},
    )
    decision = Decision("000001", "重点观察", 0.8, "中", "门禁通过")
    event = NotificationEvent("event-123", "A股实时监控提醒", "", recommendation, decision)
    notifier = FeishuCliNotifier("oc_abc123", "stock-monitor", runner=runner)
    assert notifier.send(event) is True
    command, kwargs = calls[0]
    assert command[:6] == ["lark-cli", "--profile", "stock-monitor", "im", "+messages-send", "--as"]
    assert command[command.index("--as") + 1] == "bot"
    assert command[command.index("--chat-id") + 1] == "oc_abc123"
    assert "测试;不应执行" in command[command.index("--text") + 1]
    assert "--format" not in command
    assert "shell" not in kwargs
    assert kwargs["check"] is False


def test_notification_text_contains_stock_time_reason_and_industry():
    from datetime import datetime, timezone
    from domain.models import Decision, NotificationEvent, Recommendation
    from notification.formatter import format_text

    recommendation = Recommendation(
        code="000001", name="测试科技", action="观察", score=80, risk_level="中",
        reasons=["技术面和情绪面同时达标"], warnings=["短线涨幅偏高"],
        features={
            "price": 12.3, "pct_change": 3.2, "timestamp": "2026-09-23T03:30:00+00:00",
            "industry": "电子--半导体", "sector_name": "芯片", "concepts": ["AI", "算力"],
            "news_summary": "消息面偏积极", "news_score": 16, "data_quality": "technical_sentiment",
            "market_context_summary": "大盘偏弱（上涨 2/10，平均 -1.50%）",
            "market_advice": "降低追涨频率，等待市场止跌",
        },
    )
    event = NotificationEvent(
        "event-format", "A股实时监控提醒", "", recommendation,
        Decision("000001", "重点观察", 0.82, "中", "证据一致"),
        created_at=datetime(2026, 9, 23, 4, 0, tzinfo=timezone.utc),
    )
    text = format_text(event)
    assert "推荐时间：2026-09-23 12:00:00" in text
    assert "行情时间：2026-09-23 11:30:00" in text
    assert "股票：测试科技" in text
    assert "代码：000001" in text
    assert "行业：电子--半导体" in text
    assert "板块：芯片" in text
    assert "概念：AI、算力" in text
    assert "大盘判断：大盘偏弱（上涨 2/10，平均 -1.50%）" in text
    assert "大盘建议：降低追涨频率，等待市场止跌" in text
    assert "理由：技术面和情绪面同时达标" in text


def test_market_context_detector_classifies_weak_market_proxy():
    from datetime import datetime, timezone
    from domain.models import QuoteSnapshot
    from features.market_context import MarketContextDetector

    quotes = [
        QuoteSnapshot(
            code=f"00000{index}", name=f"测试{index}", market="sz", price=10,
            pre_close=10, open=10, high=10, low=10, volume=100,
            amount=1000000, pct_change=change, timestamp=datetime.now(timezone.utc),
            source="tencent",
        )
        for index, change in enumerate([-4.0, -2.0, -1.5, -0.8, 0.2], 1)
    ]
    context = MarketContextDetector().attach(quotes)
    assert context["market_regime"] == "broad_weak"
    assert context["market_context_quality"] == "market_derived"
    assert "大盘代理偏弱" in context["market_advice"]
    assert all(quote.metadata["market_regime"] == "broad_weak" for quote in quotes)
    assert quotes[-1].metadata["market_relative_strength"] > 0


def test_feishu_cli_notifier_rejects_invalid_chat_id():
    import pytest

    from notification.feishu_cli import FeishuCliNotifier

    with pytest.raises(ValueError, match="oc_xxx"):
        FeishuCliNotifier("not-a-chat", "stock-monitor")


def test_market_theme_detector_finds_fujian_resonance_without_news(tmp_path: Path):
    import json
    from datetime import datetime, timezone

    from domain.models import QuoteSnapshot
    from features.theme import MarketThemeDetector

    groups = tmp_path / "themes.json"
    groups.write_text(json.dumps({
        "groups": [{
            "name": "福建/海峡两岸",
            "kind": "regional_theme",
            "codes": ["000592", "000753", "002029", "002264"],
            "aliases": ["海峡两岸", "福建自贸区"],
        }]
    }, ensure_ascii=False), encoding="utf-8")

    def quote(code, name, pct):
        return QuoteSnapshot(
            code, name, "sz", 10, 10, 10, 10, 10, 1000, 100000000, pct,
            datetime.now(timezone.utc), "tencent", metadata={"news_quality": "checked_no_event"},
        )

    quotes = [
        quote("000592", "平潭发展", 10.03),
        quote("000753", "漳州发展", 10.08),
        quote("002029", "七匹狼", 9.98),
        quote("002264", "新华都", 4.0),
        quote("000001", "市场对照", -1.0),
    ]
    active = MarketThemeDetector(groups, min_members=3, min_heat_score=70).attach(quotes)

    signal = next(row for row in active if row["name"] == "福建/海峡两岸")
    assert signal["evidence_type"] == "market_derived"
    assert signal["catalyst_status"] == "unverified"
    assert signal["limit_up_count"] == 3
    assert quotes[0].metadata["theme_signal_quality"] == "market_derived"
    assert "催化原因待核实" in quotes[0].metadata["theme_summary"]


def test_market_theme_detector_ignores_generic_financing_tag(tmp_path: Path):
    import json
    from datetime import datetime, timezone

    from domain.models import QuoteSnapshot
    from features.theme import MarketThemeDetector

    groups = tmp_path / "themes.json"
    groups.write_text(json.dumps({"groups": []}), encoding="utf-8")
    quotes = [
        QuoteSnapshot(
            f"00000{index}", f"测试{index}", "sz", 10, 10, 10, 10, 10, 1000, 100000000, 8,
            datetime.now(timezone.utc), "tencent",
            metadata={"concept_quality": "cached", "concepts": ["融资融券"]},
        )
        for index in range(1, 5)
    ]
    active = MarketThemeDetector(groups, min_members=3, min_heat_score=0).attach(quotes)
    assert all(row["name"] != "融资融券" for row in active)
    assert all(quote.metadata["theme_signal_quality"] == "unavailable" for quote in quotes)


def test_theme_signal_uses_bounded_sector_slot_and_supports_structure():
    from datetime import datetime, timezone

    from domain.models import QuoteSnapshot
    from features.realtime import RealtimeFeatureBuilder

    base = dict(
        name="测试", market="sz", price=10.2, pre_close=10, open=10, high=10.3, low=9.9,
        volume=1000, amount=100000000, pct_change=2, timestamp=datetime.now(timezone.utc), source="tencent",
    )
    plain = QuoteSnapshot(code="000001", **base, metadata={"hot_score": 60, "concept_quality": "unavailable"})
    themed = QuoteSnapshot(code="000002", **base, metadata={
        "hot_score": 60,
        "concept_quality": "unavailable",
        "theme_signal_quality": "market_derived",
        "theme_heat_score": 95,
        "theme_catalyst_status": "unverified",
        "theme_signals": [{"name": "测试主题", "evidence_type": "market_derived", "catalyst_status": "unverified"}],
    })
    plain_feature, themed_feature = RealtimeFeatureBuilder().build([plain, themed])
    assert themed_feature.sentiment_score > plain_feature.sentiment_score
    assert themed_feature.sentiment_score - plain_feature.sentiment_score <= 6.0
    assert themed_feature.extra["theme_signal_used"] is True
    assert themed_feature.extra["structure_votes"] == plain_feature.extra["structure_votes"] + 1


def test_theme_signal_is_archived_once_and_mimo_prompt_preserves_unknown_catalyst(tmp_path: Path):
    import json
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from data.archive import DailyMarketArchive
    from decision.mimo import MiMoDecisionProvider
    from domain.models import QuoteSnapshot, Recommendation

    signal = {"name": "福建/海峡两岸", "kind": "regional_theme", "evidence_type": "market_derived", "catalyst_status": "unverified"}
    short_signal = {
        "theme": "福建/海峡两岸", "kind": "regional_theme", "ignition_at": "2026-09-24T06:50:00+00:00",
        "phase": "confirmation", "evidence_type": "market_derived", "catalyst_status": "unverified",
    }
    quotes = [
        QuoteSnapshot(code, code, "sz", 10, 10, 10, 10, 10, 1000, 100000000, 5,
                      datetime.now(timezone.utc), "tencent", metadata={
                          "theme_signals": [signal], "short_sentiment_signals": [short_signal],
                      })
        for code in ("000592", "000753")
    ]
    target = DailyMarketArchive(tmp_path / "market_data").append(
        quotes, [], [], "run-theme", observed_at=datetime(2026, 9, 24, 10, 0)
    )
    theme_lines = (target / "theme_signals.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(theme_lines) == 1
    run = json.loads((target / "runs.jsonl").read_text(encoding="utf-8"))
    assert run["theme_signal_count"] == 1
    assert len((target / "short_term_sentiment.jsonl").read_text(encoding="utf-8").splitlines()) == 1
    assert run["short_sentiment_signal_count"] == 1

    class Completions:
        def __init__(self):
            self.body = None

        def create(self, **kwargs):
            self.body = kwargs
            content = json.dumps({"decision": "allow", "confidence": 0.9, "risk_level": "中", "rationale": "板块联动充分"})
            return SimpleNamespace(
                model="mimo-v2.6-pro", choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")],
                usage=None, id="test", _request_id="test",
            )

    completions = Completions()
    provider = MiMoDecisionProvider(client=SimpleNamespace(chat=SimpleNamespace(completions=completions)))
    recommendation = Recommendation(
        "000592", "平潭发展", "观察", 82, "中", [], [],
        {"quality_tier": "technical_enriched", "quality_score": 80, "risk_score": 20,
         "theme_signals": [signal], "news_quality": "checked_no_event"},
    )
    decision = provider.decide(recommendation)
    assert decision.action == "重点观察"
    system_prompt = completions.body["messages"][0]["content"]
    assert "缺少新闻本身不是拒绝理由" in system_prompt
    assert "不得猜测或陈述上涨原因" in system_prompt


def test_short_term_sentiment_detects_leader_then_theme_confirmation(tmp_path: Path):
    import json
    from datetime import datetime, timedelta, timezone

    from domain.models import QuoteSnapshot
    from features.short_term_sentiment import ShortTermSentimentDetector
    from features.theme import MarketThemeDetector

    groups = tmp_path / "themes.json"
    groups.write_text(json.dumps({
        "groups": [{
            "name": "创新药",
            "kind": "concept",
            "codes": ["600664", "000001", "000002", "000003"],
        }]
    }, ensure_ascii=False), encoding="utf-8")
    detector = ShortTermSentimentDetector(
        MarketThemeDetector(groups),
        state_path=tmp_path / "short-state.json",
    )
    started = datetime(2026, 9, 24, 10, 0, tzinfo=timezone.utc)
    names = {"600664": "哈药股份", "000001": "跟随甲", "000002": "跟随乙", "000003": "跟随丙"}

    def cycle(minute, changes, amounts):
        observed_at = started + timedelta(minutes=minute)
        quotes = []
        for code, pct in changes.items():
            price = 10 * (1 + pct / 100)
            quotes.append(QuoteSnapshot(
                code, names[code], "sh" if code.startswith("6") else "sz",
                price, 10, 10, price, 9.9, 1000, amounts[code], pct,
                observed_at, "tencent", metadata={},
            ))
        for index in range(2):
            quotes.append(QuoteSnapshot(
                f"00100{index}", f"市场对照{index}", "sz", 10, 10, 10, 10, 9.9,
                1000, 100 + minute * 10, 0.0, observed_at, "tencent", metadata={},
            ))
        return quotes, detector.attach(quotes, observed_at)

    cycle(0, {code: -0.5 for code in names}, {code: 100 for code in names})
    ignition_quotes, ignition = cycle(
        1,
        {"600664": 3.2, "000001": 0.1, "000002": 0.1, "000003": -0.1},
        {"600664": 300, "000001": 120, "000002": 120, "000003": 110},
    )
    assert ignition[0]["phase"] == "ignition"
    assert ignition[0]["leader"]["name"] == "哈药股份"
    assert ignition[0]["actionable"] is False
    assert ignition_quotes[0].metadata["short_sentiment_role"] == "leader"

    confirmed_quotes, confirmed = cycle(
        2,
        {"600664": 4.2, "000001": 3.1, "000002": 1.5, "000003": 0.4},
        {"600664": 600, "000001": 280, "000002": 260, "000003": 140},
    )
    signal = confirmed[0]
    assert signal["phase"] == "confirmation"
    assert signal["follower_count"] == 2
    assert signal["actionable"] is True
    assert signal["causality_status"] == "temporal_association_not_causation"
    assert confirmed_quotes[1].metadata["short_sentiment_role"] == "follower"
    assert "随后扩散并确认" in signal["summary"]
    assert (tmp_path / "short-state.json").exists()

    held_quotes, held = cycle(
        5,
        {"600664": 4.1, "000001": 3.0, "000002": 1.4, "000003": 0.5},
        {"600664": 800, "000001": 400, "000002": 380, "000003": 180},
    )
    assert held[0]["phase"] == "confirmation"
    assert held_quotes[0].metadata["short_sentiment_actionable"] is True


def test_short_term_sentiment_does_not_invent_leader_for_simultaneous_move(tmp_path: Path):
    import json
    from datetime import datetime, timedelta, timezone

    from domain.models import QuoteSnapshot
    from features.short_term_sentiment import ShortTermSentimentDetector
    from features.theme import MarketThemeDetector

    groups = tmp_path / "themes.json"
    codes = ["000001", "000002", "000003", "000004"]
    groups.write_text(json.dumps({"groups": [{"name": "同步板块", "kind": "concept", "codes": codes}]}), encoding="utf-8")
    detector = ShortTermSentimentDetector(MarketThemeDetector(groups))
    started = datetime(2026, 9, 24, 10, 0, tzinfo=timezone.utc)

    def quotes(at, pct, amount):
        return [
            QuoteSnapshot(code, code, "sz", 10, 10, 10, 10, 9.9, 1000, amount, pct,
                          at, "tencent", metadata={})
            for code in codes
        ]

    detector.attach(quotes(started, -0.5, 100), started)
    signals = detector.attach(quotes(started + timedelta(minutes=1), 2.5, 200), started + timedelta(minutes=1))
    assert signals == []


def test_short_term_sentiment_does_not_call_breadth_without_followers_diffusion(tmp_path: Path):
    import json
    from datetime import datetime, timedelta, timezone

    from domain.models import QuoteSnapshot
    from features.short_term_sentiment import ShortTermSentimentDetector
    from features.theme import MarketThemeDetector

    codes = ["000001", "000002", "000003", "000004"]
    groups = tmp_path / "themes.json"
    groups.write_text(json.dumps({"groups": [{"name": "测试主题", "kind": "concept", "codes": codes}]}), encoding="utf-8")
    detector = ShortTermSentimentDetector(MarketThemeDetector(groups))
    started = datetime(2026, 9, 24, 10, 0, tzinfo=timezone.utc)

    def rows(at, changes):
        return [
            QuoteSnapshot(code, code, "sz", 10 + pct / 10, 10, 10, 10 + pct / 10, 9.9,
                          1000, 100000000, pct, at, "tencent", metadata={})
            for code, pct in zip(codes, changes)
        ]

    detector.attach(rows(started, [-1, -1, -1, -1]), started)
    ignition = detector.attach(rows(started + timedelta(minutes=1), [3.2, 0.1, 0.1, 0.1]), started + timedelta(minutes=1))
    assert ignition[0]["phase"] == "ignition"
    next_cycle = detector.attach(rows(started + timedelta(minutes=2), [3.3, 0.2, 0.2, 0.2]), started + timedelta(minutes=2))
    assert next_cycle[0]["follower_count"] == 0
    assert next_cycle[0]["phase"] == "ignition"
    assert next_cycle[0]["actionable"] is False


def test_short_term_exhaustion_adds_risk_without_positive_sentiment():
    from datetime import datetime, timezone

    from domain.models import QuoteSnapshot
    from features.realtime import RealtimeFeatureBuilder

    base = dict(
        name="测试", market="sz", price=10, pre_close=10, open=10, high=10.5, low=9.9,
        volume=1000, amount=100000000, pct_change=1, timestamp=datetime.now(timezone.utc), source="tencent",
    )
    plain = QuoteSnapshot(code="000001", **base, metadata={})
    exhausted = QuoteSnapshot(code="000002", **base, metadata={
        "short_sentiment_quality": "market_derived",
        "short_sentiment_phase": "exhaustion",
        "short_sentiment_score": 25,
        "short_sentiment_confidence": 0.8,
        "short_sentiment_actionable": False,
    })
    plain_feature, exhausted_feature = RealtimeFeatureBuilder().build([plain, exhausted])
    assert exhausted_feature.risk_score == plain_feature.risk_score + 20
    assert exhausted_feature.extra["short_sentiment_signal_used"] is False
    assert "短线板块扩散转弱" in exhausted_feature.extra["warnings"]


def test_mimo_review_creates_manual_review_notification(tmp_path: Path):
    from domain.models import Decision, Recommendation

    class ReviewProvider:
        name = "review-test"

        def decide(self, recommendation):
            return Decision(
                code=recommendation.code,
                action="不推送",
                confidence=0.2,
                risk_level="中",
                rationale="证据不足，需人工复核",
                raw={
                    "api_decision": "review",
                    "notification_allowed": False,
                    "model_called": True,
                    "gate_status": "reject",
                },
            )

    class Strategy:
        def recommend(self, _features):
            return [Recommendation(
                code="000001",
                name="测试股票",
                action="观察",
                score=75,
                risk_level="中",
                reasons=["技术面偏强"],
                warnings=[],
                features={
                    "price": 10,
                    "pct_change": 8,
                    "timestamp": "2026-09-28T01:00:00+00:00",
                    "technical_score": 80,
                    "sentiment_score": 52,
                    "risk_score": 20,
                    "data_quality": "technical_core",
                    "quality_tier": "technical_core",
                    "news_quality": "unavailable",
                    "flow_quality": "estimated",
                    "short_sentiment_phase": "ignition",
                    "theme_signals": [],
                },
            )]

    class Recorder:
        name = "recorder"

        def __init__(self):
            self.events = []

        def send(self, event):
            self.events.append(event)
            return True

    recorder = Recorder()
    pipeline = MonitorPipeline(
        provider=FixtureProvider(Path(__file__).parent / "fixtures" / "quotes.json"),
        strategy=Strategy(),
        decision_provider=ReviewProvider(),
        notifiers=[recorder],
        repository=SQLiteRepository(tmp_path / "monitor.db"),
        snapshot_store=SnapshotStore(tmp_path / "snapshots"),
    )
    result = pipeline.run_once(["600519"])
    assert result["manual_review_events"] == 1
    assert result["notifications_sent"] == 1
    assert recorder.events[0].title == "A股人工复核提醒"
    assert "状态：人工复核" in recorder.events[0].text
    assert "人工复核建议：" in recorder.events[0].text
