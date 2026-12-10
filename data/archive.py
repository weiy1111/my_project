from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

from domain.models import QuoteSnapshot


class DailyMarketArchive:
    """Append every monitoring cycle into a local date-partitioned archive.

    The archive is deliberately JSONL: each line is self-contained, appendable
    during a trading session, and easy to replay without a database migration.
    Per-cycle immutable snapshots remain under ``data/snapshots``.
    """

    schema_version = "daily-market-archive.v1"

    def __init__(self, root: str | Path = "data/market_data") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _row(item: Any) -> dict[str, Any]:
        if hasattr(item, "to_dict"):
            return dict(item.to_dict())
        return dict(item)

    @staticmethod
    def _append(path: Path, rows: Iterable[dict[str, Any]]) -> int:
        count = 0
        with path.open("a", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
                count += 1
            stream.flush()
        return count

    @staticmethod
    def _theme_rows(quotes: Sequence[QuoteSnapshot], base: dict[str, Any]) -> list[dict[str, Any]]:
        rows = []
        seen: set[tuple[str, str]] = set()
        for quote in quotes:
            for signal in quote.metadata.get("theme_signals") or []:
                if not isinstance(signal, dict):
                    continue
                key = (str(signal.get("kind") or ""), str(signal.get("name") or ""))
                if not key[1] or key in seen:
                    continue
                seen.add(key)
                rows.append({**base, "theme_signal": dict(signal)})
        return rows

    @staticmethod
    def _short_sentiment_rows(quotes: Sequence[QuoteSnapshot], base: dict[str, Any]) -> list[dict[str, Any]]:
        rows = []
        seen: set[tuple[str, str, str]] = set()
        for quote in quotes:
            for signal in quote.metadata.get("short_sentiment_signals") or []:
                if not isinstance(signal, dict):
                    continue
                key = (
                    str(signal.get("kind") or ""),
                    str(signal.get("theme") or ""),
                    str(signal.get("ignition_at") or ""),
                )
                if not key[1] or key in seen:
                    continue
                seen.add(key)
                rows.append({**base, "short_sentiment_signal": dict(signal)})
        return rows

    def append(
        self,
        quotes: Sequence[QuoteSnapshot],
        universe: Iterable[Any],
        recommendation_inputs: Sequence[dict[str, Any]],
        run_id: str,
        metadata: dict[str, Any] | None = None,
        observed_at: datetime | None = None,
    ) -> Path:
        observed_at = observed_at or datetime.now().astimezone()
        date_key = observed_at.date().isoformat()
        target = self.root / date_key
        target.mkdir(parents=True, exist_ok=True)
        stamp = observed_at.isoformat()
        base = {"schema_version": self.schema_version, "date": date_key, "run_id": run_id, "observed_at": stamp}
        context = (metadata or {}).get("index_regime")
        if context:
            self._append(target / "index_regime.jsonl", [{**base, "index_regime": context}])

        quote_rows = [{**base, "quote": quote.to_dict()} for quote in quotes]
        universe_rows = [{**base, "universe": self._row(item)} for item in universe]
        input_rows = [{**base, "recommendation_input": dict(item)} for item in recommendation_inputs]
        news_rows = []
        for quote in quotes:
            evidence = quote.metadata.get("news_evidence") or []
            if isinstance(evidence, list):
                news_rows.extend(
                    {**base, "code": quote.code, "news_evidence": dict(item)}
                    for item in evidence
                    if isinstance(item, dict)
                )
        theme_rows = self._theme_rows(quotes, base)
        short_sentiment_rows = self._short_sentiment_rows(quotes, base)
        quote_count = self._append(target / "quotes.jsonl", quote_rows)
        universe_count = self._append(target / "universe.jsonl", universe_rows)
        input_count = self._append(target / "recommendation_input.jsonl", input_rows)
        news_count = self._append(target / "news_evidence.jsonl", news_rows)
        theme_count = self._append(target / "theme_signals.jsonl", theme_rows)
        short_sentiment_count = self._append(target / "short_term_sentiment.jsonl", short_sentiment_rows)
        self._append(target / "runs.jsonl", [{
            **base,
            "quote_count": quote_count,
            "universe_count": universe_count,
            "recommendation_input_count": input_count,
            "news_evidence_count": news_count,
            "theme_signal_count": theme_count,
            "short_sentiment_signal_count": short_sentiment_count,
            "metadata": metadata or {},
        }])
        return target
