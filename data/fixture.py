from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from domain.models import QuoteSnapshot


class FixtureProvider:
    name = "fixture"

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def fetch(self, codes: list[str]) -> list[QuoteSnapshot]:
        rows = json.loads(self.path.read_text(encoding="utf-8"))
        wanted = {str(code).zfill(6) for code in codes}
        result = []
        for row in rows:
            row = dict(row)
            row["code"] = str(row["code"]).zfill(6)
            if row["code"] not in wanted:
                continue
            if isinstance(row.get("timestamp"), str):
                row["timestamp"] = datetime.fromisoformat(row["timestamp"])
            row.setdefault("metadata", {})
            result.append(QuoteSnapshot(**row))
        return result
