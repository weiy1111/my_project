from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from domain.models import NotificationEvent


_SHANGHAI = ZoneInfo("Asia/Shanghai")


def _format_time(value: object) -> str:
    if isinstance(value, datetime):
        return value.astimezone(_SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value).astimezone(_SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            return value
    return "--"


def _manual_review_suggestion(event: NotificationEvent) -> str:
    """Turn missing or conflicting evidence into concrete human checks."""
    features = event.recommendation.features
    suggestions: list[str] = []
    if features.get("news_quality") not in {"live", "cached"}:
        suggestions.append("核验最新公告、新闻或事件催化")
    if features.get("flow_quality") != "live":
        suggestions.append("核实主力资金流向，当前资金数据仅为估算")
    phase = str(features.get("short_sentiment_phase") or "")
    if phase == "ignition":
        suggestions.append("等待板块扩散和跟随股确认，不追高")
    elif phase == "exhaustion":
        suggestions.append("观察情绪是否止跌修复，避免退潮阶段介入")
    themes = features.get("theme_signals") or []
    if not themes and phase not in {"ignition", "exhaustion"}:
        suggestions.append("确认所属板块是否形成同步上涨和成交扩散")
    pct_change = float(features.get("pct_change", 0.0) or 0.0)
    if pct_change >= 7:
        suggestions.append("涨幅偏高，等待换手或回踩确认")
    elif pct_change <= -5:
        suggestions.append("等待止跌和承接确认，不在下跌途中追入")
    if not suggestions:
        suggestions.append("复核最新分时、板块强弱、资金和消息证据")
    return "；".join(dict.fromkeys(suggestions))


def format_text(event: NotificationEvent) -> str:
    rec = event.recommendation
    decision = event.decision
    quote = rec.features
    reasons = "；".join(rec.reasons) or "无"
    warnings = "；".join(rec.warnings) or "无"
    sector = quote.get("sector_name") or quote.get("primary_sector") or "未分类"
    industry = quote.get("industry") or sector
    concepts = quote.get("concepts") or quote.get("sector_labels") or []
    if isinstance(concepts, str):
        concepts = [concepts]
    concepts_text = "、".join(str(item) for item in concepts) or "无"
    news_summary = quote.get("news_summary") or "消息面未获取"
    market_summary = quote.get("market_context_summary") or "暂无大盘判断"
    market_advice = quote.get("market_advice") or "结合分时和板块强弱人工判断"
    quote_time = _format_time(quote.get("timestamp"))
    manual_review = event.decision.raw.get("api_decision") == "review"
    status = "人工复核" if manual_review else event.decision.action
    review_block = ""
    if manual_review:
        review_block = (
            f"状态：人工复核（不会自动推送为重点观察）\n"
            f"人工复核建议：{_manual_review_suggestion(event)}\n"
        )
    return (
        f"{event.title}\n"
        f"推荐时间：{_format_time(event.created_at)}\n"
        f"行情时间：{quote_time}\n"
        f"股票：{rec.name}\n"
        f"代码：{rec.code}\n"
        f"现价：{quote.get('price', '--')}  涨跌：{quote.get('pct_change', '--')}%\n"
        f"行业：{industry}\n"
        f"板块：{sector}\n"
        f"概念：{concepts_text}\n"
        f"消息：{news_summary}（评分 {quote.get('news_score', 0):+.1f}）\n"
        f"大盘判断：{market_summary}\n"
        f"大盘建议：{market_advice}\n"
        f"评分：{rec.score:.1f}  风险：{rec.risk_level}\n"
        f"决策：{status}  置信度：{decision.confidence:.2f}\n"
        f"{review_block}"
        f"理由：{reasons}\n"
        f"风险提示：{warnings}\n"
        f"数据源：{quote.get('source', '--')}  质量：{quote.get('data_quality', '--')}\n"
        f"说明：{decision.rationale}"
    )
