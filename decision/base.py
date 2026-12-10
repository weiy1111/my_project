from __future__ import annotations

from abc import ABC, abstractmethod

from domain.models import Decision, Recommendation


class BaseDecisionProvider(ABC):
    name = "base"

    @abstractmethod
    def decide(self, recommendation: Recommendation) -> Decision:
        raise NotImplementedError

