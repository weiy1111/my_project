from __future__ import annotations

import hashlib
import time

from domain.models import Decision, Recommendation


class SignalDeduplicator:
    def __init__(self, cooldown_seconds: int = 1800) -> None:
        self.cooldown_seconds = cooldown_seconds
        self._last_sent: dict[str, float] = {}

    def event_id(self, recommendation: Recommendation, decision: Decision) -> str:
        raw = f"{recommendation.code}|{decision.action}|{recommendation.strategy_version}"
        return hashlib.sha256(raw.encode()).hexdigest()[:20]

    def _key(self, recommendation: Recommendation, decision: Decision, channel: str = "") -> str:
        return f"{self.event_id(recommendation, decision)}|{channel}" if channel else self.event_id(recommendation, decision)

    def allow(self, recommendation: Recommendation, decision: Decision, channel: str = "") -> bool:
        """Reserve a notification slot; failed sends must call release()."""
        key = self._key(recommendation, decision, channel)
        now = time.time()
        last = self._last_sent.get(key, 0.0)
        if now - last < self.cooldown_seconds:
            return False
        self._last_sent[key] = now
        return True

    def release(self, recommendation: Recommendation, decision: Decision, channel: str = "") -> None:
        """Allow a failed notification to be retried on the next cycle."""
        self._last_sent.pop(self._key(recommendation, decision, channel), None)
