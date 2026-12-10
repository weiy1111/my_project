from __future__ import annotations

"""Optional iFinD enrichment adapter.

The adapter reuses the official skill wrapper instead of copying its token into
this project.  It is deliberately best-effort: Tencent remains the primary
quote source and an iFinD failure never becomes fabricated evidence.
"""

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Sequence

from ifind.client import call as ifind_call

from .news import summarize_news
from .normalizer import normalize_code

logger = logging.getLogger(__name__)

_NUMBER = re.compile(r"[-+]?\d+(?:\.\d+)?")


class _LocalIfindClient:
    def call(self, server_type: str, tool_name: str, params: dict[str, Any]) -> dict[str, Any]:
        return ifind_call(server_type, tool_name, params)


def _payload(value: Any) -> Any:
    """Unwrap MCP content and decode JSON text when possible."""
    if isinstance(value, dict):
        if value.get("ok") is False:
            error = value.get("error") or value.get("raw") or value
            raise RuntimeError(f"iFinD MCP call failed: {error}")
        if "data" in value:
            return _payload(value["data"])
        if "result" in value:
            return _payload(value["result"])
        content = value.get("content")
        if isinstance(content, list):
            decoded = [_payload(item) for item in content]
            return decoded[0] if len(decoded) == 1 else decoded
        if value.get("type") == "text" and isinstance(value.get("text"), str):
            return _decode_text(value["text"])
        return value
    if isinstance(value, list):
        return [_payload(item) for item in value]
    return value


def _decode_text(text: str) -> Any:
    text = text.strip()
    candidates = [text]
    if "```" in text:
        candidates.extend(part.strip() for part in text.split("```") if part.strip() and not part.strip().startswith("json"))
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except (TypeError, ValueError):
            continue
    return text


def _parse_markdown_table(text: str) -> list[dict[str, str]]:
    lines = [line.strip() for line in str(text).splitlines() if line.strip().startswith("|")]
    if len(lines) < 2:
        return []
    headers = [cell.strip() for cell in lines[0].strip("|").split("|")]
    rows = []
    for line in lines[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) == len(headers):
            rows.append(dict(zip(headers, cells)))
    return rows


def _decode_embedded(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if text[:1] in "[{":
        try:
            return json.loads(text)
        except (TypeError, ValueError):
            pass
    return value


def _objects(value: Any):
    if isinstance(value, dict):
        yield value
        tables = value.get("tables")
        if isinstance(tables, list):
            table_groups = [tables] if tables and isinstance(tables[0], list) and (
                not tables[0] or not isinstance(tables[0][0], list)
            ) else tables
            for table in table_groups:
                if isinstance(table, list) and table:
                    headers = [str(item) for item in table[0]] if isinstance(table[0], list) else []
                    for row in table[1:]:
                        if headers and isinstance(row, list) and len(row) == len(headers):
                            yield dict(zip(headers, row))
        answer = value.get("answer")
        if isinstance(answer, str):
            yield from _parse_markdown_table(answer)
        for child in value.values():
            decoded = _decode_embedded(child)
            yield from _objects(decoded)
    elif isinstance(value, list):
        for child in value:
            yield from _objects(_decode_embedded(child))


def _text(value: Any) -> str:
    if isinstance(value, (str, int, float)):
        return str(value)
    return ""


def _number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = _text(value).replace(",", "")
    match = _NUMBER.search(text)
    if not match:
        return None
    number = float(match.group())
    if "亿" in text:
        number *= 1e8
    elif "万" in text:
        number *= 1e4
    elif "千" in text:
        number *= 1e3
    return number


def _find_value(value: Any, aliases: Sequence[str]) -> Any:
    aliases = tuple(sorted((alias.lower().replace(" ", "") for alias in aliases), key=len, reverse=True))
    best: tuple[int, Any] | None = None
    for obj in _objects(value):
        for key, item in obj.items():
            key_text = str(key).lower().replace(" ", "")
            for alias in aliases:
                if key_text == alias:
                    score = 10000 + len(alias)
                    if best is None or score > best[0]:
                        best = (score, item)
                    break
            for alias in aliases:
                if alias in key_text:
                    score = len(alias)
                    if best is None or score > best[0]:
                        best = (score, item)
                    break
    return best[1] if best is not None else None


def _find_rows(value: Any, code: str) -> list[dict[str, Any]]:
    code = normalize_code(code)
    objects = list(_objects(value))
    rows = []
    for obj in objects:
        joined = " ".join(_text(obj.get(key)) for key in ("code", "代码", "证券代码", "symbol", "证券简称", "name", "股票名称"))
        if code in re.sub(r"\D", "", joined) or (code and code in joined):
            rows.append(obj)
    if rows:
        return rows
    # A batch response that contains an explicit code for another security
    # must never be used as an unlabelled fallback for this one.
    has_explicit_identity = any(
        len(re.sub(r"\D", "", " ".join(_text(obj.get(key)) for key in ("code", "代码", "证券代码", "symbol", "证券简称", "name", "股票名称")))) >= 6
        for obj in objects
    )
    if has_explicit_identity:
        return []
    # Do not fall back to another security's row. A single unlabelled record
    # is safe to use; multiple records require an explicit code match.
    candidates = [obj for obj in objects if isinstance(obj, dict) and any(
        key in obj for key in ("最新价", "涨跌幅", "主力净流入", "所属行业", "industry", "main_net")
    )]
    return candidates if len(candidates) == 1 else []


def _error_fields(source: str, exc: Exception) -> dict[str, Any]:
    return {
        f"{source}_source": "ifind",
        f"{source}_quality": "unavailable",
        f"{source}_error": str(exc)[:300],
        f"{source}_updated_at": datetime.now(timezone.utc).isoformat(),
    }


class IfindFeatureProvider:
    """Fetch bounded iFinD evidence for the already selected hot candidates."""

    name = "ifind"

    def __init__(
        self,
        client: Any | None = None,
        skill_dir: str | None = None,
        max_symbols: int = 40,
        news_limit: int = 5,
        performance_enabled: bool = True,
        quote_enabled: bool = True,
    ) -> None:
        # ``skill_dir`` remains accepted for backward compatibility, but the
        # client is now shipped inside this repository and reads .env directly.
        self.client = client or _LocalIfindClient()
        self.max_symbols = max(0, max_symbols)
        self.news_limit = max(0, min(news_limit, 10))
        self.performance_enabled = performance_enabled
        self.quote_enabled = quote_enabled

    def fetch(self, quotes: Sequence[Any]) -> dict[str, dict[str, Any]]:
        selected = list(quotes)[: self.max_symbols]
        result = {
            normalize_code(quote.code): {
                "ifind_enabled": True,
                "ifind_batch": False,
                "ifind_fallback_single": False,
                "ifind_retry_count": 0,
            }
            for quote in selected
        }
        if not selected:
            return result
        # Tencent is the primary real-time quote source. iFinD quote calls
        # are optional so free MCP quota is reserved for flow/concept evidence.
        if self.quote_enabled:
            self._fetch_quotes(selected, result)
        if self.performance_enabled:
            self._fetch_performance(selected, result)
        self._fetch_concepts(selected, result)
        self._fetch_news(selected[: self.news_limit], result)
        return result

    def _fetch_quotes(self, quotes: Sequence[Any], result: dict[str, dict[str, Any]]) -> None:
        for offset in range(0, len(quotes), 10):
            batch = quotes[offset : offset + 10]
            symbols = ",".join(normalize_code(quote.code) for quote in batch)
            for quote in batch:
                result[normalize_code(quote.code)]["ifind_batch"] = True
            try:
                raw = _payload(self.client.call("stock", "stock_highfreq_quotes", {
                    "symbols": symbols,
                    "indicators": "最新价,涨跌幅,成交量,成交额,换手率,量比",
                    "data_mode": "real_time",
                }))
                for quote in batch:
                    row = result[normalize_code(quote.code)]
                    row.update(self._quote_fields(raw, quote.code))
            except Exception as exc:
                logger.warning("iFinD realtime enrichment failed: %s", exc)
                for quote in batch:
                    row = result[normalize_code(quote.code)]
                    row.update(_error_fields("ifind_quote", exc))
                    self._record_retry(row, exc)

    @staticmethod
    def _quote_fields(raw: Any, code: str) -> dict[str, Any]:
        rows = _find_rows(raw, code)
        row = rows[0] if rows else {}
        fields = {
            "ifind_quote_source": "ifind",
            "ifind_quote_quality": "unavailable",
            "ifind_quote_updated_at": datetime.now(timezone.utc).isoformat(),
        }
        aliases = {
            "ifind_latest_price": ("最新价", "现价", "latest_price"),
            "ifind_pct_change": ("涨跌幅", "pct_change", "涨跌幅(%)"),
            "ifind_volume": ("成交量", "volume", "现量"),
            "ifind_amount": ("成交额", "amount", "现额"),
            "ifind_turnover_rate": ("换手率", "turnover_rate"),
            "ifind_volume_ratio": ("量比", "volume_ratio"),
        }
        for target, keys in aliases.items():
            value = _find_value(row, keys)
            number = _number(value)
            if number is not None:
                fields[target] = number
        if any(key in fields for key in aliases):
            fields["ifind_quote_quality"] = "live"
        return fields

    def _fetch_performance(self, quotes: Sequence[Any], result: dict[str, dict[str, Any]]) -> None:
        for offset in range(0, len(quotes), 5):
            batch = quotes[offset : offset + 5]
            names = "、".join(f"{quote.name}({normalize_code(quote.code)})" for quote in batch)
            for quote in batch:
                result[normalize_code(quote.code)]["ifind_batch"] = True
            try:
                raw = _payload(self.client.call("stock", "get_stock_performance", {
                    "query": f"{names}近5日主力净流入、主力净流入占成交额比例、换手率、RSI、MACD",
                }))
                for quote in batch:
                    result[normalize_code(quote.code)].update(self._performance_fields(raw, quote.code))
                self._fallback_performance(batch, result)
            except Exception as exc:
                logger.warning("iFinD performance enrichment failed: %s", exc)
                for quote in batch:
                    row = result[normalize_code(quote.code)]
                    row.update(_error_fields("ifind_performance", exc))
                    self._record_retry(row, exc)
                self._fallback_performance(batch, result)

    def _fallback_performance(self, batch: Sequence[Any], result: dict[str, dict[str, Any]]) -> None:
        for quote in batch:
            code = normalize_code(quote.code)
            row = result[code]
            if row.get("ifind_performance_quality") == "live":
                continue
            try:
                raw = _payload(self.client.call("stock", "get_stock_performance", {
                    "query": f"{quote.name}({code})近5日主力净流入、主力净流入占成交额比例、换手率、RSI、MACD",
                }))
                row.update(self._performance_fields(raw, code))
                row["ifind_fallback_single"] = True
                self._record_retry(row)
            except Exception as exc:
                self._record_retry(row, exc)

    @staticmethod
    def _performance_fields(raw: Any, code: str) -> dict[str, Any]:
        rows = _find_rows(raw, code)
        row = rows[0] if rows else {}
        fields: dict[str, Any] = {
            "ifind_performance_source": "ifind",
            "ifind_performance_quality": "unavailable",
            "ifind_performance_updated_at": datetime.now(timezone.utc).isoformat(),
        }
        for target, keys in {
            "main_net": ("主力净流入额", "主力资金净流入额", "主力资金净流入", "主力净流入", "main_net"),
            "main_pct": ("主力净流入率（金额）", "主力净流入率", "主力净流入占成交额", "主力净占比", "main_pct"),
            "turnover_rate": ("换手率", "turnover_rate"),
            "rsi14": ("RSI", "rsi14"),
            "macd": ("MACD", "macd"),
        }.items():
            value = _find_value(row, keys)
            number = _number(value)
            if number is not None:
                fields[target] = number
        if any(key in fields for key in ("main_net", "main_pct", "turnover_rate", "rsi14", "macd")):
            fields["ifind_performance_quality"] = "live"
        if "main_net" in fields:
            fields.update({"flow_source": "ifind", "flow_quality": "live", "flow_estimated": False})
        return fields

    def _fetch_concepts(self, quotes: Sequence[Any], result: dict[str, dict[str, Any]]) -> None:
        for offset in range(0, len(quotes), 5):
            batch = quotes[offset : offset + 5]
            names = "、".join(f"{quote.name}({normalize_code(quote.code)})" for quote in batch)
            for quote in batch:
                result[normalize_code(quote.code)]["ifind_batch"] = True
            try:
                raw = _payload(self.client.call("stock", "get_stock_info", {"query": f"{names}所属行业和概念"}))
                for quote in batch:
                    result[normalize_code(quote.code)].update(self._concept_fields(raw, quote.code))
                self._fallback_concepts(batch, result)
            except Exception as exc:
                logger.warning("iFinD concept enrichment failed: %s", exc)
                for quote in batch:
                    row = result[normalize_code(quote.code)]
                    row.update(_error_fields("ifind_concept", exc))
                    self._record_retry(row, exc)
                self._fallback_concepts(batch, result)

    def _fallback_concepts(self, batch: Sequence[Any], result: dict[str, dict[str, Any]]) -> None:
        for quote in batch:
            code = normalize_code(quote.code)
            row = result[code]
            if row.get("concept_quality") == "live":
                continue
            try:
                raw = _payload(self.client.call("stock", "get_stock_info", {
                    "query": f"{quote.name}({code})所属行业和概念",
                }))
                row.update(self._concept_fields(raw, code))
                row["ifind_fallback_single"] = True
                self._record_retry(row)
            except Exception as exc:
                self._record_retry(row, exc)

    @staticmethod
    def _concept_fields(raw: Any, code: str) -> dict[str, Any]:
        rows = _find_rows(raw, code)
        row = rows[0] if rows else {}
        industry = _find_value(row, ("所属行业", "所属申万行业", "所属同花顺行业", "行业", "industry"))
        concepts = _find_value(row, ("所属概念", "概念", "concept"))
        concepts_list = concepts if isinstance(concepts, list) else [item.strip() for item in re.split(r"[,，、;；]", _text(concepts)) if item.strip()]
        fields = {
            "concept_source": "ifind",
            "concept_quality": "live" if industry or concepts_list else "unavailable",
            "industry": _text(industry),
            "primary_sector": _text(industry) or "未分类",
            "concepts": concepts_list,
            "sector_labels": concepts_list,
            "concept_updated_at": datetime.now(timezone.utc).isoformat(),
        }
        return fields

    @staticmethod
    def _record_retry(row: dict[str, Any], exc: Exception | None = None) -> None:
        row["ifind_retry_count"] = int(row.get("ifind_retry_count", 0) or 0) + 1
        if exc is not None:
            row["ifind_error"] = str(exc)[:300]

    def _fetch_news(self, quotes: Sequence[Any], result: dict[str, dict[str, Any]]) -> None:
        for quote in quotes:
            try:
                raw = _payload(self.client.call("news", "search_news", {
                    "query": f"{quote.name}({normalize_code(quote.code)}) 最新公告和重大新闻",
                    "time_start": datetime.now().strftime("%Y-%m-%d"),
                    "time_end": datetime.now().strftime("%Y-%m-%d"),
                    "size": 5,
                }))
                items = []
                for obj in _objects(raw):
                    title = obj.get("title") or obj.get("标题") or obj.get("headline") or obj.get("资讯标题")
                    if title:
                        items.append({"title": _text(title), "date": obj.get("date") or obj.get("日期", ""), "source": obj.get("source") or obj.get("来源", ""), "url": obj.get("url", "")})
                summary = summarize_news(items)
                result[normalize_code(quote.code)].update({
                    "news_source": "ifind",
                    "news_quality": "live" if items else "unavailable",
                    "news_updated_at": datetime.now(timezone.utc).isoformat(),
                    **summary,
                })
            except Exception as exc:
                logger.warning("iFinD news enrichment failed for %s: %s", quote.code, exc)
                result[normalize_code(quote.code)].update(_error_fields("news", exc))
