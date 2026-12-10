from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from .concepts import TencentConceptProvider
from .normalizer import normalize_code


class SectorCacheProvider:
    """Reuse slowly changing industry/concept metadata without repeated API calls."""

    def __init__(
        self,
        path: str | Path = "data/stock_sector_cache.json",
        max_age_days: int = 30,
        upstream=None,
    ) -> None:
        self.path = Path(path)
        self.max_age = timedelta(days=max(1, int(max_age_days)))
        self.upstream = upstream or TencentConceptProvider()

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return {}
        rows = payload.get("stocks", payload) if isinstance(payload, dict) else {}
        return {normalize_code(code): dict(row) for code, row in rows.items() if isinstance(row, dict)}

    def _fresh(self, row: dict[str, Any]) -> bool:
        try:
            updated_at = datetime.fromisoformat(str(row.get("updated_at", "")).replace("Z", "+00:00"))
        except ValueError:
            return False
        updated_at = updated_at.replace(tzinfo=updated_at.tzinfo or timezone.utc)
        return datetime.now(timezone.utc) - updated_at <= self.max_age

    @staticmethod
    def _cached_row(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "concept_source": str(row.get("concept_source") or "local_sector_cache"),
            "concept_quality": "cached",
            "industry": str(row.get("industry") or ""),
            "regional_sector": str(row.get("regional_sector") or ""),
            "concepts": list(row.get("concepts") or []),
            "sector_labels": list(row.get("sector_labels") or row.get("concepts") or []),
            "primary_sector": str(row.get("primary_sector") or row.get("industry") or ""),
            "concept_cached_at": str(row.get("updated_at") or ""),
        }

    def fetch(self, codes: Sequence[str]) -> dict[str, dict[str, Any]]:
        normalized = [normalize_code(code) for code in codes]
        result = self.upstream.fetch(normalized)
        cache = self._load()
        for code in normalized:
            current = result.get(code, {})
            cached = cache.get(code)
            if current.get("concept_quality") != "live" and cached and self._fresh(cached):
                result[code] = {**current, **self._cached_row(cached)}
        return result

    def update(self, rows: dict[str, dict[str, Any]]) -> int:
        cache = self._load()
        updated = 0
        now = datetime.now(timezone.utc).isoformat()
        for raw_code, row in rows.items():
            code = normalize_code(raw_code)
            if not code or row.get("concept_quality") != "live":
                continue
            primary = str(row.get("primary_sector") or row.get("industry") or "").strip()
            if not primary:
                continue
            cache[code] = {
                "industry": str(row.get("industry") or ""),
                "regional_sector": str(row.get("regional_sector") or ""),
                "concepts": list(row.get("concepts") or []),
                "sector_labels": list(row.get("sector_labels") or row.get("concepts") or []),
                "primary_sector": primary,
                "concept_source": str(row.get("concept_source") or "historical_enrichment"),
                "updated_at": str(row.get("concept_updated_at") or row.get("updated_at") or now),
            }
            updated += 1
        if not updated:
            return 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(
            json.dumps({"schema_version": "stock-sector-cache.v1", "stocks": cache}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(self.path)
        return updated
