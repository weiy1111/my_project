from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from domain.models import QuoteSnapshot

from .theme import MarketThemeDetector


class ShortTermSentimentDetector:
    """Detect leader ignition followed by theme diffusion from live snapshots.

    The result describes temporal market structure, not causality. A leader
    moving first is never treated as proof of an external catalyst.
    """

    ACTIVE_PHASES = {"diffusion", "confirmation"}

    def __init__(
        self,
        theme_detector: MarketThemeDetector,
        history_minutes: int = 20,
        min_followers: int = 2,
        ignition_return_3m: float = 2.0,
        ignition_amount_ratio: float = 1.8,
        min_confidence: float = 0.70,
        state_path: str | Path | None = None,
    ) -> None:
        self.theme_detector = theme_detector
        self.history_minutes = max(5, int(history_minutes))
        self.min_followers = max(1, int(min_followers))
        self.ignition_return_3m = max(0.5, float(ignition_return_3m))
        self.ignition_amount_ratio = max(1.0, float(ignition_amount_ratio))
        self.min_confidence = max(0.0, min(1.0, float(min_confidence)))
        self.state_path = Path(state_path) if state_path else None
        self._stock_history: dict[str, deque[dict[str, Any]]] = defaultdict(deque)
        self._theme_history: dict[str, deque[dict[str, Any]]] = defaultdict(deque)
        self._states: dict[str, dict[str, Any]] = {}
        self._load_state()

    @staticmethod
    def _time(value: Any) -> datetime:
        if isinstance(value, datetime):
            return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

    @staticmethod
    def _theme_key(kind: str, name: str) -> str:
        return f"{kind}\x1f{name}"

    @staticmethod
    def _split_theme_key(key: str) -> tuple[str, str]:
        kind, _, name = key.partition("\x1f")
        return kind, name

    @staticmethod
    def _limit_pct(code: str) -> float:
        return 19.5 if code.startswith(("3", "68")) else 9.5

    def _load_state(self) -> None:
        if self.state_path is None:
            return
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
            now = datetime.now(timezone.utc)
            cutoff = now - timedelta(minutes=self.history_minutes)
            for code, rows in (payload.get("stock_history") or {}).items():
                kept = [dict(row) for row in rows if self._time(row.get("observed_at")) >= cutoff]
                if kept:
                    self._stock_history[str(code)] = deque(kept)
            for key, rows in (payload.get("theme_history") or {}).items():
                kept = [dict(row) for row in rows if self._time(row.get("observed_at")) >= cutoff]
                if kept:
                    self._theme_history[str(key)] = deque(kept)
            for key, state in (payload.get("states") or {}).items():
                if self._time(state.get("last_seen_at")) >= cutoff:
                    self._states[str(key)] = dict(state)
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            return

    def _save_state(self) -> None:
        if self.state_path is None:
            return
        payload = {
            "schema_version": "short-term-sentiment-state.v1",
            "stock_history": {key: list(rows) for key, rows in self._stock_history.items()},
            "theme_history": {key: list(rows) for key, rows in self._theme_history.items()},
            "states": self._states,
        }
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        temporary.replace(self.state_path)

    def _prune(self, rows: deque[dict[str, Any]], observed_at: datetime) -> None:
        cutoff = observed_at - timedelta(minutes=self.history_minutes)
        while rows and self._time(rows[0]["observed_at"]) < cutoff:
            rows.popleft()

    def _prune_all(self, observed_at: datetime) -> None:
        for code, rows in list(self._stock_history.items()):
            self._prune(rows, observed_at)
            if not rows:
                self._stock_history.pop(code, None)
        for key, rows in list(self._theme_history.items()):
            self._prune(rows, observed_at)
            if not rows:
                self._theme_history.pop(key, None)
        cutoff = observed_at - timedelta(minutes=self.history_minutes)
        for key, state in list(self._states.items()):
            if self._time(state["last_seen_at"]) < cutoff:
                self._states.pop(key, None)

    def _append_stock(self, quote: QuoteSnapshot, observed_at: datetime) -> dict[str, Any]:
        rows = self._stock_history[quote.code]
        self._prune(rows, observed_at)
        if rows and self._time(rows[-1]["observed_at"]) == observed_at:
            rows.pop()
        previous_amount = float(rows[-1]["amount"]) if rows else None
        amount_delta = max(0.0, quote.amount - previous_amount) if previous_amount is not None else 0.0
        rows.append({
            "observed_at": observed_at.isoformat(),
            "pct_change": quote.pct_change,
            "price": quote.price,
            "high": quote.high,
            "amount": quote.amount,
            "amount_delta": amount_delta,
        })
        previous_rows = list(rows)[:-1]
        cutoff = observed_at - timedelta(minutes=3)
        baselines = [row for row in previous_rows if self._time(row["observed_at"]) >= cutoff]
        baseline = baselines[0] if baselines else (previous_rows[-1] if previous_rows else None)
        span_seconds = (observed_at - self._time(baseline["observed_at"])).total_seconds() if baseline else 0.0
        ret_3m = quote.pct_change - float(baseline["pct_change"]) if baseline and span_seconds >= 45 else 0.0
        prior_deltas = [float(row["amount_delta"]) for row in previous_rows[-5:] if float(row["amount_delta"]) > 0]
        amount_ratio = amount_delta / statistics.median(prior_deltas) if prior_deltas else None
        return {
            "ret_3m": round(ret_3m, 3),
            "amount_acceleration": round(amount_ratio, 3) if amount_ratio is not None else None,
            "amount_acceleration_quality": "live" if amount_ratio is not None else "warming_up",
            "near_high": quote.high > 0 and quote.price >= quote.high * 0.995,
        }

    def _pct_at_or_before(self, code: str, observed_at: datetime) -> float | None:
        rows = self._stock_history.get(code, ())
        eligible = [row for row in rows if self._time(row["observed_at"]) <= observed_at]
        return float(eligible[-1]["pct_change"]) if eligible else None

    def _prior_theme(self, key: str, observed_at: datetime, minutes: int = 5) -> dict[str, Any] | None:
        cutoff = observed_at - timedelta(minutes=minutes)
        eligible = [row for row in self._theme_history.get(key, ()) if self._time(row["observed_at"]) >= cutoff]
        return eligible[0] if eligible else None

    def _candidate_leader(
        self,
        rows: Sequence[QuoteSnapshot],
        stock_metrics: dict[str, dict[str, Any]],
    ) -> QuoteSnapshot | None:
        candidates: list[tuple[QuoteSnapshot, bool]] = []
        for quote in rows:
            metrics = stock_metrics[quote.code]
            ret_3m = float(metrics["ret_3m"])
            amount_ratio = metrics["amount_acceleration"]
            volume_confirmed = amount_ratio is not None and float(amount_ratio) >= self.ignition_amount_ratio
            if (
                ret_3m >= self.ignition_return_3m
                and metrics["near_high"]
                and (volume_confirmed or ret_3m >= self.ignition_return_3m + 1.0)
            ):
                candidates.append((quote, volume_confirmed))
        candidates.sort(
            key=lambda item: (stock_metrics[item[0].code]["ret_3m"], item[0].amount),
            reverse=True,
        )
        if not candidates:
            return None
        leader, volume_confirmed = candidates[0]
        other_returns = sorted(
            (float(stock_metrics[quote.code]["ret_3m"]) for quote in rows if quote.code != leader.code),
            reverse=True,
        )
        lead_margin = float(stock_metrics[leader.code]["ret_3m"]) - (other_returns[0] if other_returns else 0.0)
        if lead_margin < (0.3 if volume_confirmed else 0.8):
            return None
        return leader

    def _evaluate_theme(
        self,
        key: str,
        rows: Sequence[QuoteSnapshot],
        stock_metrics: dict[str, dict[str, Any]],
        observed_at: datetime,
        market_median_pct: float,
    ) -> dict[str, Any] | None:
        kind, name = self._split_theme_key(key)
        changes = [quote.pct_change for quote in rows]
        up_ratio = sum(value > 0 for value in changes) / len(changes)
        median_pct = statistics.median(changes)
        theme_excess = median_pct - market_median_pct
        strong_count = sum(value >= 3.0 for value in changes)
        limit_up_count = sum(quote.pct_change >= self._limit_pct(quote.code) for quote in rows)
        prior = self._prior_theme(key, observed_at)
        breadth_change = up_ratio - float(prior["up_ratio"]) if prior else 0.0
        median_change = median_pct - float(prior["median_pct_change"]) if prior else 0.0
        state = self._states.get(key)
        leader = self._candidate_leader(rows, stock_metrics)
        if state is None and leader is not None:
            state = {
                "leader_code": leader.code,
                "leader_name": leader.name,
                "ignition_at": observed_at.isoformat(),
                "peak_leader_pct": leader.pct_change,
                "phase": "ignition",
                "last_seen_at": observed_at.isoformat(),
            }
            self._states[key] = state
        if state is None:
            return None

        age_seconds = max(0.0, (observed_at - self._time(state["ignition_at"])).total_seconds())
        if age_seconds > self.history_minutes * 60:
            self._states.pop(key, None)
            return None
        leader_quote = next((quote for quote in rows if quote.code == state["leader_code"]), None)
        if leader_quote is None:
            return None
        state["peak_leader_pct"] = max(float(state.get("peak_leader_pct", leader_quote.pct_change)), leader_quote.pct_change)
        state["last_seen_at"] = observed_at.isoformat()
        ignition_at = self._time(state["ignition_at"])
        followers = []
        for quote in rows:
            if quote.code == leader_quote.code:
                continue
            baseline_pct = self._pct_at_or_before(quote.code, ignition_at)
            move = quote.pct_change - baseline_pct if baseline_pct is not None else 0.0
            if move >= 1.0 and float(stock_metrics[quote.code]["ret_3m"]) >= 0.8:
                followers.append({
                    "code": quote.code,
                    "name": quote.name,
                    "pct_change": quote.pct_change,
                    "return_since_ignition": round(move, 3),
                })
        followers.sort(key=lambda row: (row["return_since_ignition"], row["pct_change"]), reverse=True)
        second_leader = any(row["pct_change"] >= 3.0 for row in followers)
        leader_drawdown = float(state["peak_leader_pct"]) - leader_quote.pct_change
        previous_phase = str(state.get("phase") or "ignition")
        exhausted = leader_drawdown >= 2.0 or (prior is not None and breadth_change <= -0.20 and median_change <= -1.0)
        if previous_phase == "exhaustion":
            exhaustion_at = self._time(state.get("exhaustion_at") or observed_at)
            if (observed_at - exhaustion_at).total_seconds() <= 300:
                exhausted = True
            else:
                self._states.pop(key, None)
                return None
        required_followers = max(self.min_followers, min(5, math.ceil(len(rows) * 0.15)))
        confirmed = (
            len(followers) >= required_followers
            and up_ratio >= 0.60
            and (median_change >= 0.8 or median_pct >= 2.0)
            and theme_excess >= 0.8
            and second_leader
        )
        diffusing = (
            up_ratio >= 0.50
            and theme_excess >= 0.5
            and len(followers) >= required_followers
        )
        confirmation_held = (
            previous_phase == "confirmation"
            and up_ratio >= 0.60
            and median_pct >= 1.0
            and leader_drawdown < 1.5
        )
        diffusion_held = (
            previous_phase in self.ACTIVE_PHASES
            and up_ratio >= 0.50
            and leader_drawdown < 1.5
        )
        if exhausted:
            phase = "exhaustion"
            state.setdefault("exhaustion_at", observed_at.isoformat())
        elif confirmed or confirmation_held:
            phase = "confirmation"
        elif diffusing or diffusion_held:
            phase = "diffusion"
        else:
            phase = "ignition"
        state["phase"] = phase

        leader_metrics = stock_metrics[leader_quote.code]
        amount_ratio = leader_metrics["amount_acceleration"]
        confidence = 0.38
        confidence += min(0.20, len(followers) * 0.07)
        confidence += min(0.14, max(0.0, up_ratio - 0.5) * 0.35)
        confidence += min(0.10, max(0.0, breadth_change) * 0.35)
        confidence += min(0.08, max(0.0, theme_excess) * 0.04)
        confidence += 0.10 if second_leader else 0.0
        confidence += 0.08 if amount_ratio is not None and float(amount_ratio) >= self.ignition_amount_ratio else 0.0
        confidence += 0.08 if leader_drawdown < 1.0 else 0.0
        confidence += 0.08 if confirmation_held else 0.0
        confidence = round(max(0.0, min(1.0, confidence)), 3)
        if phase == "exhaustion":
            confidence = round(max(confidence, 0.70), 3)
            sentiment_score = 25.0
        elif phase == "confirmation":
            sentiment_score = max(75.0, min(95.0, confidence * 100.0))
        elif phase == "diffusion":
            sentiment_score = max(65.0, min(85.0, confidence * 100.0))
        else:
            sentiment_score = max(55.0, min(68.0, confidence * 100.0))

        if phase == "confirmation":
            summary = f"盘面时序显示{leader_quote.name}率先加速，{name}随后扩散并确认；催化原因待核实"
        elif phase == "diffusion":
            summary = f"盘面时序显示{leader_quote.name}率先加速，{name}正在扩散；催化原因待核实"
        elif phase == "exhaustion":
            summary = f"{name}短线扩散转弱，需防范冲高回落"
        else:
            summary = f"{leader_quote.name}出现{name}点火特征，尚待板块扩散确认"

        return {
            "signal_type": "leader_led_diffusion",
            "theme": name,
            "kind": kind,
            "phase": phase,
            "evidence_type": "market_derived",
            "causality_status": "temporal_association_not_causation",
            "catalyst_status": "unverified",
            "observed_at": observed_at.isoformat(),
            "ignition_at": state["ignition_at"],
            "age_seconds": round(age_seconds, 1),
            "leader": {
                "code": leader_quote.code,
                "name": leader_quote.name,
                "pct_change": leader_quote.pct_change,
                "return_3m": leader_metrics["ret_3m"],
                "amount_acceleration": amount_ratio,
                "amount_acceleration_quality": leader_metrics["amount_acceleration_quality"],
                "drawdown_from_peak_pct": round(leader_drawdown, 3),
            },
            "followers": followers[:8],
            "follower_count": len(followers),
            "required_follower_count": required_followers,
            "observed_member_count": len(rows),
            "up_ratio": round(up_ratio, 4),
            "breadth_change_5m": round(breadth_change, 4),
            "median_pct_change": round(median_pct, 3),
            "median_change_5m": round(median_change, 3),
            "market_median_pct_change": round(market_median_pct, 3),
            "theme_excess_pct": round(theme_excess, 3),
            "strong_count": strong_count,
            "limit_up_count": limit_up_count,
            "confidence": confidence,
            "actionable": phase in self.ACTIVE_PHASES and confidence >= self.min_confidence,
            "sentiment_score": round(sentiment_score, 2),
            "summary": summary,
        }

    def attach(
        self,
        quotes: Sequence[QuoteSnapshot],
        observed_at: datetime | None = None,
    ) -> list[dict[str, Any]]:
        if not quotes:
            return []
        observed_at = self._time(observed_at or max(quote.timestamp for quote in quotes))
        self._prune_all(observed_at)
        stock_metrics = {quote.code: self._append_stock(quote, observed_at) for quote in quotes}
        market_median_pct = statistics.median([quote.pct_change for quote in quotes])
        buckets: dict[str, list[QuoteSnapshot]] = defaultdict(list)
        memberships: dict[str, set[str]] = {}
        for quote in quotes:
            keys = {
                self._theme_key(kind, name)
                for kind, name in self.theme_detector.memberships_for(quote)
            }
            memberships[quote.code] = keys
            for key in keys:
                buckets[key].append(quote)

        signals = []
        for key, rows in buckets.items():
            if len(rows) < self.theme_detector.min_members:
                continue
            signal = self._evaluate_theme(key, rows, stock_metrics, observed_at, market_median_pct)
            if signal is not None:
                signals.append(signal)
            changes = [quote.pct_change for quote in rows]
            history = self._theme_history[key]
            self._prune(history, observed_at)
            if history and self._time(history[-1]["observed_at"]) == observed_at:
                history.pop()
            history.append({
                "observed_at": observed_at.isoformat(),
                "up_ratio": sum(value > 0 for value in changes) / len(changes),
                "median_pct_change": statistics.median(changes),
            })

        signals.sort(key=lambda row: (row["phase"] == "confirmation", row["confidence"]), reverse=True)
        by_key = {self._theme_key(row["kind"], row["theme"]): row for row in signals}
        follower_codes = {
            self._theme_key(row["kind"], row["theme"]): {item["code"] for item in row["followers"]}
            for row in signals
        }
        for quote in quotes:
            matched = [by_key[key] for key in memberships.get(quote.code, ()) if key in by_key]
            matched.sort(key=lambda row: (row["phase"] == "confirmation", row["confidence"]), reverse=True)
            quote.metadata["short_sentiment_signals"] = matched[:3]
            if not matched:
                quote.metadata["short_sentiment_quality"] = "unavailable"
                quote.metadata["short_sentiment_phase"] = "none"
                quote.metadata["short_sentiment_score"] = 50.0
                quote.metadata["short_sentiment_actionable"] = False
                quote.metadata["short_sentiment_summary"] = "未检测到龙头点火与板块扩散"
                continue
            top = matched[0]
            key = self._theme_key(top["kind"], top["theme"])
            if quote.code == top["leader"]["code"]:
                role = "leader"
            elif quote.code in follower_codes[key]:
                role = "follower"
            else:
                role = "member"
            quote.metadata["short_sentiment_quality"] = "market_derived"
            quote.metadata["short_sentiment_phase"] = top["phase"]
            quote.metadata["short_sentiment_score"] = top["sentiment_score"]
            quote.metadata["short_sentiment_confidence"] = top["confidence"]
            quote.metadata["short_sentiment_actionable"] = bool(top["actionable"])
            quote.metadata["short_sentiment_role"] = role
            quote.metadata["short_sentiment_summary"] = top["summary"]
        self._save_state()
        return signals
