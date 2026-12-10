from __future__ import annotations

import statistics
from typing import Any, Sequence

from domain.models import QuoteSnapshot


class MarketContextDetector:
    """Derive broad-market conditions from the current quote cross-section.

    The monitor's universe is a Tencent hot-stock sample rather than an
    official index constituent list, so the result is explicitly labelled as
    a market proxy and must not be presented as an index fact.
    """

    @staticmethod
    def _limit_pct(code: str) -> float:
        return 19.5 if str(code).startswith(("3", "68")) else 9.5

    @staticmethod
    def _classify(avg: float, median: float, up_ratio: float) -> tuple[str, str]:
        if avg <= -1.2 or (median <= -1.5 and up_ratio <= 0.35):
            return (
                "broad_weak",
                "大盘代理偏弱，优先防守；降低追涨频率，等待市场止跌、宽度回升和个股相对强度确认。",
            )
        if avg <= -0.5 or up_ratio < 0.42:
            return (
                "weak",
                "市场偏弱，控制仓位；只观察逆势强、承接明确且有独立板块证据的股票。",
            )
        if avg >= 1.0 and up_ratio >= 0.62:
            return (
                "broad_strong",
                "市场代理偏强，可关注板块扩散；仍需回避涨幅过高和一致性过热的个股。",
            )
        if avg >= 0.6 and up_ratio < 0.48:
            return (
                "narrow_rally",
                "市场上涨较集中，优先确认板块宽度和跟随股，避免只追单一领涨股。",
            )
        if avg >= 0.4 and up_ratio >= 0.52:
            return (
                "strong",
                "市场情绪偏积极，可观察强势板块，但仍需结合分时承接和风险分。",
            )
        if up_ratio < 0.48 or median < -0.3:
            return (
                "mixed_weak",
                "市场分化且偏弱，优先等待确认；个股走强必须明显强于市场并有独立证据。",
            )
        return (
            "mixed",
            "市场处于分化状态，优先比较个股相对市场强度、板块宽度和资金质量。",
        )

    def attach(self, quotes: Sequence[QuoteSnapshot]) -> dict[str, Any]:
        changes = [float(quote.pct_change) for quote in quotes]
        if not changes:
            context = {
                "market_context_quality": "unavailable",
                "market_context_scope": "hot_universe_proxy",
                "market_regime": "unknown",
                "market_regime_label": "市场状态未知",
                "market_advice": "暂无足够行情，暂不形成大盘判断。",
                "market_context_summary": "暂无可用横截面行情",
            }
            return context

        up_count = sum(change > 0 for change in changes)
        down_count = sum(change < 0 for change in changes)
        flat_count = len(changes) - up_count - down_count
        up_ratio = up_count / len(changes)
        avg = statistics.fmean(changes)
        median = statistics.median(changes)
        limit_up = sum(quote.pct_change >= self._limit_pct(quote.code) for quote in quotes)
        limit_down = sum(quote.pct_change <= -self._limit_pct(quote.code) for quote in quotes)
        strong_up = sum(change >= 5 for change in changes)
        deep_down = sum(change <= -5 for change in changes)
        regime, advice = self._classify(avg, median, up_ratio)
        label = {
            "broad_weak": "大盘偏弱",
            "weak": "市场偏弱",
            "mixed_weak": "市场分化偏弱",
            "mixed": "市场分化",
            "narrow_rally": "集中上涨",
            "strong": "市场偏强",
            "broad_strong": "大盘偏强",
        }.get(regime, "市场状态未知")
        context = {
            "market_context_quality": "market_derived",
            "market_context_scope": "hot_universe_proxy",
            "market_regime": regime,
            "market_regime_label": label,
            "market_advice": advice,
            "market_quote_count": len(changes),
            "market_up_count": up_count,
            "market_down_count": down_count,
            "market_flat_count": flat_count,
            "market_up_ratio": round(up_ratio, 4),
            "market_avg_pct_change": round(avg, 3),
            "market_median_pct_change": round(median, 3),
            "market_limit_up_count": limit_up,
            "market_limit_down_count": limit_down,
            "market_strong_up_count": strong_up,
            "market_deep_down_count": deep_down,
        }
        context["market_context_summary"] = (
            f"{label}（上涨 {up_count}/{len(changes)}，上涨比例 {up_ratio:.1%}，"
            f"平均 {avg:+.2f}%，中位数 {median:+.2f}%，涨停 {limit_up}，跌停 {limit_down}）"
        )
        for quote in quotes:
            quote.metadata.update(context)
            quote.metadata["market_context"] = dict(context)
            quote.metadata["market_relative_strength"] = round(quote.pct_change - median, 3)
        return context
