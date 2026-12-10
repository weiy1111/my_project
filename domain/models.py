from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class QuoteSnapshot:
    code: str
    name: str
    market: str
    price: float
    pre_close: float
    open: float
    high: float
    low: float
    volume: int
    amount: float
    pct_change: float
    timestamp: datetime = field(default_factory=utc_now)
    source: str = "unknown"
    stale: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["timestamp"] = self.timestamp.isoformat()
        return value

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "QuoteSnapshot":
        row = dict(value)
        timestamp = row.get("timestamp")
        if isinstance(timestamp, str):
            row["timestamp"] = datetime.fromisoformat(timestamp)
        row.setdefault("metadata", {})
        return cls(**row)


@dataclass(slots=True)
class MarketSnapshot:
    """Immutable input contract handed from ingestion to recommendation."""

    run_id: str
    created_at: datetime
    quotes: list[QuoteSnapshot]
    universe: list[dict[str, Any]]
    recommendation_inputs: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class FeatureSet:
    quote: QuoteSnapshot
    momentum_score: float
    liquidity_score: float
    risk_score: float
    trend_label: str
    technical_score: float = 0.0
    sentiment_score: float = 0.0
    data_quality: str = "live"
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.quote.code,
            "name": self.quote.name,
            "market": self.quote.market,
            "price": self.quote.price,
            "pre_close": self.quote.pre_close,
            "pct_change": self.quote.pct_change,
            "amount": self.quote.amount,
            "source": self.quote.source,
            "stale": self.quote.stale,
            "timestamp": self.quote.timestamp.isoformat(),
            "momentum_score": self.momentum_score,
            "liquidity_score": self.liquidity_score,
            "risk_score": self.risk_score,
            "trend_label": self.trend_label,
            "technical_score": self.technical_score,
            "sentiment_score": self.sentiment_score,
            "data_quality": self.data_quality,
            **self.extra,
        }


@dataclass(slots=True)
class Recommendation:
    code: str
    name: str
    action: str
    score: float
    risk_level: str
    reasons: list[str]
    warnings: list[str]
    features: dict[str, Any]
    strategy_version: str = "baseline-v1"
    created_at: datetime = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["created_at"] = self.created_at.isoformat()
        return value


@dataclass(slots=True)
class Decision:
    code: str
    action: str
    confidence: float
    risk_level: str
    rationale: str
    provider: str = "rule"
    raw: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["created_at"] = self.created_at.isoformat()
        return value


@dataclass(slots=True)
class NotificationEvent:
    event_id: str
    title: str
    text: str
    recommendation: Recommendation
    decision: Decision
    created_at: datetime = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "title": self.title,
            "text": self.text,
            "recommendation": self.recommendation.to_dict(),
            "decision": self.decision.to_dict(),
            "created_at": self.created_at.isoformat(),
        }
