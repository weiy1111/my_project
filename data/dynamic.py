from __future__ import annotations

import math
from typing import Sequence

from domain.models import QuoteSnapshot

from .normalizer import normalize_code


class DynamicHotQuoteProvider:
    """Resolve a broad hot-stock universe, then fetch its quotes in batches."""

    name = "dynamic-hot-tencent"

    def __init__(self, universe_provider, quote_provider, explicit_codes: Sequence[str] | None = None) -> None:
        self.universe_provider = universe_provider
        self.quote_provider = quote_provider
        self.explicit_codes = [normalize_code(code) for code in explicit_codes or []]
        self.last_universe = []
        self.last_mode = "regular"

    def fetch(self, codes: Sequence[str] | None = None) -> list[QuoteSnapshot]:
        requested = [normalize_code(code) for code in (codes or [])]
        if requested:
            self.last_universe = []
            return self.quote_provider.fetch(requested)
        candidates = self.universe_provider.fetch()
        self.last_universe = candidates
        self.last_mode = getattr(self.universe_provider, "last_mode", "regular")
        candidate_codes = [candidate.code for candidate in candidates]
        requested = list(dict.fromkeys([*candidate_codes, *self.explicit_codes]))
        quotes = self.quote_provider.fetch(requested)
        if not quotes or self.last_mode == "auction":
            auction_provider = getattr(self.universe_provider, "auction_provider", None)
            if auction_provider is not None:
                quotes = auction_provider.fetch(requested)
        metadata = {candidate.code: candidate for candidate in candidates}
        for quote in quotes:
            candidate = metadata.get(quote.code)
            if candidate:
                quote.metadata.update({
                    "hot_score": candidate.hot_score,
                    "sector": candidate.sector,
                    "universe_source": candidate.source,
                    "universe_pct_change": candidate.pct_change,
                    "universe_turnover_rate": candidate.turnover_rate,
                })
            elif quote.code in self.explicit_codes:
                amount_score = min(45.0, math.log10(max(float(quote.amount), 1.0)) * 4.0)
                activity_score = min(35.0, abs(float(quote.pct_change)) * 2.5)
                volume_score = min(20.0, math.log10(max(int(quote.volume), 1)) * 2.0)
                quote.metadata.update({
                    "hot_score": round(amount_score + activity_score + volume_score, 3),
                    "sector": "本地主题常驻观察",
                    "universe_source": "local_theme_watchlist",
                    "universe_pct_change": quote.pct_change,
                    "universe_turnover_rate": 0.0,
                    "theme_watch": True,
                })
        return quotes
