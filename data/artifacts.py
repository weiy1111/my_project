from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from domain.models import MarketSnapshot, QuoteSnapshot


class SnapshotStore:
    """Persist and read the versioned handoff between data and recommendation.

    Each monitoring cycle is immutable and contains a manifest plus JSONL
    records. JSONL keeps the artifact inspectable and streamable without
    adding a dataframe dependency; SQLite remains the queryable history store.
    """

    schema_version = "market-snapshot.v1"
    recommendation_input_schema = "recommendation-input.v1"

    def __init__(self, root: str | Path = "data/snapshots") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def write(
        self,
        quotes: Sequence[QuoteSnapshot],
        universe: Iterable[Any] = (),
        metadata: dict[str, Any] | None = None,
        run_id: str | None = None,
    ) -> Path:
        run_id = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        target = self.root / run_id
        if target.exists():
            raise FileExistsError(f"snapshot already exists: {target}")
        temporary = self.root / f".{run_id}.{uuid.uuid4().hex}.tmp"
        temporary.mkdir(parents=True, exist_ok=False)
        try:
            quote_path = temporary / "quotes.jsonl"
            with quote_path.open("w", encoding="utf-8") as stream:
                for quote in quotes:
                    stream.write(json.dumps(quote.to_dict(), ensure_ascii=False) + "\n")

            universe_rows = []
            for item in universe:
                if hasattr(item, "to_dict"):
                    item = item.to_dict()
                universe_rows.append(dict(item))
            universe_path = temporary / "universe.jsonl"
            with universe_path.open("w", encoding="utf-8") as stream:
                for item in universe_rows:
                    stream.write(json.dumps(item, ensure_ascii=False) + "\n")

            universe_by_code = {str(item.get("code", "")): item for item in universe_rows}
            recommendation_inputs = []
            for quote in quotes:
                recommendation_inputs.append({
                    "schema_version": self.recommendation_input_schema,
                    "code": quote.code,
                    "quote": quote.to_dict(),
                    "universe": universe_by_code.get(quote.code, {}),
                    "metadata": metadata or {},
                })
            recommendation_path = temporary / "recommendation_input.jsonl"
            with recommendation_path.open("w", encoding="utf-8") as stream:
                for item in recommendation_inputs:
                    stream.write(json.dumps(item, ensure_ascii=False) + "\n")

            news_path = temporary / "news_evidence.jsonl"
            news_count = 0
            with news_path.open("w", encoding="utf-8") as stream:
                for quote in quotes:
                    evidence = quote.metadata.get("news_evidence") or []
                    if not isinstance(evidence, list):
                        continue
                    for item in evidence:
                        if isinstance(item, dict):
                            stream.write(json.dumps({"code": quote.code, "news_evidence": item}, ensure_ascii=False) + "\n")
                            news_count += 1

            theme_path = temporary / "theme_signals.jsonl"
            theme_count = 0
            seen_themes: set[tuple[str, str]] = set()
            with theme_path.open("w", encoding="utf-8") as stream:
                for quote in quotes:
                    for signal in quote.metadata.get("theme_signals") or []:
                        if not isinstance(signal, dict):
                            continue
                        key = (str(signal.get("kind") or ""), str(signal.get("name") or ""))
                        if not key[1] or key in seen_themes:
                            continue
                        seen_themes.add(key)
                        stream.write(json.dumps({"theme_signal": signal}, ensure_ascii=False) + "\n")
                        theme_count += 1

            short_sentiment_path = temporary / "short_term_sentiment.jsonl"
            short_sentiment_count = 0
            seen_short_signals: set[tuple[str, str, str]] = set()
            with short_sentiment_path.open("w", encoding="utf-8") as stream:
                for quote in quotes:
                    for signal in quote.metadata.get("short_sentiment_signals") or []:
                        if not isinstance(signal, dict):
                            continue
                        key = (
                            str(signal.get("kind") or ""),
                            str(signal.get("theme") or ""),
                            str(signal.get("ignition_at") or ""),
                        )
                        if not key[1] or key in seen_short_signals:
                            continue
                        seen_short_signals.add(key)
                        stream.write(json.dumps({"short_sentiment_signal": signal}, ensure_ascii=False) + "\n")
                        short_sentiment_count += 1

            created_at = datetime.now(timezone.utc)
            manifest = {
                "schema_version": self.schema_version,
                "run_id": run_id,
                "created_at": created_at.isoformat(),
                "quote_count": len(quotes),
                "universe_count": len(universe_rows),
                "files": {
                    "quotes": "quotes.jsonl",
                    "universe": "universe.jsonl",
                    "recommendation_input": "recommendation_input.jsonl",
                    "news_evidence": "news_evidence.jsonl",
                    "theme_signals": "theme_signals.jsonl",
                    "short_term_sentiment": "short_term_sentiment.jsonl",
                },
                "recommendation_input_count": len(recommendation_inputs),
                "news_evidence_count": news_count,
                "theme_signal_count": theme_count,
                "short_sentiment_signal_count": short_sentiment_count,
                "metadata": metadata or {},
            }
            (temporary / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(temporary, target)
        except Exception:
            for path in temporary.glob("*"):
                path.unlink(missing_ok=True)
            temporary.rmdir()
            raise
        return target

    def read(self, path: str | Path) -> MarketSnapshot:
        location = Path(path)
        if location.is_file():
            location = location.parent
        manifest = json.loads((location / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("schema_version") != self.schema_version:
            raise ValueError(f"unsupported snapshot schema: {manifest.get('schema_version')}")
        quotes = []
        with (location / manifest["files"]["quotes"]).open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    quotes.append(QuoteSnapshot.from_dict(json.loads(line)))
        universe = []
        with (location / manifest["files"]["universe"]).open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    universe.append(json.loads(line))
        recommendation_inputs = []
        recommendation_file = manifest.get("files", {}).get("recommendation_input")
        if recommendation_file and (location / recommendation_file).exists():
            with (location / recommendation_file).open(encoding="utf-8") as stream:
                for line in stream:
                    if line.strip():
                        recommendation_inputs.append(json.loads(line))
        else:
            # Backward compatibility for snapshots created before this file.
            universe_by_code = {str(item.get("code", "")): item for item in universe}
            recommendation_inputs = [
                {
                    "schema_version": "legacy",
                    "code": quote.code,
                    "quote": quote.to_dict(),
                    "universe": universe_by_code.get(quote.code, {}),
                    "metadata": manifest.get("metadata", {}),
                }
                for quote in quotes
            ]
        return MarketSnapshot(
            run_id=str(manifest["run_id"]),
            created_at=datetime.fromisoformat(manifest["created_at"]),
            quotes=quotes,
            universe=universe,
            recommendation_inputs=recommendation_inputs,
            metadata=dict(manifest.get("metadata") or {}),
        )

    def latest(self) -> Path | None:
        candidates = [item for item in self.root.iterdir() if item.is_dir() and not item.name.startswith(".")]
        return max(candidates, key=lambda item: item.name) if candidates else None
