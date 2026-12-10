from __future__ import annotations

import json
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

from domain.models import QuoteSnapshot


DEFAULT_IGNORED_TAGS = {
    "融资融券", "转融券标的", "沪股通", "深股通", "富时罗素概念",
    "基金重仓", "机构重仓", "社保重仓", "QFII重仓", "MSCI概念",
}


class MarketThemeDetector:
    """Detect market-implied sector/theme resonance without inventing catalysts."""

    def __init__(
        self,
        config_path: str | Path = "data/theme_groups.json",
        min_members: int = 3,
        min_heat_score: float = 70.0,
    ) -> None:
        self.config_path = Path(config_path)
        self.min_members = max(2, int(min_members))
        self.min_heat_score = max(0.0, min(100.0, float(min_heat_score)))
        self.groups, configured_ignored = self._load_config()
        self.ignored_tags = DEFAULT_IGNORED_TAGS | configured_ignored
        self._previous_pct: dict[str, float] = {}

    def _load_config(self) -> tuple[list[dict[str, Any]], set[str]]:
        try:
            payload = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return [], set()
        groups = []
        for row in payload.get("groups", []):
            if not isinstance(row, dict) or not str(row.get("name") or "").strip():
                continue
            groups.append({
                "name": str(row["name"]).strip(),
                "kind": str(row.get("kind") or "configured"),
                "aliases": {str(value).strip() for value in row.get("aliases", []) if str(value).strip()},
                "codes": {str(value).strip()[-6:] for value in row.get("codes", []) if str(value).strip()},
            })
        ignored = {str(value).strip() for value in payload.get("ignored_tags", []) if str(value).strip()}
        return groups, ignored

    @staticmethod
    def _limit_pct(code: str) -> float:
        return 19.5 if code.startswith(("3", "68")) else 9.5

    @staticmethod
    def _tags(quote: QuoteSnapshot) -> set[str]:
        metadata = quote.metadata
        return {
            str(value).strip()
            for value in [*(metadata.get("concepts") or []), *(metadata.get("sector_labels") or [])]
            if str(value).strip()
        }

    def _memberships(self, quote: QuoteSnapshot) -> set[tuple[str, str]]:
        metadata = quote.metadata
        tags = self._tags(quote)
        memberships: set[tuple[str, str]] = set()
        grouped_aliases: set[str] = set()
        for group in self.groups:
            if quote.code in group["codes"] or tags.intersection(group["aliases"]):
                memberships.add((group["kind"], group["name"]))
                grouped_aliases.update(group["aliases"])
        if metadata.get("concept_quality") in {"live", "cached"}:
            memberships.update(
                ("concept", tag)
                for tag in tags
                if tag not in self.ignored_tags and tag not in grouped_aliases
            )
            industry = str(metadata.get("primary_sector") or metadata.get("industry") or "").strip()
            if industry and industry not in {"其他", "未分类", "腾讯未提供", "腾讯未提供板块"}:
                memberships.add(("industry", industry))
            region = str(metadata.get("regional_sector") or "").strip()
            if region:
                memberships.add(("region", region))
        return memberships

    def memberships_for(self, quote: QuoteSnapshot) -> set[tuple[str, str]]:
        """Expose normalized memberships to other market-derived detectors."""
        return self._memberships(quote)

    def attach(self, quotes: Sequence[QuoteSnapshot]) -> list[dict[str, Any]]:
        buckets: dict[tuple[str, str], list[QuoteSnapshot]] = defaultdict(list)
        memberships: dict[str, set[tuple[str, str]]] = {}
        for quote in quotes:
            memberships[quote.code] = self._memberships(quote)
            for key in memberships[quote.code]:
                buckets[key].append(quote)

        market_avg = statistics.fmean([quote.pct_change for quote in quotes]) if quotes else 0.0
        active: list[dict[str, Any]] = []
        for (kind, name), rows in buckets.items():
            if len(rows) < self.min_members:
                continue
            changes = [quote.pct_change for quote in rows]
            up_count = sum(change > 0 for change in changes)
            strong_count = sum(change >= 3 for change in changes)
            limit_up_count = sum(quote.pct_change >= self._limit_pct(quote.code) for quote in rows)
            limit_down_count = sum(quote.pct_change <= -self._limit_pct(quote.code) for quote in rows)
            acceleration = [
                quote.pct_change - self._previous_pct[quote.code]
                for quote in rows
                if quote.code in self._previous_pct
            ]
            count = len(rows)
            up_ratio = up_count / count
            strong_ratio = strong_count / count
            avg_change = statistics.fmean(changes)
            avg_excess = avg_change - market_avg
            avg_acceleration = statistics.fmean(acceleration) if acceleration else 0.0
            heat = (
                35.0
                + up_ratio * 20.0
                + strong_ratio * 15.0
                + max(-15.0, min(25.0, avg_excess * 5.0))
                + min(24.0, limit_up_count * 6.0)
                + max(-10.0, min(10.0, avg_acceleration * 5.0))
                - min(20.0, limit_down_count * 5.0)
            )
            heat = round(max(0.0, min(100.0, heat)), 2)
            is_active = (
                heat >= self.min_heat_score
                and up_ratio >= 0.60
                and avg_excess >= 1.0
                and (strong_count >= 2 or limit_up_count >= 1)
            )
            if not is_active:
                continue
            leaders = sorted(rows, key=lambda quote: (quote.pct_change, quote.amount), reverse=True)[:5]
            active.append({
                "name": name,
                "kind": kind,
                "evidence_type": "market_derived",
                "catalyst_status": "unverified",
                "heat_score": heat,
                "observed_member_count": count,
                "up_count": up_count,
                "up_ratio": round(up_ratio, 4),
                "strong_count": strong_count,
                "strong_ratio": round(strong_ratio, 4),
                "limit_up_count": limit_up_count,
                "limit_down_count": limit_down_count,
                "avg_pct_change": round(avg_change, 3),
                "market_avg_pct_change": round(market_avg, 3),
                "excess_pct_change": round(avg_excess, 3),
                "avg_acceleration": round(avg_acceleration, 3),
                "acceleration_quality": "live" if acceleration else "unavailable",
                "leaders": [
                    {"code": quote.code, "name": quote.name, "pct_change": quote.pct_change, "amount": quote.amount}
                    for quote in leaders
                ],
            })

        active.sort(key=lambda row: (row["heat_score"], row["limit_up_count"], row["avg_pct_change"]), reverse=True)
        active_by_key = {(row["kind"], row["name"]): row for row in active}
        for quote in quotes:
            signals = [active_by_key[key] for key in memberships.get(quote.code, ()) if key in active_by_key]
            signals.sort(key=lambda row: row["heat_score"], reverse=True)
            signals = signals[:5]
            quote.metadata["theme_signals"] = signals
            quote.metadata["theme_signal_quality"] = "market_derived" if signals else "unavailable"
            quote.metadata["theme_heat_score"] = signals[0]["heat_score"] if signals else 50.0
            quote.metadata["theme_catalyst_status"] = "unverified" if signals else "unavailable"
            quote.metadata["theme_summary"] = (
                "行情检测到" + "、".join(row["name"] for row in signals[:3]) + "共振；催化原因待核实"
                if signals else "未检测到显著板块共振"
            )
        self._previous_pct = {quote.code: quote.pct_change for quote in quotes}
        return active
