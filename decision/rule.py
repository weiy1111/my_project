from __future__ import annotations

from domain.models import Decision, Recommendation

from .base import BaseDecisionProvider


class RuleDecisionProvider(BaseDecisionProvider):
    name = "rule-v1"

    def decide(self, recommendation: Recommendation) -> Decision:
        if recommendation.warnings and "行情不是实时数据" in recommendation.warnings:
            action = "人工复核"
            confidence = 0.35
            rationale = "行情数据为缓存，禁止直接形成自动化信号"
        elif recommendation.action == "观察" and recommendation.score >= 68 and recommendation.risk_level == "中":
            action = "重点观察"
            confidence = min(0.9, recommendation.score / 100)
            rationale = "基线评分、趋势和风险约束均达到重点观察条件"
        elif recommendation.action == "等待回踩":
            action = "等待回踩"
            confidence = min(0.75, recommendation.score / 100)
            rationale = "候选有一定强度，但不追高，等待价格确认"
        else:
            action = "不推送"
            confidence = min(0.8, max(0.2, recommendation.score / 100))
            rationale = "未达到低误报实时提醒门槛"
        return Decision(
            code=recommendation.code,
            action=action,
            confidence=round(confidence, 4),
            risk_level=recommendation.risk_level,
            rationale=rationale,
            provider=self.name,
        )

