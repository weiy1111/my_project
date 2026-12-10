from __future__ import annotations

import json
import math
import logging
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed

from universe.filters import eligible_codes
from features.market_phase import summarize_breadth


@dataclass(slots=True)
class HotStockCandidate:
    code: str
    name: str
    price: float
    pct_change: float
    amount: float
    turnover_rate: float
    amplitude: float
    hot_score: float
    sector: str = "全市场"
    source: str = "tencent"
    observed_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class TencentUniverseProvider:
    """Discover active A-share candidates using Tencent quote batches only.

    Tencent does not expose a stable public market-ranking endpoint. We scan
    supported A-share code ranges through the same quote endpoint used by the
    live monitor, rank returned quotes locally, and cache the result.
    """

    name = "tencent-universe"

    def __init__(
        self,
        limit: int = 300,
        include_star: bool = False,
        timeout: float = 8.0,
        workers: int = 8,
        batch_size: int = 80,
        quote_provider=None,
        auction_provider=None,
        cache_path: str | Path | None = "data/hot_universe.json",
        cache_ttl: int = 300,
    ) -> None:
        self.limit = max(1, min(limit, 1000))
        self.include_star = include_star
        self.timeout = timeout
        self.workers = max(1, min(workers, 16))
        self.batch_size = max(20, min(batch_size, 80))
        self.cache_path = Path(cache_path) if cache_path else None
        self.cache_ttl = max(0, cache_ttl)
        if quote_provider is None:
            from .tencent import TencentProvider

            quote_provider = TencentProvider(timeout=timeout)
        self.quote_provider = quote_provider
        if auction_provider is None:
            from .auction import TencentAuctionProvider
            auction_provider = TencentAuctionProvider(timeout=timeout)
        self.auction_provider = auction_provider
        self.last_mode = "regular"
        self.last_breadth = {}

    def _codes(self) -> list[str]:
        ranges = [range(1, 4000), range(300000, 302000), range(600000, 606000)]
        if self.include_star:
            ranges.append(range(688000, 689000))
        return [
            code
            for span in ranges
            for value in span
            for code in (f"{value:06d}",)
            if eligible_codes([code], self.include_star)
        ]

    @staticmethod
    def _candidate(quote: Any) -> HotStockCandidate:
        amount_score = min(45.0, math.log10(max(float(quote.amount), 1.0)) * 4.0)
        activity_score = min(35.0, abs(float(quote.pct_change)) * 2.5)
        volume_score = min(20.0, math.log10(max(int(quote.volume), 1)) * 2.0)
        return HotStockCandidate(
            code=quote.code,
            name=quote.name,
            price=quote.price,
            pct_change=quote.pct_change,
            amount=quote.amount,
            turnover_rate=0.0,
            amplitude=0.0,
            hot_score=round(amount_score + activity_score + volume_score, 3),
            sector="腾讯未提供板块",
            source="tencent",
            observed_at=datetime.now(timezone.utc).isoformat(),
        )

    def fetch(self) -> list[HotStockCandidate]:
        self.last_mode = "regular"
        cached = self._load_cache()
        if cached:
            return cached[: self.limit]
        codes = self._codes()
        batches = [codes[index:index + self.batch_size] for index in range(0, len(codes), self.batch_size)]
        quotes = []
        successful_batches = 0
        with ThreadPoolExecutor(max_workers=self.workers) as executor:
            futures = [executor.submit(self.quote_provider.fetch, batch) for batch in batches]
            for future in as_completed(futures):
                try:
                    batch_quotes = future.result()
                    quotes.extend(batch_quotes)
                    # Empty batches often consist of unlisted code ranges;
                    # do not count an exception as a successful request.
                    successful_batches += 1
                except Exception:
                    continue
        from app.market_schedule import AShareMarketSchedule
        self.last_breadth = summarize_breadth(
            quotes, successful_batches, len(batches), self.include_star, AShareMarketSchedule()
        )
        self._save_breadth()
        candidates = sorted(
            (self._candidate(quote) for quote in quotes if quote.price > 0 and quote.amount > 0),
            key=lambda item: (item.hot_score, item.amount),
            reverse=True,
        )
        if candidates:
            self._save_cache(candidates)
            return candidates[: self.limit]

        # During 09:15-09:25 Tencent may expose pre-close and indicative/open
        # fields while last price is zero. Use the auction-specific parser so
        # the monitor can still build an indicative candidate pool.
        self.last_mode = "auction"
        auction_quotes = []
        with ThreadPoolExecutor(max_workers=self.workers) as executor:
            futures = [executor.submit(self.auction_provider.fetch, batch) for batch in batches]
            for future in as_completed(futures):
                try:
                    auction_quotes.extend(future.result())
                except Exception:
                    continue
        auction_candidates = sorted(
            (self._candidate(quote) for quote in auction_quotes if quote.metadata.get("auction_quality") == "live"),
            key=lambda item: (item.hot_score, item.amount),
            reverse=True,
        )
        return auction_candidates[: self.limit]

    def _save_cache(self, candidates: Sequence[HotStockCandidate]) -> None:
        if not self.cache_path:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps({
            "saved_at": time.time(),
            "source": "tencent",
            "items": [item.to_dict() for item in candidates],
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    def _save_breadth(self) -> None:
        if not self.cache_path:
            return
        path = self.cache_path.with_suffix(".breadth.json")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.last_breadth, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            temporary.replace(path)
        except (OSError, ValueError):
            logging.getLogger(__name__).warning("market breadth cache write failed", exc_info=True)

    def _load_cache(self) -> list[HotStockCandidate]:
        if not self.cache_path or not self.cache_path.exists():
            return []
        try:
            payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if payload.get("source") != "tencent":
                return []
            if time.time() - float(payload.get("saved_at", 0)) > self.cache_ttl:
                return []
            return [HotStockCandidate(**item) for item in payload.get("items", [])]
        except (OSError, ValueError, TypeError, KeyError):
            return []
