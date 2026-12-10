from __future__ import annotations

import re
from typing import Sequence

import requests

from domain.models import QuoteSnapshot

from .normalizer import from_tencent, market_for, normalize_code


class TencentAuctionProvider:
    """Read indicative auction quotes without dropping zero last-price rows."""

    name = "tencent-auction"

    def __init__(self, timeout: float = 8.0, session: requests.Session | None = None) -> None:
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})

    def fetch(self, codes: Sequence[str]) -> list[QuoteSnapshot]:
        normalized = [normalize_code(code) for code in codes]
        result: list[QuoteSnapshot] = []
        for start in range(0, len(normalized), 80):
            batch = normalized[start:start + 80]
            symbols = ",".join(f"{market_for(code)}{code}" for code in batch)
            response = self.session.get(f"https://qt.gtimg.cn/q={symbols}", timeout=self.timeout)
            response.raise_for_status()
            response.encoding = "gbk"
            for match in re.finditer(r'v_(s[hz]\d+)="([^"]*)"', response.text):
                fields = match.group(2).split("~")
                quote = from_tencent(match.group(1)[2:], fields, allow_auction=True)
                if quote:
                    quote.metadata["market_session"] = "pre_open_auction"
                    quote.metadata["auction_quality"] = "live"
                    quote.source = "tencent_auction"
                    result.append(quote)
        return result
