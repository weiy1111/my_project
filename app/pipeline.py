from __future__ import annotations

from collections import Counter
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from data.artifacts import SnapshotStore
from data.archive import DailyMarketArchive
from domain.models import Decision, MarketSnapshot, NotificationEvent, QuoteSnapshot, Recommendation
from features.realtime import RealtimeFeatureBuilder
from features.index_regime import compact_context
from app.market_schedule import AShareMarketSchedule
from notification.dedup import SignalDeduplicator
from notification.formatter import format_text
from recommendation.baseline import BaselineStrategy
from storage.sqlite import SQLiteRepository

logger = logging.getLogger(__name__)


class MonitorPipeline:
    def __init__(self, provider, strategy=None, decision_provider=None, notifiers=None, repository=None, cooldown_seconds=1800, snapshot_store=None, enricher=None, archive_store=None, model_cooldown_seconds=1800, model_max_calls_per_cycle=3, model_stability_window=5, model_stability_minimum=3, index_regime_provider=None, etf_regime_provider=None, breadth_path=None):
        self.provider = provider
        self.features = RealtimeFeatureBuilder()
        self.strategy = strategy or BaselineStrategy()
        self.decision_provider = decision_provider
        self.notifiers = list(notifiers or [])
        self.repository = repository or SQLiteRepository()
        self.dedup = SignalDeduplicator(cooldown_seconds)
        self.snapshot_store = snapshot_store or SnapshotStore()
        self.enricher = enricher
        self.archive_store = archive_store
        self.index_regime_provider = index_regime_provider
        self.etf_regime_provider = etf_regime_provider
        self.breadth_path = Path(breadth_path) if breadth_path else None
        self._last_index_context = None
        self._index_saved_at = None
        self.model_cooldown_seconds = max(0, int(model_cooldown_seconds))
        self.model_max_calls_per_cycle = max(0, int(model_max_calls_per_cycle))
        self.model_stability_window = max(1, int(model_stability_window))
        self.model_stability_minimum = max(1, int(model_stability_minimum))

    def _notify_daily_index_crosses(self, context: dict) -> int:
        """Send one Feishu alert when today's unfinished daily KDJ crosses up.

        The provider calculates this from the current daily OHLC bar. It is
        deliberately separate from the 60-minute signal and is persisted in
        the existing notification table for retry and de-duplication.
        """
        sent = 0
        if not context or not context.get("indexes"):
            return sent
        notifiers = [item for item in self.notifiers
                     if getattr(item, "name", "") in {"feishu", "feishu-cli"}
                     and callable(getattr(item, "send_text", None))]
        if not notifiers:
            return sent
        for code, row in context["indexes"].items():
            provisional = row.get("daily_provisional") or {}
            if provisional.get("quality") != "provisional" or not provisional.get("golden_cross"):
                continue
            trade_date = str(provisional.get("date") or "")[:10]
            if not trade_date:
                continue
            event_id = f"index-daily-golden:{code}:{trade_date}"
            name = row.get("name") or code
            text = (
                "指数日线金叉盘中预估（尚未收盘）\n"
                f"指数：{name}\n"
                f"代码：{code}\n"
                f"交易日：{trade_date}\n"
                f"收盘预估点数：{float(provisional.get('close', 0)):.2f}\n"
                f"日线 K/D/J：{float(provisional.get('k', 0)):.2f} / "
                f"{float(provisional.get('d', 0)):.2f} / {float(provisional.get('j', 0)):.2f}\n"
                f"前一日 K/D：{float(provisional.get('previous_k', 0)):.2f} / "
                f"{float(provisional.get('previous_d', 0)):.2f}\n"
                "说明：这是盘中日线预估，收盘前可能变化；收盘后以确认日线结果为准。"
            )
            for notifier in notifiers:
                channel = str(getattr(notifier, "name", type(notifier).__name__))
                if self.repository.notification_recent(event_id, channel, 86400):
                    continue
                success = False
                try:
                    success = bool(notifier.send_text(text, event_id))
                except Exception:
                    logger.exception("daily index golden-cross notification failed: %s", channel)
                self.repository.record_notification(
                    event_id,
                    channel,
                    datetime.now(timezone.utc).isoformat(),
                    success,
                    code=code,
                    name=name,
                    recommendation_action="指数日线预估金叉",
                    decision_action="盘中预估",
                    decision_provider="index-kdj",
                    decision_raw={"timeframe": "daily", "quality": "provisional", "trade_date": trade_date},
                    quote=provisional,
                )
                if success:
                    sent += 1
        return sent

    def _notify_daily_etf_crosses(self) -> int:
        """Notify Feishu once for each ETF's low-level daily golden cross."""
        notifiers = [item for item in self.notifiers
                     if getattr(item, "name", "") in {"feishu", "feishu-cli"}
                     and callable(getattr(item, "send_text", None))]
        if not notifiers or self.etf_regime_provider is None:
            return 0
        try:
            payload = self.etf_regime_provider.fetch()
        except Exception:
            logger.exception("ETF regime refresh failed")
            return 0
        sent = 0
        for row in payload.get("etfs", []):
            # bottom_confirmed is produced by the same KDJ rules as the ETF
            # chart. Prefer today's provisional bar when it has crossed;
            # otherwise notify a newly confirmed closed daily bar.
            provisional = row.get("daily_provisional") or {}
            confirmed = row if row.get("quality") == "fresh" and row.get("bottom_confirmed") else None
            candidate = provisional if provisional.get("bottom_confirmed") else confirmed
            if not candidate:
                continue
            trade_date = str(candidate.get("date") or "")[:10]
            if not trade_date:
                continue
            provisional_flag = candidate is provisional
            event_id = f"etf-daily-golden:{row.get('code')}:{trade_date}"
            name, code, sector = row.get("name", row.get("code")), row.get("code"), row.get("sector", "")
            text = (
                f"ETF日线低位金叉{'盘中预估' if provisional_flag else '已收盘确认'}\n"
                f"ETF：{name}\n代码：{code}\n板块：{sector}\n交易日：{trade_date}\n"
                f"价格：{float(candidate.get('close', 0)):.3f}\n"
                f"日线 K/D/J：{float(candidate.get('k', 0)):.2f} / "
                f"{float(candidate.get('d', 0)):.2f} / {float(candidate.get('j', 0)):.2f}\n"
                f"前一日 K/D：{float(candidate.get('previous_k', 0)):.2f} / "
                f"{float(candidate.get('previous_d', 0)):.2f}\n"
                "说明：低位区域后的日线 K 上穿 D；盘中预估可能变化，收盘后以确认结果为准。"
            )
            for notifier in notifiers:
                channel = str(getattr(notifier, "name", type(notifier).__name__))
                if self.repository.notification_recent(event_id, channel, 86400):
                    continue
                success = False
                try:
                    success = bool(notifier.send_text(text, event_id))
                except Exception:
                    logger.exception("daily ETF golden-cross notification failed: %s", channel)
                self.repository.record_notification(
                    event_id, channel, datetime.now(timezone.utc).isoformat(), success,
                    code=code, name=name, recommendation_action="ETF日线低位金叉",
                    decision_action="盘中预估" if provisional_flag else "收盘确认",
                    decision_provider="etf-kdj",
                    decision_raw={"timeframe": "daily", "quality": "provisional" if provisional_flag else "fresh", "trade_date": trade_date, "sector": sector},
                    quote=candidate,
                )
                if success:
                    sent += 1
        return sent

    def _read_breadth(self) -> dict:
        if not self.breadth_path:
            return {}
        try:
            payload = json.loads(self.breadth_path.with_suffix(".breadth.json").read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return {}

    def _notify_index_advice(self, context: dict | None = None) -> int:
        """Send Feishu alerts for a new actionable index observation.

        Advice is intentionally sent only for the two actionable states (small
        position trial or position reduction). The event key includes the
        trading date, provisional/confirmed quality and direction, so a 30
        minute refresh cannot repeatedly spam the group while a confirmed
        close can still be reported after an intraday estimate.
        """
        # Import lazily: data.index_regime imports app.market_schedule, while
        # app.__init__ exposes this pipeline. A module-level import here would
        # create a cycle during dashboard/test startup.
        from features.index_advice import index_advice

        context = context or self._last_index_context
        if not context or not context.get("indexes"):
            return 0
        notifiers = [item for item in self.notifiers
                     if getattr(item, "name", "") in {"feishu", "feishu-cli"}
                     and callable(getattr(item, "send_text", None))]
        if not notifiers:
            return 0
        schedule = getattr(self.index_regime_provider, "schedule", None) or AShareMarketSchedule()
        now = datetime.now(schedule.timezone)
        breadth = self._read_breadth()
        sent = 0
        for code, row in context.get("indexes", {}).items():
            advice = index_advice(row, breadth, now, schedule)
            action = str(advice.get("action") or "")
            if "小仓试仓" in action:
                direction, title = "buy", "指数买入观察"
            elif "减仓" in action:
                direction, title = "sell", "指数卖出/减仓观察"
            else:
                continue
            trade_date = str((row.get("daily_provisional") or {}).get("date")
                             if advice.get("quality") == "provisional"
                             else advice.get("daily_date") or row.get("date") or "")[:10]
            if not trade_date or advice.get("quality") not in {"fresh", "provisional"}:
                continue
            quality = str(advice.get("quality"))
            signal = (row.get("daily_provisional") or {}) if quality == "provisional" else row
            signal = signal if signal.get("k") is not None else row
            event_id = f"index-advice:{code}:{trade_date}:{quality}:{direction}"
            levels = advice.get("levels") or {}
            number = lambda value, digits=2: f"{float(value):.{digits}f}" if isinstance(value, (int, float)) else "--"
            name = row.get("name") or code
            reasons = "；".join(str(item) for item in (advice.get("reasons") or [])[:4])
            text = (
                f"{title}{'（盘中预估）' if quality == 'provisional' else '（收盘确认）'}\n"
                f"指数：{name}\n代码：{code}\n交易日：{trade_date}\n"
                f"当前点位：{number(advice.get('price'))}\n"
                f"行情时间：{advice.get('price_at') or '--'}\n"
                f"价格来源：{advice.get('price_source') or advice.get('source') or '--'}\n"
                f"{'日线预估' if quality == 'provisional' else '日线'} K/D/J：{number(signal.get('k'))} / {number(signal.get('d'))} / {number(signal.get('j'))}\n"
                f"收盘RSI14（{advice.get('daily_date') or '--'}）：{number((row.get('technical') or {}).get('latest', {}).get('rsi14'))}\n"
                f"建议：{action}\n"
                f"买入观察支撑：{number(levels.get('support'))} 点\n"
                f"MA5/MA10确认位：{number(levels.get('confirmation'))} 点\n"
                f"反弹压力：{number(levels.get('resistance'))} 点\n"
                f"失效参考：{number(levels.get('invalidation'))} 点\n"
                f"依据：{reasons or '综合指标条件满足'}\n"
                "说明：这是指数观察提示，不是 ETF 价格或自动交易指令；盘中预估收盘前可能变化。"
            )
            for notifier in notifiers:
                channel = str(getattr(notifier, "name", type(notifier).__name__))
                if self.repository.notification_recent(event_id, channel, 86400):
                    continue
                success = False
                try:
                    success = bool(notifier.send_text(text, event_id))
                except Exception:
                    logger.exception("index advice notification failed: %s", channel)
                self.repository.record_notification(
                    event_id, channel, datetime.now(timezone.utc).isoformat(), success,
                    code=code, name=name, recommendation_action=action,
                    decision_action=title, decision_provider="index-advice",
                    decision_raw={"quality": quality, "trade_date": trade_date,
                                  "direction": direction, "levels": levels},
                    quote={"code": code, "name": name, "price": advice.get("price"),
                           "k": row.get("k"), "d": row.get("d"), "j": row.get("j")},
                )
                if success:
                    sent += 1
        return sent

    def refresh_index_context(self):
        if self.index_regime_provider is None:
            return None
        try:
            context = self.index_regime_provider.fetch()
            self._last_index_context = context
            stamp = context["observed_at"]
            if stamp != self._index_saved_at:
                self.repository.save_market_context(context, stamp)
                self._index_saved_at = stamp
            self._notify_daily_index_crosses(context)
            self._notify_daily_etf_crosses()
            self._notify_index_advice(context)
            return compact_context(context)
        except Exception:
            logger.exception("index context refresh failed")
            return {"state": "unavailable", "label": "指数更新失败", "quality": "unavailable", "indexes": {}}

    def run_once(self, codes: Sequence[str] | None = None) -> dict:
        context = self.refresh_index_context()
        requested_codes = list(codes or [])
        quotes = self.provider.fetch(requested_codes)
        # The breadth sidecar is updated by the universe scan above. Recheck
        # advice after that scan so a new market-wide TRIN/breadth snapshot is
        # available for the current cycle's Feishu alert.
        self._notify_index_advice()
        universe = list(getattr(self.provider, "last_universe", []) or [])
        if self.enricher:
            quotes = self.enricher.enrich(quotes, universe)
        if context:
            for quote in quotes:
                quote.metadata["index_regime"] = context
        if not universe:
            universe = [
                {
                    "code": quote.code,
                    "name": quote.name,
                    "price": quote.price,
                    "pct_change": quote.pct_change,
                    "amount": quote.amount,
                    "source": quote.source,
                }
                for quote in quotes
            ]
        snapshot_path = self.snapshot_store.write(
            quotes,
            universe,
            metadata={
                "requested_codes": requested_codes,
                "input_mode": "explicit_codes" if requested_codes else "dynamic_hot_universe",
                "provider": getattr(self.provider, "name", type(self.provider).__name__),
                "market_mode": getattr(self.provider, "last_mode", "regular"),
                "index_regime": context,
            },
        )
        snapshot = self.snapshot_store.read(snapshot_path)
        archive_path = None
        if self.archive_store:
            archive_path = self.archive_store.append(
                snapshot.quotes,
                snapshot.universe,
                snapshot.recommendation_inputs,
                snapshot.run_id,
                metadata=snapshot.metadata,
            )
        result = self._evaluate(snapshot)
        result["snapshot"] = snapshot
        result["snapshot_path"] = snapshot_path
        result["archive_path"] = archive_path
        return result

    def run_from_snapshot(self, path) -> dict:
        """Re-run recommendation/decision against a persisted input artifact."""
        snapshot = self.snapshot_store.read(path)
        result = self._evaluate(snapshot)
        result["snapshot"] = snapshot
        result["snapshot_path"] = snapshot_path = path
        return result

    def _evaluate(self, snapshot: MarketSnapshot) -> dict:
        # Recommendation consumes the explicit handoff artifact. The fallback
        # keeps older snapshots readable after the artifact schema evolves.
        quotes = [
            QuoteSnapshot.from_dict(item["quote"])
            for item in snapshot.recommendation_inputs
            if isinstance(item, dict) and isinstance(item.get("quote"), dict)
        ] or snapshot.quotes
        feature_rows = self.features.build(quotes)
        recommendations = self.strategy.recommend(feature_rows)
        decisions: list[Decision] = []
        events: list[NotificationEvent] = []
        notifications_sent = 0
        manual_review_events = 0
        model_calls = 0
        for recommendation in recommendations:
            remote_model = bool(getattr(self.decision_provider, "uses_remote_model", False))
            if remote_model and recommendation.action == "观察":
                # Run the provider's local hard gate before consuming model
                # cooldown or per-cycle API budget. A candidate that cannot
                # reach the model must not make later candidates look budgeted.
                precheck_fn = getattr(self.decision_provider, "precheck", None)
                if callable(precheck_fn):
                    precheck = precheck_fn(recommendation)
                    if not (
                        precheck.get("quality_ok")
                        and precheck.get("risk_ok")
                        and precheck.get("recommendation_ok")
                        and not precheck.get("reject_reasons")
                    ):
                        decision = self.decision_provider.decide(recommendation)
                        decisions.append(decision)
                        continue
                if self.repository.model_call_recent(recommendation.code, self.model_cooldown_seconds):
                    decision = self.decision_provider.cooldown_decision(recommendation, "model_cooldown")
                    decisions.append(decision)
                    continue
                if model_calls >= self.model_max_calls_per_cycle:
                    decision = self.decision_provider.cooldown_decision(recommendation, "cycle_budget_exhausted")
                    decisions.append(decision)
                    continue
                if not self.repository.observation_stable(
                    recommendation.code, self.model_stability_window, self.model_stability_minimum - 1
                ):
                    decision = self.decision_provider.cooldown_decision(recommendation, "observation_not_stable")
                    decisions.append(decision)
                    continue
                model_calls += 1
            decision = self.decision_provider.decide(recommendation)
            decisions.append(decision)
            manual_review = decision.raw.get("api_decision") == "review"
            if decision.action in {"不推送"} and not manual_review:
                continue
            event_id = self.dedup.event_id(recommendation, decision)
            event = NotificationEvent(
                event_id=event_id,
                title="A股人工复核提醒" if manual_review else "A股实时监控提醒",
                text="",
                recommendation=recommendation,
                decision=decision,
            )
            event.text = format_text(event)
            events.append(event)
            if manual_review:
                manual_review_events += 1
            for notifier in self.notifiers:
                channel = str(getattr(notifier, "name", type(notifier).__name__))
                if self.repository.notification_recent(event_id, channel, self.dedup.cooldown_seconds):
                    continue
                if not self.dedup.allow(recommendation, decision, channel):
                    continue
                try:
                    success = notifier.send(event)
                except Exception:
                    logger.exception("notification failed: %s", notifier.name)
                    success = False
                self.repository.record_notification(
                    event_id,
                    notifier.name,
                    datetime.now(timezone.utc).isoformat(),
                    success,
                    code=recommendation.code,
                    name=recommendation.name,
                    recommendation_action=recommendation.action,
                    decision_action=decision.action,
                    decision_provider=decision.provider,
                    decision_raw={**decision.raw, "recommendation_snapshot": recommendation.to_dict()},
                    quote=recommendation.features,
                )
                if success:
                    notifications_sent += 1
                else:
                    self.dedup.release(recommendation, decision, channel)
        self.repository.save_run(recommendations, decisions)
        decision_status = Counter(
            str(decision.raw.get("gate_status", decision.action)) for decision in decisions
        )
        recommendation_status = Counter(item.action for item in recommendations)
        return {
            "quotes": quotes,
            "recommendations": recommendations,
            "decisions": decisions,
            "events": events,
            "notifications_sent": notifications_sent,
            "manual_review_events": manual_review_events,
            "recommendation_status": dict(recommendation_status),
            "decision_status": dict(decision_status),
            "model_calls": sum(1 for decision in decisions if decision.raw.get("model_called") is True),
        }
