"""CNInfo announcement source used by the news-research command wrapper."""

from __future__ import annotations

import re
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

from .news import classify_title
from .normalizer import normalize_code

RISK_RULES = {
    "减持": (28, ("减持", "拟减持", "被动减持", "集中竞价减持", "大宗交易减持")),
    "解禁": (20, ("解禁", "限售股上市流通", "解除限售")),
    "问询/监管": (30, ("问询函", "监管函", "关注函", "警示函", "责令改正")),
    "立案/处罚": (38, ("立案", "立案调查", "行政处罚", "纪律处分", "调查通知书")),
    "业绩预警": (32, ("预亏", "亏损", "业绩修正", "同比下降", "大幅下降")),
    "质押/冻结": (22, ("质押", "补充质押", "司法冻结", "轮候冻结")),
    "诉讼/仲裁": (24, ("诉讼", "仲裁", "重大诉讼", "重大仲裁")),
    "异动风险": (18, ("异动公告", "股票交易异常波动", "严重异常波动", "风险提示")),
    "退市风险": (40, ("退市风险", "终止上市", "暂停上市", "*ST", "其他风险警示")),
}


def _clean(value: Any) -> str:
    return re.sub(r"<[^>]+>", "", str(value or "")).replace("&nbsp;", " ").strip()


def _market(code: str) -> str:
    return "sh" if code.startswith(("5", "6", "9")) else "sz"


def _published_at(value: Any) -> tuple[str, str]:
    if isinstance(value, (int, float)):
        parsed = datetime.fromtimestamp(value / 1000, tz=ZoneInfo("Asia/Shanghai"))
        precision = "date" if (parsed.hour, parsed.minute, parsed.second) == (0, 0, 0) else "datetime"
        return parsed.isoformat(), precision
    text = str(value or "").strip()
    if not text:
        return "", "unknown"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return text, "unknown"
    precision = "date" if len(text) == 10 else "datetime"
    return parsed.replace(tzinfo=parsed.tzinfo or ZoneInfo("Asia/Shanghai")).isoformat(), precision


def normalize_announcement(code: str, row: dict[str, Any]) -> dict[str, Any] | None:
    title = _clean(row.get("announcementTitle") or row.get("title"))
    if not title:
        return None
    classification = classify_title(title)
    matched_risks = [
        (label, severity)
        for label, (severity, keywords) in RISK_RULES.items()
        if any(word.lower() in title.lower() for word in keywords)
    ]
    risk_types = [label for label, _ in matched_risks]
    score = float(classification["news_score"])
    if matched_risks:
        score = -float(max(severity for _, severity in matched_risks))
    path = str(row.get("adjunctUrl") or "").lstrip("/")
    url = f"https://static.cninfo.com.cn/{path}" if path else ""
    published_at, published_precision = _published_at(row.get("announcementTime") or row.get("date"))
    return {
        "code": normalize_code(code),
        "title": title,
        "source": "巨潮资讯",
        "url": url,
        "published_at": published_at,
        "published_precision": published_precision,
        "event_types": list(dict.fromkeys([*classification["event_types"], *risk_types])),
        "sentiment": "negative" if risk_types else classification["sentiment"],
        "news_score": score,
        "relevance": 1.0,
        "evidence_quality": "live",
        "evidence_type": "official_announcement",
        "category": str(row.get("announcementTypeName") or row.get("category") or ""),
    }


class CninfoAnnouncementClient:
    endpoint = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
    stock_map_url = "https://static.cninfo.com.cn/new/data/szse_stock.json"

    def __init__(
        self,
        timeout: float = 10.0,
        session: Any = None,
        stock_map_path: str | Path = "data/cninfo_stock_map.json",
        stock_map_ttl: int = 86400,
        org_map: dict[str, str] | None = None,
    ) -> None:
        self.timeout = max(1.0, float(timeout))
        self.session = session or requests.Session()
        self.stock_map_path = Path(stock_map_path)
        self.stock_map_ttl = max(0, int(stock_map_ttl))
        self._org_map = dict(org_map or {})

    def _load_org_map(self) -> dict[str, str]:
        if self._org_map:
            return self._org_map
        payload: dict[str, Any] = {}
        try:
            fresh = self.stock_map_path.is_file() and (
                not self.stock_map_ttl or time.time() - self.stock_map_path.stat().st_mtime < self.stock_map_ttl
            )
            if fresh:
                payload = json.loads(self.stock_map_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            payload = {}
        if not payload:
            response = self.session.get(
                self.stock_map_url,
                headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload = response.json()
            self.stock_map_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.stock_map_path.with_suffix(self.stock_map_path.suffix + ".tmp")
            temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            temporary.replace(self.stock_map_path)
        self._org_map = {
            normalize_code(row.get("code")): str(row.get("orgId") or "")
            for row in (payload.get("stockList") or [])
            if isinstance(row, dict) and row.get("code") and row.get("orgId")
        }
        return self._org_map

    def fetch(self, code: str, limit: int = 5) -> list[dict[str, Any]]:
        code = normalize_code(code)
        market = _market(code)
        org_id = self._load_org_map().get(code, "")
        if not org_id:
            raise ValueError(f"CNInfo orgId is unavailable for {code}")
        response = self.session.post(
            self.endpoint,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
                "Referer": "https://www.cninfo.com.cn/new/commonUrl/pageOfSearch",
                "Origin": "https://www.cninfo.com.cn",
            },
            data={
                "pageNum": 1,
                "pageSize": min(max(int(limit), 1), 20),
                "column": "sse" if market == "sh" else "szse",
                "tabName": "fulltext",
                "plate": "",
                "stock": f"{code},{org_id}",
                "searchkey": "",
                "secid": "",
                "category": "",
                "trade": "",
                "seDate": "",
                "sortName": "",
                "sortType": "",
                "isHLtitle": "true",
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        result = []
        for row in (payload.get("announcements") or [])[:limit]:
            item = normalize_announcement(code, row)
            if item and item["url"] and item["published_at"]:
                result.append(item)
        return result
