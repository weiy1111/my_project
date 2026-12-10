from __future__ import annotations

from typing import Any, Sequence

from .normalizer import normalize_code

class TencentConceptProvider:
    """Return an explicit unavailable record; Tencent quote has no concept API."""

    def __init__(self, workers: int = 8, **_: Any) -> None:
        self.workers = max(1, workers)

    def fetch(self, codes: Sequence[str]) -> dict[str, dict[str, Any]]:
        return {
            normalize_code(code): {
                "concept_source": "tencent_quote",
                "concept_quality": "unavailable",
                "industry": "腾讯未提供",
                "regional_sector": "",
                "concepts": [],
                "sector_labels": [],
                "primary_sector": "腾讯未提供板块",
                "concept_error": "腾讯公开行情接口未提供稳定的个股概念/行业字段",
            }
            for code in codes
        }
