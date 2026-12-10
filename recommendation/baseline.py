from __future__ import annotations

from typing import Sequence

from domain.models import FeatureSet, Recommendation


class BaselineStrategy:
    version = "baseline-v2-tech-sentiment"
    SCORE_COMPONENTS = (
        ("technical_score", "技术面", 0.45),
        ("sentiment_score", "情绪面", 0.35),
        ("liquidity_score", "流动性", 0.10),
        ("risk_score", "风险安全分（100－风险分）", 0.10),
    )

    @classmethod
    def score_breakdown(cls, features: dict) -> dict:
        components = []
        for key, label, weight in cls.SCORE_COMPONENTS:
            value = float(features[key])
            if key == "risk_score":
                value = 100.0 - value
            components.append({
                "key": key, "label": label, "weight": weight,
                "score": value, "contribution": value * weight,
            })
        return {"version": cls.version, "components": components,
                "total": round(sum(row["contribution"] for row in components), 2)}

    def __init__(self, min_score: float = 62.0) -> None:
        self.min_score = min_score

    def recommend(self, features: Sequence[FeatureSet]) -> list[Recommendation]:
        result = []
        for item in features:
            breakdown = self.score_breakdown({key: getattr(item, key) for key, _, _ in self.SCORE_COMPONENTS})
            score = sum(row["contribution"] for row in breakdown["components"])
            reasons = [
                f"技术分 {item.technical_score:.1f}",
                f"情绪分 {item.sentiment_score:.1f}",
                f"趋势{item.trend_label}",
            ]
            if item.extra.get("news_quality") == "live":
                reasons.append(str(item.extra.get("news_summary") or "消息面已纳入"))
            if item.extra.get("theme_signal_quality") == "market_derived":
                reasons.append(str(item.extra.get("theme_summary") or "行情检测到板块共振；催化原因待核实"))
            if item.extra.get("short_sentiment_signal_used"):
                reasons.append(str(item.extra.get("short_sentiment_summary") or "短线情绪扩散已确认"))
            if item.extra.get("market_regime") in {"broad_strong", "strong", "narrow_rally"}:
                reasons.append(str(item.extra.get("market_context_summary") or "市场环境偏强"))
            warnings = list(item.extra.get("warnings", []))
            if item.liquidity_score < 15:
                warnings.append("成交额偏低")
            if item.data_quality == "stale":
                warnings.append("行情不是实时数据")
            elif item.data_quality == "realtime_proxy":
                warnings.append("技术/情绪分为实时代理，未含历史K线和新闻")
            elif item.data_quality == "technical_sentiment":
                reasons.append("已纳入历史K线、资金流、板块和消息面")

            if item.data_quality == "stale":
                action = "人工复核"
                risk_level = "高"
                reasons.append("数据质量不足，禁止直接形成实时推荐")
            elif item.risk_score >= 55:
                action = "等待回踩"
                risk_level = "高" if item.risk_score >= 70 else "中高"
                reasons.append("风险分过高，等待分时和价格进一步确认")
            elif (
                score >= self.min_score
                and item.technical_score >= 55
                and item.sentiment_score >= 50
                and item.risk_score < 45
                and item.trend_label in {"偏强", "强势承接", "修复中", "震荡偏强"}
            ):
                action = "观察"
                risk_level = "中"
                reasons.append("技术面、分时结构和情绪面同时达到观察门槛")
            elif score >= 48 and item.risk_score < 75:
                action = "等待回踩"
                risk_level = "中高"
                reasons.append("技术面或情绪面确认不足")
            else:
                action = "不追高"
                risk_level = "高" if item.risk_score >= 55 else "中"
                warnings.append("未通过低误报推荐门槛")
            result.append(Recommendation(
                code=item.quote.code,
                name=item.quote.name,
                action=action,
                score=round(score, 2),
                risk_level=risk_level,
                reasons=reasons,
                warnings=list(dict.fromkeys(warnings)),
                features={**item.to_dict(), "score_breakdown": breakdown},
                strategy_version=self.version,
            ))
        return sorted(result, key=lambda value: value.score, reverse=True)
