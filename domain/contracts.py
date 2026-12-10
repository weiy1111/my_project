from __future__ import annotations

from pathlib import Path
from typing import Protocol, Sequence

from .models import Decision, FeatureSet, NotificationEvent, QuoteSnapshot, Recommendation


class QuoteProvider(Protocol):
    name: str

    def fetch(self, codes: Sequence[str]) -> list[QuoteSnapshot]: ...


class FeatureBuilder(Protocol):
    def build(self, quotes: Sequence[QuoteSnapshot]) -> list[FeatureSet]: ...


class RecommendationStrategy(Protocol):
    version: str

    def recommend(self, features: Sequence[FeatureSet]) -> list[Recommendation]: ...


class DecisionProvider(Protocol):
    name: str

    def decide(self, recommendation: Recommendation) -> Decision: ...


class Notifier(Protocol):
    name: str

    def send(self, event: NotificationEvent) -> bool: ...


class RecommendationRepository(Protocol):
    def save_run(self, recommendations: Sequence[Recommendation], decisions: Sequence[Decision]) -> None: ...

