"""Quote sources for the 513310 factor recorder.

Parsers are pure functions so they can be tested without network access.
Every parser returns rows with the same keys (see ``ROW_FIELDS``); fields a
source does not provide stay ``None`` instead of being guessed.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Sequence

import requests

ROW_FIELDS = (
    "symbol", "name", "source", "source_time", "price", "prev_close", "pct_change",
    "volume", "amount", "bid1", "bid1_volume", "ask1", "ask1_volume", "iopv", "premium_pct", "nav",
)

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"


def _num(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).replace(",", "").strip()
    if not text or text in {"-", "--"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _row(**values: Any) -> dict[str, Any]:
    return {key: values.get(key) for key in ROW_FIELDS}


# --- Tencent: A-share ETFs, including exchange IOPV and premium -------------

def parse_tencent(text: str) -> list[dict[str, Any]]:
    """Parse ``qt.gtimg.cn`` quotes.

    Verified field positions for SH ETFs: 3 price, 4 prev close, 6 volume
    (lots), 9/10 bid1 price/lots, 19/20 ask1 price/lots, 30 time, 32 pct,
    37 amount (10k CNY), 77 premium %, 78 IOPV, 81 latest published NAV.
    """
    rows = []
    for match in re.finditer(r'v_(s[hz]\d{6})="([^"]*)"', text):
        f = match.group(2).split("~")
        if len(f) < 38 or _num(f[3]) is None:
            continue
        is_fund = len(f) > 81 and f[61].strip() == "ETF"
        raw_time = f[30]
        try:
            source_time = datetime.strptime(raw_time, "%Y%m%d%H%M%S").isoformat()
        except ValueError:
            source_time = raw_time or None
        lot = 100.0
        rows.append(_row(
            symbol=match.group(1), name=f[1], source="tencent", source_time=source_time,
            price=_num(f[3]), prev_close=_num(f[4]), pct_change=_num(f[32]),
            volume=(_num(f[6]) or 0) * lot if _num(f[6]) is not None else None,
            amount=(_num(f[37]) or 0) * 10000 if _num(f[37]) is not None else None,
            bid1=_num(f[9]), bid1_volume=(_num(f[10]) or 0) * lot if _num(f[10]) is not None else None,
            ask1=_num(f[19]), ask1_volume=(_num(f[20]) or 0) * lot if _num(f[20]) is not None else None,
            iopv=_num(f[78]) if is_fund else None,
            premium_pct=_num(f[77]) if is_fund else None,
            nav=_num(f[81]) if is_fund else None,
        ))
    return rows


# --- Naver: Korean stocks (Samsung Electronics, SK hynix) -------------------

_NAVER_FALLING = {"4", "5"}  # 4 = limit down, 5 = falling


def parse_naver(payload: dict) -> list[dict[str, Any]]:
    rows = []
    for item in payload.get("datas") or []:
        price = _num(item.get("closePriceRaw"))
        if price is None:
            continue
        change = _num(item.get("compareToPreviousClosePriceRaw"))
        pct = _num(item.get("fluctuationsRatioRaw"))
        falling = str((item.get("compareToPreviousPrice") or {}).get("code")) in _NAVER_FALLING
        # Naver may return unsigned magnitudes; apply the direction code.
        if falling:
            change = -abs(change) if change is not None else None
            pct = -abs(pct) if pct is not None else None
        rows.append(_row(
            symbol=f"kr{item.get('itemCode')}", name=item.get("stockName"), source="naver",
            source_time=item.get("localTradedAt"), price=price,
            prev_close=price - change if change is not None else None, pct_change=pct,
            volume=_num(item.get("accumulatedTradingVolumeRaw")),
            amount=_num(item.get("accumulatedTradingValueRaw")),
        ))
    return rows


# --- Sina: KOSPI, FX, Nasdaq futures, SOX -----------------------------------

def parse_sina(text: str) -> list[dict[str, Any]]:
    rows = []
    for match in re.finditer(r'var hq_str_([^=]+)="([^"]*)"', text):
        key, f = match.group(1), match.group(2).split(",")
        if len(f) < 4:
            continue
        if key.startswith("b_"):  # global index, e.g. b_KOSPI
            price, change = _num(f[1]), _num(f[2])
            rows.append(_row(symbol=key, name=f[0], source="sina", source_time=f"{f[6]}T{f[7]}" if len(f) > 7 else None,
                             price=price, prev_close=price - change if price is not None and change is not None else None,
                             pct_change=_num(f[3])))
        elif key.startswith("fx_"):  # FX spot
            price, prev = _num(f[8]), _num(f[3])
            rows.append(_row(symbol=key, name=f[9] if len(f) > 9 else key, source="sina",
                             source_time=f"{f[17]}T{f[0]}" if len(f) > 17 else f[0], price=price, prev_close=prev,
                             pct_change=(price / prev - 1) * 100 if price and prev else None))
        elif key.startswith("hf_"):  # overseas futures
            price, prev = _num(f[0]), _num(f[7])
            rows.append(_row(symbol=key, name=f[13] if len(f) > 13 else key, source="sina",
                             source_time=f"{f[12]}T{f[6]}" if len(f) > 12 else None, price=price, prev_close=prev,
                             pct_change=(price / prev - 1) * 100 if price and prev else None))
        elif key.startswith("gb_"):  # US stock / index
            rows.append(_row(symbol=key, name=f[0], source="sina", source_time=f[3].replace(" ", "T"),
                             price=_num(f[1]), pct_change=_num(f[2])))
    return rows


class QuoteSources:
    """Fetch all configured symbols with one request per source."""

    def __init__(
        self,
        tencent_symbols: Sequence[str],
        naver_codes: Sequence[str],
        sina_symbols: Sequence[str],
        timeout: float = 6.0,
        session: requests.Session | None = None,
    ) -> None:
        self.tencent_symbols = list(tencent_symbols)
        self.naver_codes = list(naver_codes)
        self.sina_symbols = list(sina_symbols)
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    def names(self) -> list[str]:
        return [name for name, items in (("tencent", self.tencent_symbols), ("naver", self.naver_codes),
                                         ("sina", self.sina_symbols)) if items]

    def fetch(self, source: str) -> list[dict[str, Any]]:
        if source == "tencent":
            resp = self.session.get(f"https://qt.gtimg.cn/q={','.join(self.tencent_symbols)}",
                                    headers={"Referer": "https://gu.qq.com/"}, timeout=self.timeout)
            resp.raise_for_status()
            resp.encoding = "gbk"
            return parse_tencent(resp.text)
        if source == "naver":
            resp = self.session.get(
                f"https://polling.finance.naver.com/api/realtime/domestic/stock/{','.join(self.naver_codes)}",
                timeout=self.timeout)
            resp.raise_for_status()
            return parse_naver(resp.json())
        if source == "sina":
            resp = self.session.get(f"https://hq.sinajs.cn/list={','.join(self.sina_symbols)}",
                                    headers={"Referer": "https://finance.sina.com.cn"}, timeout=self.timeout)
            resp.raise_for_status()
            resp.encoding = "gbk"
            return parse_sina(resp.text)
        raise ValueError(f"unknown source {source!r}")

    def fetch_nav_history(self, fund_code: str, pages: int = 3) -> list[dict[str, Any]]:
        """Published daily NAV from Eastmoney (20 rows per page)."""
        rows = []
        for page in range(1, pages + 1):
            resp = self.session.get(
                "https://api.fund.eastmoney.com/f10/lsjz",
                params={"fundCode": fund_code, "pageIndex": page, "pageSize": 20},
                headers={"Referer": "https://fundf10.eastmoney.com/"}, timeout=self.timeout)
            resp.raise_for_status()
            items = ((resp.json().get("Data") or {}).get("LSJZList")) or []
            for item in items:
                nav = _num(item.get("DWJZ"))
                if item.get("FSRQ") and nav is not None:
                    rows.append({"date": item["FSRQ"], "nav": nav, "pct_change": _num(item.get("JZZZL"))})
            if len(items) < 20:
                break
        return rows
