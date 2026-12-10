from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Sequence

from .normalizer import normalize_code
from .tencent import TencentProvider


class TencentFundFlowProxyProvider:
    """Derive a transparent capital-flow proxy from Tencent quote fields."""

    def __init__(self, timeout: float = 8.0, quote_provider=None) -> None:
        self.quote_provider = quote_provider or TencentProvider(timeout=timeout)

    def fetch(self, codes: Sequence[str]) -> dict[str, dict[str, Any]]:
        quotes = self.quote_provider.fetch([normalize_code(code) for code in codes])
        result: dict[str, dict[str, Any]] = {}
        for quote in quotes:
            signed = quote.amount * ((quote.price - quote.open) / quote.open) if quote.open > 0 else 0.0
            main_net = float(signed)
            result[quote.code] = {
                "flow_source": "tencent_quote_proxy",
                "flow_updated_at": datetime.now(timezone.utc).isoformat(),
                "main_net": main_net,
                "main_pct": (main_net / quote.amount * 100.0) if quote.amount else 0.0,
                "super_net": main_net * 0.45,
                "large_net": main_net * 0.55,
                "medium_net": -main_net * 0.20,
                "small_net": -main_net * 0.80,
                "flow_quality": "estimated",
                "flow_estimated": True,
            }
        return result
