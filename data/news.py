from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Sequence

from .normalizer import normalize_code

POSITIVE_RULES = {
    "业绩增长": ("增长", "同比增长", "净利润增长", "扭亏", "预增"),
    "订单/中标": ("中标", "订单", "签订合同", "项目落地", "合作协议"),
    "政策催化": ("政策支持", "政策利好", "国家支持", "鼓励发展", "产业试点", "产业规划"),
    "机构调研": ("机构调研", "调研", "投资者关系活动"),
    "技术/产品": ("AI", "人工智能", "机器人", "算力", "芯片", "半导体", "光模块", "CPO", "新品"),
    "分红/回购": ("分红", "回购", "增持", "市值管理"),
}
NEGATIVE_RULES = {
    "减持": ("减持", "拟减持", "被动减持"),
    "解禁": ("解禁", "限售股上市"),
    "问询/监管": ("问询函", "监管函", "警示函", "立案", "处罚"),
    "业绩下滑": ("下降", "同比下降", "亏损", "预亏", "业绩下滑"),
    "风险澄清": ("异动公告", "澄清", "不涉及", "风险提示"),
    "诉讼/纠纷": ("诉讼", "仲裁", "纠纷", "冻结"),
}


def classify_title(title: str) -> dict[str, Any]:
    title = str(title or "").replace("<em>", "").replace("</em>", "").strip()
    positive = [label for label, words in POSITIVE_RULES.items() if any(word.lower() in title.lower() for word in words)]
    negative = [label for label, words in NEGATIVE_RULES.items() if any(word.lower() in title.lower() for word in words)]
    score = min(24, len(set(positive)) * 8) - min(36, len(set(negative)) * 12)
    return {
        "title": title,
        "event_types": list(dict.fromkeys([*positive, *negative])),
        "sentiment": "positive" if score > 0 else "negative" if score < 0 else "neutral",
        "news_score": score,
    }


def summarize_news(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    events = [classify_title(item.get("title", "")) | {"date": item.get("date", ""), "source": item.get("source", ""), "url": item.get("url", "")} for item in items]
    score = max(-40.0, min(40.0, sum(float(item.get("news_score", 0)) for item in events)))
    positives = sum(item["sentiment"] == "positive" for item in events)
    negatives = sum(item["sentiment"] == "negative" for item in events)
    return {
        "news_score": score,
        "news_summary": "消息面偏积极" if score >= 16 else "消息面偏谨慎" if score <= -16 else "消息面略偏积极" if positives > negatives else "消息面略偏谨慎" if negatives > positives else "消息面中性",
        "news_positive_count": positives,
        "news_negative_count": negatives,
        "news_events": events,
    }


class TencentNewsProvider:
    """Explicit Tencent-only news boundary.

    Tencent's public quote endpoints do not provide a stable per-stock news
    feed. Returning an unavailable record keeps the evidence contract honest
    and prevents accidental calls to another vendor.
    """

    def __init__(self, limit: int = 8, timeout: float = 8.0, workers: int = 6, **_: Any) -> None:
        self.limit = max(1, min(limit, 20))
        self.timeout = timeout
        self.workers = max(1, workers)

    def fetch(self, quotes: Sequence[Any]) -> dict[str, dict[str, Any]]:
        return {
            normalize_code(quote.code): {
                "news_source": "tencent",
                "news_quality": "unavailable",
                "news_score": 0.0,
                "news_summary": "腾讯公开行情接口未提供稳定的个股新闻流",
                "news_positive_count": 0,
                "news_negative_count": 0,
                "news_events": [],
                "news_error": "腾讯证券公开行情接口未提供个股新闻字段",
                "news_updated_at": datetime.now(timezone.utc).isoformat(),
            }
            for quote in quotes
        }
