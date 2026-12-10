from __future__ import annotations

from domain.models import Decision, Recommendation


class MockDecisionProvider:
    name = "mock"

    def decide(self, recommendation: Recommendation) -> Decision:
        return Decision(
            code=recommendation.code,
            action="重点观察" if recommendation.score >= 50 else "不推送",
            confidence=0.5,
            risk_level=recommendation.risk_level,
            rationale="Mock decision provider",
            provider=self.name,
        )

