from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from domain.models import Decision, Recommendation
from storage.dashboard import DashboardRepository
from storage.sqlite import SQLiteRepository
from web.dashboard import DashboardService


def _recommendation(code: str, action: str = "观察") -> Recommendation:
    return Recommendation(
        code=code,
        name="测试股票",
        action=action,
        score=82,
        risk_level="中",
        reasons=["测试理由"],
        warnings=[],
        features={"quality_tier": "technical_core", "quality_score": 80, "risk_score": 20},
    )


def test_dashboard_groups_successful_pushes_and_deduplicates_channels(tmp_path):
    repo = SQLiteRepository(tmp_path / "monitor.db")
    rec = _recommendation("000001")
    decision = Decision(
        code="000001",
        action="重点观察",
        confidence=0.9,
        risk_level="中",
        rationale="门禁通过",
        provider="test-gate",
        raw={"api_decision": "allow", "notification_allowed": True},
    )
    repo.save_run([rec], [decision])
    stamp = datetime.now(timezone.utc).isoformat()
    event_id = "event-1"
    for channel in ("console", "feishu-cli"):
        repo.record_notification(
            event_id,
            channel,
            stamp,
            True,
            code=rec.code,
            name=rec.name,
            recommendation_action=rec.action,
            decision_action=decision.action,
            decision_provider=decision.provider,
            decision_raw=decision.raw,
        )
    stocks = DashboardRepository(tmp_path / "monitor.db").stocks()
    assert len(stocks) == 1
    assert stocks[0]["category"] == "qualified"
    assert stocks[0]["push_count"] == 1
    assert stocks[0]["channels"] == ["console", "feishu-cli"]


def test_dashboard_detail_filters_daily_kline_from_first_push(tmp_path):
    repo = SQLiteRepository(tmp_path / "monitor.db")
    rec = _recommendation("000002")
    decision = Decision(
        code="000002", action="人工复核", confidence=0.5, risk_level="中高",
        rationale="证据不足", provider="test-gate", raw={"api_decision": "review"},
    )
    repo.save_run([rec], [decision])
    repo.record_notification(
        "event-2", "console", "2026-10-08T08:00:00+00:00", True,
        code=rec.code, name=rec.name, recommendation_action=rec.action,
        decision_action=decision.action, decision_provider=decision.provider,
        decision_raw=decision.raw,
    )

    class FakeKline:
        def fetch_history(self, code):
            return ([
                {"date": "2026-10-07", "open": 9, "close": 10, "high": 10, "low": 8, "volume": 1},
                {"date": "2026-10-08", "open": 10, "close": 11, "high": 11, "low": 9, "volume": 2},
            ], "fixture")

    service = DashboardService(tmp_path / "monitor.db")
    service.kline = FakeKline()
    detail = service.stock("000002")
    assert detail["stock"]["category"] == "manual_review"
    assert [row["date"] for row in detail["rows"]] == ["2026-10-08"]


@pytest.mark.parametrize("latest, expected", [(12, 20), (8, -20), (10, 0)])
def test_card_returns_keep_first_success_price_across_repeat_sends(tmp_path, latest, expected):
    repo = SQLiteRepository(tmp_path / "monitor.db")
    values = dict(code="000001", name="测试", decision_action="重点观察")
    repo.record_notification("same-event", "feishu-cli", "2026-10-08T01:30:00+00:00", False,
                             quote={"price": 5}, **values)
    repo.record_notification("same-event", "feishu-cli", "2026-10-08T02:00:00+00:00", True,
                             quote={"price": 10}, **values)
    repo.record_notification("same-event", "feishu-cli", "2026-10-09T02:00:00+00:00", True,
                             quote={"price": 11}, **values)
    service = DashboardService(tmp_path / "monitor.db")
    calls = []

    def fetch(codes):
        calls.append(codes)
        return [SimpleNamespace(code="000001", price=latest, stale=False,
                                timestamp=datetime(2026, 10, 9, 3, tzinfo=timezone.utc))]

    service.quotes = SimpleNamespace(fetch=fetch)
    stock = service.stocks()["stocks"][0]
    assert stock["first_push_price"] == 10
    assert stock["first_pushed_at"] == "2026-10-08T02:00:00+00:00"
    assert stock["return_basis"] == "first_push"
    assert stock["return_since_first_push_pct"] == expected
    assert stock["latest_price_source"] == "tencent"
    service.stocks()
    assert len(calls) == 1


def test_legacy_baseline_and_offline_prices_are_labeled(tmp_path):
    repo = SQLiteRepository(tmp_path / "monitor.db")
    rec = _recommendation("000001")
    rec.created_at = datetime(2026, 10, 8, 2, tzinfo=timezone.utc)
    rec.features.update(price=10, timestamp=rec.created_at.isoformat())
    repo.save_run([rec], [])
    repo.record_notification("event", "feishu-cli", "2026-10-08T02:00:01+00:00", True,
                             code=rec.code, name=rec.name, decision_action="重点观察")
    rec.created_at = datetime(2026, 10, 9, 2, tzinfo=timezone.utc)
    rec.features.update(price=12, timestamp=rec.created_at.isoformat())
    repo.save_run([rec], [])
    service = DashboardService(tmp_path / "monitor.db")

    def offline(codes):
        raise OSError("offline")

    service.quotes = SimpleNamespace(fetch=offline)
    stock = service.stocks()["stocks"][0]
    assert stock["return_basis"] == "earliest_retained_push"
    assert stock["return_since_first_push_pct"] == 20
    assert stock["latest_price_source"] == "recorded"
    assert stock["latest_price_at"] == rec.created_at.isoformat()


@pytest.mark.parametrize("price", [None, 0, -1, float('nan'), float('inf')])
def test_missing_or_invalid_first_price_does_not_fabricate_return(tmp_path, price):
    repo = SQLiteRepository(tmp_path / "monitor.db")
    repo.record_notification("event", "feishu-cli", "2026-10-08T02:00:00+00:00", True,
                             code="000001", decision_action="重点观察", quote={"price": price})
    service = DashboardService(tmp_path / "monitor.db")
    service.quotes = SimpleNamespace(fetch=lambda codes: [SimpleNamespace(
        code="000001", price=12, stale=False, timestamp=datetime.now(timezone.utc))])
    stock = service.stocks()["stocks"][0]
    assert stock["first_push_price"] is None
    assert stock["return_since_first_push_pct"] is None


def test_detail_scoring_keeps_push_snapshot_and_custom_gate_weights(tmp_path):
    from domain.models import FeatureSet, QuoteSnapshot
    from recommendation.baseline import BaselineStrategy

    quote = QuoteSnapshot("000001", "测试", "sz", 10, 10, 10, 10, 10, 100,
                          1e8, 0, datetime.now(timezone.utc), "fixture")
    feature = FeatureSet(quote, momentum_score=80, liquidity_score=100, risk_score=20,
                         trend_label="偏强", technical_score=80, sentiment_score=60)
    rec = BaselineStrategy().recommend([feature])[0]
    assert rec.score == 75  # 36 + 21 + 10 + 8
    repo = SQLiteRepository(tmp_path / "monitor.db")
    repo.record_notification("push", "console", "2026-10-08T02:00:00+00:00", True,
                             code=rec.code, decision_action="重点观察", decision_raw={
                                 "recommendation_snapshot": rec.to_dict(),
                                 "pass_probability": 0.9, "baseline_signal": 0.75,
                                 "combined_score": 0.81,
                                 "gate_config": {"model_weight": 0.4, "baseline_weight": 0.6},
                             })
    rec.score = 12
    rec.created_at = datetime(2026, 10, 9, tzinfo=timezone.utc)
    repo.save_run([rec], [])
    service = DashboardService(tmp_path / "monitor.db")
    service.kline = SimpleNamespace(fetch_history=lambda code: ([], "fixture"))
    scoring = service.stock("000001")["scoring"]
    assert scoring["source"] == "push_snapshot"
    assert scoring["baseline"]["total"] == 75
    assert [row["contribution"] for row in scoring["baseline"]["components"]] == [36, 21, 10, 8]
    assert scoring["gate"]["total"] == 81
    assert [row["contribution"] for row in scoring["gate"]["components"]] == [36, 45]


@pytest.mark.parametrize("has_history", [True, False])
def test_legacy_scoring_matches_before_push_and_never_uses_newer_scan(tmp_path, has_history):
    from notification.dedup import SignalDeduplicator
    from recommendation.baseline import BaselineStrategy
    from web.scoring import scoring_details

    repo = SQLiteRepository(tmp_path / "monitor.db")
    rec = _recommendation("000001")
    rec.strategy_version = BaselineStrategy.version
    rec.features.update(technical_score=80, sentiment_score=60, liquidity_score=100, risk_score=20)
    rec.score = 75
    rec.created_at = datetime(2026, 10, 8, 1, 59, tzinfo=timezone.utc)
    decision = Decision("000001", "重点观察", 0.9, "中", "测试", "fixture")
    if has_history:
        repo.save_run([rec], [])
    event_id = SignalDeduplicator().event_id(rec, decision)
    repo.record_notification(event_id, "console", "2026-10-08T02:00:00+00:00", True,
                             code=rec.code, decision_action=decision.action, decision_raw={
                                 "pass_probability": 0.9, "baseline_signal": 0.75,
                                 "combined_score": 0.81,
                             })
    rec.score = 12
    rec.created_at = datetime(2026, 10, 8, 2, 1, tzinfo=timezone.utc)
    repo.save_run([rec], [])
    stock = DashboardRepository(tmp_path / "monitor.db").stock("000001")
    scoring = scoring_details(stock)
    if has_history:
        assert scoring["source"] == "historical_match"
        assert scoring["baseline"]["total"] == 75
    else:
        assert scoring["source"] == "unavailable"
        assert scoring["baseline"] is None
        assert scoring["recorded_baseline_score"] is None
    # Missing historical weights must not silently become today's defaults.
    assert all(row["weight"] is None and row["contribution"] is None
               for row in scoring["gate"]["components"])
