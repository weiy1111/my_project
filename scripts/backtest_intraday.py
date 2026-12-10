from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict, deque
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from data.artifacts import SnapshotStore
from data.sector_cache import SectorCacheProvider
from domain.models import QuoteSnapshot
from features.realtime import RealtimeFeatureBuilder
from features.short_term_sentiment import ShortTermSentimentDetector
from features.theme import MarketThemeDetector
from recommendation.baseline import BaselineStrategy


CHINA = ZoneInfo("Asia/Shanghai")


def _local(snapshot) -> datetime:
    return snapshot.created_at.astimezone(CHINA)


def _is_intraday(local: datetime) -> bool:
    return (
        (local.hour == 9 and local.minute >= 30)
        or local.hour in {10, 11, 13, 14}
        or (local.hour == 15 and local.minute <= 5)
    )


def _rebuild_intraday(quote: QuoteSnapshot, history: list[dict]) -> None:
    prices = [float(row["price"]) for row in history]
    amounts = [float(row["amount"]) for row in history]
    deltas = [max(0.0, amounts[index] - amounts[index - 1]) for index in range(1, len(amounts))]
    weights = deltas[-len(prices[1:]):]
    total_weight = sum(weights)
    vwap = sum(price * weight for price, weight in zip(prices[1:], weights)) / total_weight if total_weight else quote.price
    ret_open = (quote.price / quote.open - 1.0) * 100.0 if quote.open > 0 else 0.0
    ret_5 = (quote.price / prices[-6] - 1.0) * 100.0 if len(prices) >= 6 and prices[-6] > 0 else 0.0
    recent = statistics.fmean(deltas[-3:]) if deltas else 0.0
    prior = statistics.fmean(deltas[:-3]) if len(deltas) > 3 else recent
    volume_ratio = recent / prior if prior > 0 else 1.0
    position = (quote.price - quote.low) / (quote.high - quote.low) if quote.high > quote.low else 0.5
    trend = 50.0 + max(-20.0, min(20.0, ret_open * 8.0))
    if quote.price >= vwap > 0:
        trend += 15.0
    if len(prices) >= 3 and prices[-1] >= prices[-2] >= prices[-3]:
        trend += 15.0
    risk = (15.0 if position >= 0.92 else 0.0) + (15.0 if ret_5 >= 3.0 else 0.0)
    risk += 15.0 if volume_ratio >= 4.0 else 0.0
    quote.metadata.update({
        "intraday_source": "archived_today_snapshots",
        "intraday_quality": "live" if len(history) >= 3 else "warming_up",
        "intraday_count": len(history),
        "intraday_trade_date": quote.timestamp.astimezone(CHINA).date().isoformat(),
        "intraday_last_time": quote.timestamp.isoformat(),
        "intraday_last_price": quote.price,
        "intraday_vwap": round(vwap, 4),
        "intraday_ret_from_open": round(ret_open, 3),
        "intraday_ret_5bars": round(ret_5, 3),
        "intraday_volume_ratio": round(volume_ratio, 3),
        "intraday_position": round(max(0.0, min(1.0, position)), 3),
        "intraday_trend_score": round(max(0.0, min(100.0, trend)), 2),
        "intraday_risk_score": round(max(0.0, min(100.0, risk)), 2),
    })


def _quality(quote: QuoteSnapshot) -> None:
    metadata = quote.metadata
    kline_live = metadata.get("kline_quality") == "live" and int(metadata.get("kline_count", 0) or 0) >= 20
    intraday_live = metadata.get("intraday_quality") == "live"
    flow_live = metadata.get("flow_quality") == "live"
    concept_valid = metadata.get("concept_quality") in {"live", "cached"}
    news_checked = metadata.get("news_quality") in {"live", "cached", "checked_no_event"}
    theme_valid = metadata.get("theme_signal_quality") == "market_derived"
    short_valid = bool(metadata.get("short_sentiment_actionable"))
    context_valid = concept_valid or theme_valid or short_valid
    missing = []
    if not kline_live:
        missing.append("daily_kline")
    if not intraday_live:
        missing.append("intraday_kline")
    if not flow_live:
        missing.append("verified_fund_flow")
    if not context_valid:
        missing.append("sector_concept")
    if not news_checked:
        missing.append("news_evidence")
    score = (
        25
        + (25 if kline_live else 0)
        + (20 if intraday_live else 0)
        + (15 if flow_live else 3 if metadata.get("flow_quality") == "estimated" else 0)
        + (8 if context_valid else 0)
        + (7 if news_checked else 0)
    )
    if quote.stale:
        tier = "invalid"
    elif kline_live and intraday_live:
        context_count = sum((flow_live, context_valid, news_checked))
        tier = "technical_full" if context_count == 3 else "technical_enriched" if context_count else "technical_core"
    else:
        tier = "realtime"
    metadata.update({"quality_tier": tier, "quality_score": score, "missing_evidence": missing, "analysis_scope": tier})


def _forward(timeline: dict[str, list[tuple[datetime, float]]], code: str, at: datetime, price: float) -> dict[str, float | None]:
    rows = timeline.get(code, [])
    output: dict[str, float | None] = {}
    for label, seconds in (("ret_5m", 300), ("ret_15m", 900), ("ret_30m", 1800)):
        target = at + timedelta(seconds=seconds)
        future = next(((stamp, value) for stamp, value in rows if stamp >= target), None)
        output[label] = round((future[1] / price - 1.0) * 100.0, 3) if future and price > 0 else None
    if rows:
        close_price = rows[-1][1]
        output["ret_to_close"] = round((close_price / price - 1.0) * 100.0, 3) if price > 0 else None
    else:
        output["ret_to_close"] = None
    return output


def run(root: Path, date: str, top: int = 25) -> dict:
    store = SnapshotStore(root)
    snapshots = []
    paths = sorted(root.glob("*/manifest.json"))
    for path in paths:
        snapshot = store.read(path.parent)
        local = _local(snapshot)
        if local.date().isoformat() == date and snapshot.quotes and _is_intraday(local):
            snapshots.append(snapshot)
    snapshots.sort(key=lambda value: value.created_at)
    if not snapshots:
        raise SystemExit(f"没有找到 {date} 的盘中快照")

    all_codes = {quote.code for snapshot in snapshots for quote in snapshot.quotes}
    concepts = SectorCacheProvider("data/stock_sector_cache.json", 30).fetch(sorted(all_codes))
    theme = MarketThemeDetector("data/theme_groups.json")
    short = ShortTermSentimentDetector(theme)
    feature_builder = RealtimeFeatureBuilder()
    strategy = BaselineStrategy()
    history: dict[str, list[dict]] = defaultdict(list)
    timeline: dict[str, list[tuple[datetime, float]]] = defaultdict(list)
    observation_history: dict[str, deque[bool]] = defaultdict(lambda: deque(maxlen=5))
    last_model_candidate: dict[str, datetime] = {}
    candidates: list[dict] = []
    signals: list[dict] = []
    cycle_count = 0

    for snapshot in snapshots:
        cycle_count += 1
        for quote in snapshot.quotes:
            quote.metadata.update(concepts.get(quote.code, {}))
            history[quote.code] = [
                row for row in history[quote.code]
                if row["observed_at"].date() == snapshot.created_at.date()
            ]
            history[quote.code].append({
                "observed_at": snapshot.created_at,
                "price": quote.price,
                "amount": quote.amount,
            })
            timeline[quote.code].append((snapshot.created_at, quote.price))
            _rebuild_intraday(quote, history[quote.code])
        theme.attach(snapshot.quotes)
        active_short = short.attach(snapshot.quotes, snapshot.created_at)
        for signal in active_short:
            if signal.get("actionable"):
                signals.append({"at": _local(snapshot).isoformat(), **signal})
        for quote in snapshot.quotes:
            _quality(quote)
        recommendations = strategy.recommend(feature_builder.build(snapshot.quotes))
        calls_this_cycle = 0
        for recommendation in recommendations:
            code = recommendation.code
            observation_history[code].append(recommendation.action == "观察")
            features = recommendation.features
            previous_observations = sum(list(observation_history[code])[:-1])
            reject_reasons = list(features.get("execution_reject_reasons") or [])
            local_gate = (
                recommendation.action == "观察"
                and features.get("quality_tier") in {"technical_core", "technical_enriched", "technical_full", "technical_sentiment"}
                and float(features.get("quality_score", 0) or 0) >= 60
                and float(features.get("risk_score", 100) or 100) <= 45
                and not reject_reasons
                and previous_observations >= 2
                and (
                    code not in last_model_candidate
                    or (snapshot.created_at - last_model_candidate[code]).total_seconds() >= 1800
                )
                and calls_this_cycle < 3
            )
            if not local_gate:
                continue
            last_model_candidate[code] = snapshot.created_at
            calls_this_cycle += 1
            candidates.append({
                "at": _local(snapshot).isoformat(),
                "timestamp": snapshot.created_at,
                "code": code,
                "name": recommendation.name,
                "price": recommendation.features.get("price"),
                "pct_change": recommendation.features.get("pct_change"),
                "score": recommendation.score,
                "technical_score": recommendation.features.get("technical_score"),
                "sentiment_score": recommendation.features.get("sentiment_score"),
                "risk_score": recommendation.features.get("risk_score"),
                "quality_tier": recommendation.features.get("quality_tier"),
                "short_phase": recommendation.features.get("short_sentiment_phase"),
                "short_role": recommendation.features.get("short_sentiment_role"),
                "short_summary": recommendation.features.get("short_sentiment_summary"),
                "forward": _forward(timeline, code, snapshot.created_at, float(recommendation.features.get("price") or 0)),
            })

    for row in candidates:
        row["forward"] = _forward(
            timeline,
            row["code"],
            row.pop("timestamp"),
            float(row.get("price") or 0),
        )
    candidates.sort(key=lambda row: row["score"], reverse=True)
    return {
        "date": date,
        "snapshot_count": len(snapshots),
        "cycle_count": cycle_count,
        "candidate_count": len(candidates),
        "candidate_stock_count": len({row["code"] for row in candidates}),
        "short_signal_count": len(signals),
        "short_signal_first": signals[:30],
        "candidates": candidates[:top],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="回放当天腾讯快照，评估分时和短线情绪候选")
    parser.add_argument("--date", default=datetime.now(CHINA).date().isoformat())
    parser.add_argument("--snapshot-dir", default="data/snapshots")
    parser.add_argument("--top", type=int, default=25)
    parser.add_argument("--output", default="", help="可选，保存回测 JSON；默认只输出到 stdout")
    args = parser.parse_args()
    result = run(Path(args.snapshot_dir), args.date, max(1, args.top))
    rendered = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.output:
        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
