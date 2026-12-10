from datetime import datetime, timezone

import pytest

from decision.semif import SemIfDecisionProvider
from domain.models import QuoteSnapshot
from features.realtime import RealtimeFeatureBuilder
from recommendation.baseline import BaselineStrategy
from storage.dashboard import DashboardRepository
from storage.sqlite import SQLiteRepository
from web.scoring import scoring_details


def quote(**updates):
    values = dict(code="000001", name="测试", market="sz", price=10.2, pre_close=10,
                  open=10, high=10.5, low=9.5, volume=1000, amount=2e8, pct_change=2,
                  timestamp=datetime.now(timezone.utc), source="fixture")
    values.update(updates)
    return QuoteSnapshot(**values)


def trace_rows(feature):
    return {row["key"]: row for group in feature.extra["raw_score_trace"]["groups"] for row in group["steps"]}


@pytest.mark.parametrize("metadata, expected", [
    ({}, 63.70),  # 60 * .55 + 70 * .25 + 66 * .20
    ({"intraday_trend_score": 80, "intraday_quality": "live"}, 69.40),
    ({"intraday_trend_score": 80, "intraday_quality": "cached"}, 63.70),
    ({"kline_trend_score": 90, "kline_count": 20}, 82.11),
    ({"kline_trend_score": 90, "kline_count": 19}, 63.70),
    ({"kline_trend_score": 90, "kline_count": 20,
      "intraday_trend_score": 80, "intraday_quality": "live"}, 83.82),
])
def test_technical_trace_tracks_actual_fallbacks_and_two_stage_blending(metadata, expected):
    feature = RealtimeFeatureBuilder().build([quote(metadata=metadata)])[0]
    rows = trace_rows(feature)
    assert feature.technical_score == expected
    assert round(rows["daily"]["result"], 2) == expected
    assert rows["position"]["result"] == pytest.approx(0.7)
    assert rows["direction"]["result"] == pytest.approx(2)
    assert rows["liquidity"]["result"] == 40


def test_trace_distinguishes_neutral_fallback_from_real_flow():
    estimated, live = RealtimeFeatureBuilder().build([
        quote(metadata={"flow_quality": "estimated", "main_net": 1e7}),
        quote(metadata={"flow_quality": "live", "main_net": 1e7}),
    ])
    rows = trace_rows(estimated)
    assert rows["flow"]["result"] == 50
    assert "中性50分" in rows["flow"]["note"]
    assert rows["breadth"]["result"] == 50
    assert rows["news"]["result"] == 50
    assert trace_rows(live)["flow"]["result"] == 90
    assert live.sentiment_score - estimated.sentiment_score == pytest.approx(8.8)
    assert round(rows["sentiment_total"]["result"], 2) == estimated.sentiment_score


def test_risk_trace_shows_additions_caps_and_safety_inversion():
    feature = RealtimeFeatureBuilder().build([quote(
        pct_change=9, high=12, low=9, stale=True, metadata={
            "kline_risk_score": 100, "intraday_risk_score": 100,
            "flow_quality": "live", "main_net": -1e6, "news_quality": "live", "news_score": -20,
            "short_sentiment_phase": "exhaustion", "sector_stats": {"stock_count": 3, "up_ratio": 0.2},
        })])[0]
    rows = trace_rows(feature)
    assert rows["rise_risk"]["result"] == 35
    assert rows["daily_risk"]["result"] == 35
    assert rows["minute_risk"]["result"] == 20
    assert rows["fall_risk"]["result"] == 0
    assert rows["risk_total"]["inputs"]["未封顶风险合计"] == 205
    assert rows["risk_total"]["result"] == feature.risk_score == 100
    assert rows["safety"]["result"] == 0


def test_raw_trace_persists_in_push_snapshot_but_not_model_prompt(tmp_path):
    feature = RealtimeFeatureBuilder().build([quote()])[0]
    rec = BaselineStrategy().recommend([feature])[0]
    before = rec.to_dict()
    prompt = SemIfDecisionProvider()._request(rec)
    assert "raw_score_trace" not in prompt["state"]["recommendation"]["features"]
    assert rec.to_dict() == before
    repo = SQLiteRepository(tmp_path / "monitor.db")
    repo.record_notification("test", "console", rec.created_at.isoformat(), True, code=rec.code,
                             decision_raw={"recommendation_snapshot": rec.to_dict()})
    detail = scoring_details(DashboardRepository(tmp_path / "monitor.db").stock(rec.code))
    assert detail["raw_scores"]["recorded"] is True
    assert detail["raw_scores"]["groups"] == feature.extra["raw_score_trace"]["groups"]


def test_legacy_records_get_reference_formulas_without_fabricated_results():
    detail = scoring_details({"latest": {"sent_at": "2026-10-08", "recommendation": {
        "features": {"technical_score": 72, "risk_score": 0},
    }}})
    assert detail["raw_scores"]["recorded"] is False
    assert detail["raw_scores"]["groups"][0]["total"] == 72
    assert detail["raw_scores"]["groups"][3]["total"] == 0
    for group in detail["raw_scores"]["groups"]:
        for row in group["steps"]:
            assert row["formula"]
            assert row["result"] is None
