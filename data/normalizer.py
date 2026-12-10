from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from domain.models import QuoteSnapshot


def market_for(code: str) -> str:
    code = str(code).zfill(6)
    if code.startswith(("5", "6")):
        return "sh"
    return "sz"


def normalize_code(code: str) -> str:
    value = str(code).strip().lower()
    if value.startswith(("sh", "sz")):
        value = value[2:]
    return value.zfill(6)


def _number(value: Any, default: float = 0.0) -> float:
    try:
        if value in (None, "", "-"):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def from_tencent(
    code: str,
    fields: list[str],
    timestamp: datetime | None = None,
    *,
    allow_auction: bool = False,
) -> QuoteSnapshot | None:
    if len(fields) < 38:
        return None
    code = normalize_code(code)
    price = _number(fields[3])
    pre_close = _number(fields[4])
    if pre_close <= 0 or (price <= 0 and not allow_auction):
        return None
    auction_price = price if price > 0 else _number(fields[5])
    if auction_price <= 0:
        auction_price = pre_close
    observed = timestamp or datetime.now(timezone.utc)
    raw_time = fields[30] if len(fields) > 30 else ""
    if len(raw_time) >= 14:
        try:
            # Tencent encodes the quote timestamp in China Standard Time.
            observed = datetime.strptime(raw_time[:14], "%Y%m%d%H%M%S").replace(
                tzinfo=ZoneInfo("Asia/Shanghai")
            ).astimezone(timezone.utc)
        except ValueError:
            pass
    return QuoteSnapshot(
        code=code,
        name=fields[1] or code,
        market=market_for(code),
        price=auction_price,
        pre_close=pre_close,
        open=_number(fields[5]) or auction_price,
        high=_number(fields[33]),
        low=_number(fields[34]),
        volume=int(_number(fields[36])),
        amount=_number(fields[37]) * 10000,
        pct_change=_number(fields[32]) if price > 0 else round((auction_price / pre_close - 1) * 100, 3),
        timestamp=observed,
        source="tencent",
        metadata={
            "auction_price_available": price > 0,
            "auction_price": auction_price,
            "auction_price_source": "last_price" if price > 0 else "indicative_open" if _number(fields[5]) > 0 else "pre_close_fallback",
        } if allow_auction else {},
    )


def from_sina(code: str, fields: list[str], timestamp: datetime | None = None) -> QuoteSnapshot | None:
    if len(fields) < 10:
        return None
    code = normalize_code(code)
    price = _number(fields[3])
    pre_close = _number(fields[2])
    if price <= 0 or pre_close <= 0:
        return None
    observed = timestamp or datetime.now(timezone.utc)
    return QuoteSnapshot(
        code=code,
        name=fields[0] or code,
        market=market_for(code),
        price=price,
        pre_close=pre_close,
        open=_number(fields[1]),
        high=_number(fields[4]),
        low=_number(fields[5]),
        volume=int(_number(fields[8])),
        amount=_number(fields[9]),
        pct_change=round((price - pre_close) / pre_close * 100, 2),
        timestamp=observed,
        source="sina",
    )
