from __future__ import annotations

import argparse
import json
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.config import Settings
from data.artifacts import SnapshotStore
from data.sector_cache import SectorCacheProvider
from decision.mimo import MiMoDecisionProvider
from decision.semif import SemIfGateConfig
from domain.models import NotificationEvent, QuoteSnapshot, Recommendation
from features.realtime import RealtimeFeatureBuilder
from features.short_term_sentiment import ShortTermSentimentDetector
from features.theme import MarketThemeDetector
from notification.feishu_cli import FeishuCliNotifier
from notification.formatter import format_text
from recommendation.baseline import BaselineStrategy
from scripts.backtest_intraday import _is_intraday, _quality, _rebuild_intraday


CHINA = ZoneInfo("Asia/Shanghai")
TARGETS = {
    "002119": "2026-09-24T09:42",
    "002413": "2026-09-24T09:42",
    "002285": "2026-09-24T09:35",
}


def _settings_gate(settings: Settings) -> MiMoDecisionProvider:
    config = SemIfGateConfig(
        model_weight=settings.decision_model_weight,
        baseline_weight=settings.decision_baseline_weight,
        min_pass_probability=settings.decision_min_confidence,
        min_combined_score=settings.decision_min_combined_score,
        max_risk_score=settings.decision_max_risk_score,
        temperature=settings.semif_temperature,
        require_technical_sentiment=settings.decision_require_technical_sentiment,
        min_quality_tier=settings.decision_min_quality_tier,
        min_quality_score=settings.decision_min_quality_score,
        reject_limit_move=settings.decision_reject_limit_move,
        core_min_pass_probability=settings.decision_core_min_confidence,
        core_min_combined_score=settings.decision_core_min_combined_score,
    )
    return MiMoDecisionProvider(
        model=settings.mimo_model,
        expected_model=settings.mimo_expected_model,
        api_key=settings.mimo_api_key,
        base_url=settings.mimo_base_url,
        opencode_config_path=settings.mimo_opencode_config,
        opencode_provider=settings.mimo_opencode_provider,
        timeout=settings.mimo_timeout,
        retries=settings.mimo_retries,
        max_tokens=settings.mimo_max_tokens,
        extra_headers=json.loads(settings.mimo_extra_headers_json),
        config=config,
    )


def _load_recommendations(project_root: Path, date: str) -> dict[str, Recommendation]:
    store = SnapshotStore(project_root / "data/snapshots")
    snapshots = []
    for path in sorted((project_root / "data/snapshots").glob("*/manifest.json")):
        snapshot = store.read(path.parent)
        local = snapshot.created_at.astimezone(CHINA)
        if local.date().isoformat() == date and snapshot.quotes and _is_intraday(local):
            snapshots.append(snapshot)
    snapshots.sort(key=lambda item: item.created_at)
    if not snapshots:
        raise RuntimeError(f"没有找到 {date} 的盘中快照")

    all_codes = {quote.code for snapshot in snapshots for quote in snapshot.quotes}
    concepts = SectorCacheProvider(project_root / "data/stock_sector_cache.json", 30).fetch(sorted(all_codes))
    theme = MarketThemeDetector(project_root / "data/theme_groups.json")
    short = ShortTermSentimentDetector(theme)
    builder = RealtimeFeatureBuilder()
    strategy = BaselineStrategy()
    history: dict[str, list[dict]] = defaultdict(list)
    observations: dict[str, deque[bool]] = defaultdict(lambda: deque(maxlen=5))
    last_candidate: dict[str, datetime] = {}
    found: dict[str, Recommendation] = {}

    for snapshot in snapshots:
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
            _rebuild_intraday(quote, history[quote.code])
        theme.attach(snapshot.quotes)
        short.attach(snapshot.quotes, snapshot.created_at)
        for quote in snapshot.quotes:
            _quality(quote)

        recommendations = strategy.recommend(builder.build(snapshot.quotes))
        calls_this_cycle = 0
        for recommendation in recommendations:
            observations[recommendation.code].append(recommendation.action == "观察")
            features = recommendation.features
            previous_observations = sum(list(observations[recommendation.code])[:-1])
            reject_reasons = list(features.get("execution_reject_reasons") or [])
            local_gate = (
                recommendation.action == "观察"
                and features.get("quality_tier") in {"technical_core", "technical_enriched", "technical_full", "technical_sentiment"}
                and float(features.get("quality_score", 0) or 0) >= 60
                and float(features.get("risk_score", 100) or 100) <= 45
                and not reject_reasons
                and previous_observations >= 2
                and (
                    recommendation.code not in last_candidate
                    or (snapshot.created_at - last_candidate[recommendation.code]).total_seconds() >= 1800
                )
                and calls_this_cycle < 3
            )
            local_time = snapshot.created_at.astimezone(CHINA).strftime("%Y-%m-%dT%H:%M")
            if local_gate and recommendation.code in TARGETS and local_time == TARGETS[recommendation.code]:
                found.setdefault(recommendation.code, recommendation)
                last_candidate[recommendation.code] = snapshot.created_at
                calls_this_cycle += 1
            elif local_gate:
                last_candidate[recommendation.code] = snapshot.created_at
                calls_this_cycle += 1
    return found


def _summary(recommendation: Recommendation, decision) -> dict:
    raw = decision.raw
    return {
        "code": recommendation.code,
        "name": recommendation.name,
        "simulation_time": recommendation.features.get("timestamp"),
        "price": recommendation.features.get("price"),
        "pct_change": recommendation.features.get("pct_change"),
        "score": recommendation.score,
        "technical_score": recommendation.features.get("technical_score"),
        "sentiment_score": recommendation.features.get("sentiment_score"),
        "risk_score": recommendation.features.get("risk_score"),
        "quality_tier": recommendation.features.get("quality_tier"),
        "action": decision.action,
        "notification_allowed": raw.get("notification_allowed", False),
        "pass_probability": raw.get("pass_probability"),
        "combined_score": raw.get("combined_score"),
        "rationale": decision.rationale,
        "model": raw.get("api_model"),
        "error": raw.get("error"),
    }


def run(project_root: Path, date: str, send: bool) -> dict:
    settings = Settings()
    recommendations = _load_recommendations(project_root, date)
    provider = _settings_gate(settings)
    decisions = []
    allowed = []
    for code in TARGETS:
        recommendation = recommendations.get(code)
        if recommendation is None:
            decisions.append({"code": code, "error": "未在回放门槛中找到目标候选"})
            continue
        decision = provider.decide(recommendation)
        row = _summary(recommendation, decision)
        decisions.append(row)
        if (
            decision.action == "重点观察"
            and decision.raw.get("notification_allowed") is True
            and not recommendation.features.get("execution_reject_reasons")
        ):
            allowed.append((recommendation, decision))

    sent = False
    message_id = ""
    if send and allowed:
        blocks = []
        for recommendation, decision in allowed:
            event = NotificationEvent(
                event_id=f"intraday-sim-{date}-{recommendation.code}",
                title="A股盘中模拟回测提醒",
                text="",
                recommendation=recommendation,
                decision=decision,
            )
            event.text = format_text(event)
            blocks.append(event.text)
        notifier = FeishuCliNotifier(
            chat_id=settings.feishu_chat_id,
            profile=settings.feishu_cli_profile,
            executable=settings.feishu_cli_path,
            timeout=settings.feishu_cli_timeout,
        )
        text = "\n\n".join(blocks) + "\n\n说明：以上为历史盘中模拟回测，非当前实时交易指令。"
        sent = notifier.send_text(text, f"intraday-sim-{date}-" + "-".join(sorted(row[0].code for row in allowed)))
    result = {"date": date, "targets": list(TARGETS), "decisions": decisions, "allowed_count": len(allowed), "sent": sent, "message_id": message_id}
    output = project_root / "data/market_data" / date / "mimo_intraday_simulation.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="用当天盘中快照模拟 MiMo 最终通知门禁")
    parser.add_argument("--date", default="2026-09-24")
    parser.add_argument("--no-send", action="store_true", help="只模拟，不发送飞书")
    args = parser.parse_args()
    result = run(Path(__file__).resolve().parents[1], args.date, not args.no_send)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
