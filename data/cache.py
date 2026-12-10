from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from domain.models import QuoteSnapshot


class QuoteCache:
    def __init__(self, path: str | Path = "data/quotes.json") -> None:
        self.path = Path(path)

    def save(self, quotes: Iterable[QuoteSnapshot]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = []
        for quote in quotes:
            row = asdict(quote)
            row["timestamp"] = quote.timestamp.isoformat()
            payload.append(row)
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def load(self) -> list[QuoteSnapshot]:
        if not self.path.exists():
            return []
        rows = json.loads(self.path.read_text(encoding="utf-8"))
        result = []
        for row in rows:
            row["timestamp"] = datetime.fromisoformat(row["timestamp"])
            row["stale"] = True
            row.setdefault("metadata", {})
            result.append(QuoteSnapshot(**row))
        return result


class FallbackProvider:
    name = "fallback"

    def __init__(self, primary, fallback, cache: QuoteCache) -> None:
        self.primary = primary
        self.fallback = fallback
        self.cache = cache

    def fetch(self, codes: list[str]) -> list[QuoteSnapshot]:
        try:
            quotes = self.primary.fetch(codes)
            if quotes:
                self.cache.save(quotes)
                return quotes
        except Exception:
            pass
        if self.fallback is not None and self.fallback is not self.primary:
            try:
                quotes = self.fallback.fetch(codes)
                if quotes:
                    self.cache.save(quotes)
                    return quotes
            except Exception:
                pass
        wanted = {str(code).zfill(6) for code in codes}
        return [quote for quote in self.cache.load() if quote.code in wanted]
