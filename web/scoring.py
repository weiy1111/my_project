"""Present recorded scores without replacing historical weights with settings."""
from __future__ import annotations

import math

from recommendation.baseline import BaselineStrategy
from features.score_trace import ScoreTrace


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
        return parsed if math.isfinite(parsed) else None
    except (TypeError, ValueError):
        return None


def scoring_details(stock: dict) -> dict:
    event = stock["latest"]
    recommendation = event.get("recommendation") or {}
    features = recommendation.get("features") or {}
    raw = event.get("decision_raw") or {}
    baseline = features.get("score_breakdown")
    # Only this known strategy version can be reconstructed from stored inputs.
    if not baseline and recommendation.get("strategy_version") == BaselineStrategy.version:
        values = {key: number(features.get(key)) for key, _, _ in BaselineStrategy.SCORE_COMPONENTS}
        if all(value is not None for value in values.values()):
            baseline = BaselineStrategy.score_breakdown(values)
    if baseline:
        baseline = {**baseline, "total": number(recommendation.get("score"))}
    config = raw.get("gate_config") or {}
    components = []
    for key, label, weight_key in (
        ("pass_probability", "模型放行分（放行概率 × 100）", "model_weight"),
        ("baseline_signal", "本地策略分", "baseline_weight"),
    ):
        value, weight = number(raw.get(key)), number(config.get(weight_key))
        score = value * 100 if value is not None else None
        components.append({"label": label, "weight": weight, "score": score,
                           "contribution": score * weight if score is not None and weight is not None else None})
    combined = number(raw.get("combined_score"))
    threshold = number(raw.get("effective_min_combined_score", config.get("effective_min_combined_score")))
    probability_threshold = number(raw.get("effective_min_pass_probability", config.get("effective_min_pass_probability")))
    trace = features.get("raw_score_trace")
    recorded_trace = isinstance(trace, dict) and bool(trace.get("groups"))
    return {
        "source": stock.get("scoring_source", "unavailable"),
        "pushed_at": event["sent_at"],
        "evaluated_at": recommendation.get("created_at"),
        "strategy_version": recommendation.get("strategy_version"),
        "baseline": baseline,
        "raw_scores": {
            "recorded": recorded_trace,
            "groups": trace["groups"] if recorded_trace else ScoreTrace().groups(
                {key: number(features.get(key)) for key, _, _ in BaselineStrategy.SCORE_COMPONENTS},
                recorded=False,
            ),
        },
        "recorded_baseline_score": number(recommendation.get("score")),
        "risk_score": number(features.get("risk_score")),
        "quality_score": number(features.get("quality_score", raw.get("quality_score"))),
        "index_regime": features.get("index_regime"),
        "gate": {"components": components, "total": combined * 100 if combined is not None else None,
                 "threshold": threshold * 100 if threshold is not None else None,
                 "probability_threshold": probability_threshold * 100 if probability_threshold is not None else None},
    }
