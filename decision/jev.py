from __future__ import annotations

from typing import Any, Callable

from domain.models import Decision, Recommendation


class JevDecisionProvider:
    """Adapter seam for a Jev SDK/API.

    The callable is intentionally injected. This keeps vendor-specific auth,
    HTTP and schema details out of the monitor core until the actual Jev API is
    selected and validated.
    """

    name = "jev"

    def __init__(self, decide_fn: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        self.decide_fn = decide_fn

    def decide(self, recommendation: Recommendation) -> Decision:
        request = {
            "state": recommendation.to_dict(),
            "questions": [
                {"name": "risk_flag", "type": "Noul"},
                {"name": "action", "type": "Choice", "options": ["重点观察", "等待回踩", "人工复核", "不推送"]},
                {"name": "risk_level", "type": "Score", "scale": ["低", "中", "中高", "高"]},
            ],
        }
        raw = self.decide_fn(request)
        action = str(raw.get("action", "人工复核"))
        if action not in {"重点观察", "等待回踩", "人工复核", "不推送"}:
            action = "人工复核"
        try:
            confidence = max(0.0, min(1.0, float(raw.get("confidence", 0.0))))
        except (TypeError, ValueError):
            confidence = 0.0
        return Decision(
            code=recommendation.code,
            action=action,
            confidence=confidence,
            risk_level=str(raw.get("risk_level", recommendation.risk_level)),
            rationale=str(raw.get("rationale", "Jev decision")),
            provider=self.name,
            raw=raw,
        )

