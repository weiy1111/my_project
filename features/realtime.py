from __future__ import annotations

from typing import Sequence

from domain.models import FeatureSet, QuoteSnapshot
from features.score_trace import ScoreTrace


class RealtimeFeatureBuilder:
    """Build explainable real-time proxy features.

    These are not substitutes for historical K-line, fund-flow, sector breadth
    or news features. ``data_quality`` explicitly marks this limitation so a
    later provider can replace the feature builder without changing strategy
    contracts.
    """

    def build(self, quotes: Sequence[QuoteSnapshot]) -> list[FeatureSet]:
        result = []
        for quote in quotes:
            trace = ScoreTrace()
            momentum = max(0.0, min(100.0, 50.0 + quote.pct_change * 5.0))
            liquidity = min(100.0, max(0.0, (quote.amount / 1e8) * 20.0))
            range_pct = ((quote.high - quote.low) / quote.pre_close * 100.0) if quote.pre_close > 0 else 0.0
            intraday_position = (
                (quote.price - quote.low) / (quote.high - quote.low)
                if quote.high > quote.low else 0.5
            )
            intraday_score = max(0.0, min(100.0, 35.0 + intraday_position * 50.0))
            open_direction = ((quote.price - quote.open) / quote.open * 100.0) if quote.open > 0 else 0.0
            direction_score = max(0.0, min(100.0, 50.0 + open_direction * 8.0))
            technical = 0.55 * momentum + 0.25 * intraday_score + 0.20 * direction_score
            trace.record("momentum", momentum, 涨跌幅百分比=quote.pct_change)
            trace.record("position", intraday_position, 现价=quote.price, 最高价=quote.high, 最低价=quote.low)
            trace.record("position_score", intraday_score, 日内位置=intraday_position)
            trace.record("direction", open_direction, 现价=quote.price, 开盘价=quote.open)
            trace.record("direction_score", direction_score, 开盘后涨跌幅百分比=open_direction)
            trace.record("base_technical", technical, 动量分=momentum, 位置分=intraday_score, 方向分=direction_score)
            trace.record("liquidity", liquidity, 成交额元=quote.amount)

            # Live Tencent 1-minute bars complement the daily trend. The
            # quote's OHLC remains the fallback when minute data is unavailable.
            minute_trend = quote.metadata.get("intraday_trend_score")
            before_minute = technical
            if minute_trend is not None and quote.metadata.get("intraday_quality") == "live":
                technical = 0.35 * float(minute_trend) + 0.65 * technical
                minute_note = "启用实时分钟趋势修正"
            else:
                minute_note = "未启用分钟修正，保留基础技术分"
            trace.record("minute", technical, minute_note, 基础分=before_minute, 分钟趋势分=minute_trend,
                         数据质量=quote.metadata.get("intraday_quality", "unavailable"))

            kline_trend = quote.metadata.get("kline_trend_score")
            before_daily = technical
            if kline_trend is not None and quote.metadata.get("kline_count", 0) >= 20:
                technical = 0.70 * float(kline_trend) + 0.30 * technical
                daily_note = "启用日 K 趋势修正"
            else:
                daily_note = "未启用日 K 修正，保留上一步技术分"
            trace.record("daily", technical, daily_note, 上一步技术分=before_daily, 日K趋势分=kline_trend,
                         日K数量=quote.metadata.get("kline_count", 0))

            hot_score = float(quote.metadata.get("hot_score", 0.0) or 0.0)
            turnover = float(
                quote.metadata.get("universe_turnover_rate", quote.metadata.get("turnover_rate", 0.0)) or 0.0
            )
            # Hot-score is a cross-sectional activity signal, not a buy signal.
            hot_proxy = hot_score if hot_score > 0 else max(0.0, min(100.0, 50.0 + abs(quote.pct_change) * 3.0))
            activity_proxy = max(0.0, min(100.0, 45.0 + turnover * 2.0 + min(abs(quote.pct_change), 10.0)))
            sentiment = 0.65 * hot_proxy + 0.35 * activity_proxy
            trace.record("heat", hot_proxy, "使用输入热度" if hot_score > 0 else "无正热度输入，使用涨跌幅代理",
                         输入热度=hot_score, 涨跌幅百分比=quote.pct_change)
            trace.record("activity", activity_proxy, 换手率百分比=turnover, 涨跌幅百分比=quote.pct_change)
            trace.record("base_sentiment", sentiment, 热度分=hot_proxy, 活跃度分=activity_proxy)
            flow_live = quote.metadata.get("flow_quality") == "live"
            main_net = float(quote.metadata.get("main_net", 0.0) or 0.0)
            amount = max(quote.amount, 1.0)
            flow_score = max(0.0, min(100.0, 50.0 + main_net / amount * 100.0 * 8.0)) if flow_live else 50.0
            breadth_value = quote.metadata.get("market_up_ratio", 0.5)
            breadth_ratio = float(0.5 if breadth_value is None else breadth_value)
            breadth_score = max(0.0, min(100.0, breadth_ratio * 100.0))
            concept_valid = quote.metadata.get("concept_quality") in {"live", "cached"}
            sector_heat = float(quote.metadata.get("sector_heat_score", 50.0) or 50.0) if concept_valid else 50.0
            theme_valid = quote.metadata.get("theme_signal_quality") == "market_derived"
            theme_heat = float(quote.metadata.get("theme_heat_score", 50.0) or 50.0) if theme_valid else 50.0
            short_phase = str(quote.metadata.get("short_sentiment_phase") or "none")
            short_confidence = float(quote.metadata.get("short_sentiment_confidence", 0.0) or 0.0)
            short_valid = (
                quote.metadata.get("short_sentiment_quality") == "market_derived"
                and short_phase in {"diffusion", "confirmation"}
                and bool(quote.metadata.get("short_sentiment_actionable"))
            )
            short_heat = float(quote.metadata.get("short_sentiment_score", 50.0) or 50.0) if short_valid else 50.0
            # Sector and theme are alternate views of the same cross-sectional
            # evidence, so share one bounded contribution instead of stacking.
            context_heat = max(sector_heat, theme_heat, short_heat)
            news_score = float(quote.metadata.get("news_score", 0.0) or 0.0)
            news_valid = quote.metadata.get("news_quality") in {"live", "cached"}
            news_proxy = max(0.0, min(100.0, 50.0 + news_score * 1.25)) if news_valid else 50.0
            trace.record("flow", flow_score, "使用实时资金" if flow_live else "资金非实时，使用中性50分；估算不作资金信号",
                         主力净流入元=main_net, 成交额元=quote.amount, 资金质量=quote.metadata.get("flow_quality", "unavailable"))
            trace.record("breadth", breadth_score,
                         "上涨比例缺失，取中性0.5" if quote.metadata.get("market_up_ratio") is None else "使用记录的上涨比例",
                         上涨比例=breadth_ratio)
            trace.record("context", context_heat,
                         "板块有效：live/cached；主题有效：market_derived；短线有效：market_derived＋扩散/确认阶段＋可执行。无效项取50分。",
                         板块热度=sector_heat, 板块有效=concept_valid, 主题热度=theme_heat, 主题有效=theme_valid,
                         短线热度=short_heat, 短线有效=short_valid)
            trace.record("news", news_proxy, "使用实时或缓存新闻评分" if news_valid else "消息未验证，使用中性50分",
                         新闻评分=news_score, 新闻质量=quote.metadata.get("news_quality", "unavailable"))
            base_sentiment = sentiment
            sentiment = 0.40 * sentiment + 0.22 * flow_score + 0.13 * breadth_score + 0.13 * context_heat + 0.12 * news_proxy
            trace.record("sentiment_total", sentiment, 基础情绪分=base_sentiment, 资金分=flow_score,
                         市场宽度分=breadth_score, 板块共振分=context_heat, 消息分=news_proxy)
            market_regime = str(quote.metadata.get("market_regime") or "unknown")
            market_advice = str(quote.metadata.get("market_advice") or "暂无大盘判断")
            market_summary = str(quote.metadata.get("market_context_summary") or "暂无大盘判断")

            risk = 0.0
            warnings = []
            if quote.pct_change >= 8:
                risk += trace.record("rise_risk", 35, 涨跌幅百分比=quote.pct_change)
                warnings.append("短线涨幅过高")
            elif quote.pct_change >= 5:
                risk += trace.record("rise_risk", 15, 涨跌幅百分比=quote.pct_change)
                warnings.append("短线涨幅偏高")
            if quote.pct_change <= -5:
                # A falling price is not automatically weak.  Reduce the
                # penalty when live flow and intraday/daily structure show
                # support; this is the "water-under" strong-stock case.
                support_signal = (
                    (flow_live and main_net > 0)
                    or (minute_trend is not None and float(minute_trend) >= 60)
                    or (kline_trend is not None and float(kline_trend) >= 60)
                )
                risk += trace.record("fall_risk", 10 if support_signal else 30, 涨跌幅百分比=quote.pct_change,
                                     有承接=support_signal, 实时资金=flow_live, 主力净流入元=main_net,
                                     分钟趋势分=minute_trend, 日K趋势分=kline_trend)
                warnings.append("盘中跌幅较大，但有承接" if support_signal else "盘中跌幅较大")
            if range_pct >= 12:
                risk += trace.record("range_risk", 15, 振幅百分比=range_pct,
                                     最高价=quote.high, 最低价=quote.low, 昨收=quote.pre_close)
                warnings.append("日内波动过大")
            if quote.stale:
                risk += trace.record("stale_risk", 45, 行情过期=quote.stale)
                warnings.append("使用缓存行情")
            if quote.amount <= 0:
                risk += trace.record("amount_risk", 20, 成交额元=quote.amount)
                warnings.append("成交额缺失")
            kline_risk = float(quote.metadata.get("kline_risk_score", 0.0) or 0.0)
            risk += trace.record("daily_risk", min(35.0, kline_risk * 0.45),
                                 "缺失输入按0处理" if quote.metadata.get("kline_risk_score") is None else "使用记录的日 K 风险分",
                                 日K风险分=kline_risk)
            intraday_risk = float(quote.metadata.get("intraday_risk_score", 0.0) or 0.0)
            risk += trace.record("minute_risk", min(20.0, intraday_risk * 0.35),
                                 "缺失输入按0处理" if quote.metadata.get("intraday_risk_score") is None else "使用记录的分钟风险分",
                                 分钟风险分=intraday_risk)
            if flow_live and main_net < 0:
                risk += trace.record("flow_risk", 10, 主力净流入元=main_net, 实时资金=flow_live)
                warnings.append("主力资金净流出")
            if quote.metadata.get("news_quality") == "live" and news_score <= -16:
                risk += trace.record("news_risk", 15, 新闻评分=news_score, 新闻质量="live")
                warnings.append("消息面偏谨慎")
            if short_phase == "exhaustion":
                risk += trace.record("short_risk", 20, 短线阶段=short_phase)
                warnings.append("短线板块扩散转弱")
            if market_regime in {"broad_weak", "weak", "mixed_weak"}:
                warnings.append(market_advice)
            sector_stats = quote.metadata.get("sector_stats") or {}
            if sector_stats.get("stock_count", 0) >= 2 and float(sector_stats.get("up_ratio", 0.5)) < 0.35:
                risk += trace.record("sector_risk", 10, 板块股票数=sector_stats.get("stock_count"),
                                     板块上涨比例=sector_stats.get("up_ratio"))
                warnings.append("所属板块弱于市场")
            structure_votes = sum((
                technical >= 60,
                minute_trend is not None and float(minute_trend) >= 60,
                kline_trend is not None and float(kline_trend) >= 60,
                flow_live and main_net > 0,
                (concept_valid and sector_heat >= 60) or (theme_valid and theme_heat >= 70) or short_valid,
            ))
            if structure_votes >= 3:
                trend = "强势承接" if quote.pct_change < 0 else "偏强"
            elif structure_votes >= 2:
                trend = "修复中" if quote.pct_change < 0 else "震荡偏强"
            elif quote.pct_change < -1.5:
                trend = "偏弱"
            else:
                trend = "震荡"
            execution_reject_reasons = []
            if quote.stale:
                execution_reject_reasons.append("行情已过期")
            if quote.amount <= 0:
                execution_reject_reasons.append("成交额缺失")
            limit = 19.5 if quote.code.startswith(("3", "68")) else 9.5
            if quote.pct_change >= limit:
                execution_reject_reasons.append("接近涨停，无法按正常价格确认入场")
            elif quote.pct_change <= -limit:
                execution_reject_reasons.append("接近跌停，交易执行风险高")
            if quote.metadata.get("news_quality") in {"live", "cached"} and news_score <= -24:
                execution_reject_reasons.append("存在可验证的重大负面消息")
            trace.record("risk_total", round(min(100.0, risk), 2), 未封顶风险合计=risk)
            trace.record("safety", 100.0 - round(min(100.0, risk), 2), 风险分=round(min(100.0, risk), 2))
            # These are upstream scores, not a recomputation from today's bars.
            source_note = "公式为系统腾讯行情指标规则；本次分数采用已记录的上游输入，缺失指标不反推。其他来源或回放数据可能使用不同规则。"
            trace.record("daily_input", kline_trend, source_note,
                         来源=quote.metadata.get("kline_source"),
                         **{label: quote.metadata.get(key) for key, label in (
                             ("close", "收盘价"), ("ma5", "MA5"), ("ma10", "MA10"), ("ma20", "MA20"),
                             ("ma60", "MA60"), ("ret20", "20日涨跌幅百分比"))})
            trace.record("minute_input", minute_trend, source_note,
                         来源=quote.metadata.get("intraday_source"),
                         **{label: quote.metadata.get(key) for key, label in (
                             ("intraday_last_price", "分钟最新价"), ("intraday_vwap", "成交量加权均价"),
                             ("intraday_ret_from_open", "分钟开盘后涨跌幅百分比"))})
            trace.record("daily_risk_input", quote.metadata.get("kline_risk_score"), source_note,
                         **{label: quote.metadata.get(key) for key, label in (
                             ("close", "收盘价"), ("ma20", "MA20"), ("rsi14", "RSI14"),
                             ("ret5", "5日涨跌幅百分比"), ("volume_ratio", "5日与20日均量比"))})
            trace.record("minute_risk_input", quote.metadata.get("intraday_risk_score"), source_note,
                         **{label: quote.metadata.get(key) for key, label in (
                             ("intraday_position", "分钟日内位置"), ("intraday_ret_5bars", "近5根涨跌幅百分比"),
                             ("intraday_volume_ratio", "分钟量比"))})
            result.append(FeatureSet(
                quote=quote,
                momentum_score=round(momentum, 2),
                liquidity_score=round(liquidity, 2),
                risk_score=round(min(100.0, risk), 2),
                trend_label=trend,
                technical_score=round(technical, 2),
                sentiment_score=round(sentiment, 2),
                data_quality=self._quality_tier(quote),
                extra={
                    "warnings": warnings,
                    "range_pct": round(range_pct, 2),
                    "intraday_position": round(intraday_position, 3),
                    "minute_trend_score": round(float(minute_trend), 2) if minute_trend is not None else None,
                    "structure_votes": structure_votes,
                    "open_direction_pct": round(open_direction, 2),
                    "hot_score": round(hot_score, 2),
                    "turnover_rate": round(turnover, 2),
                    "analysis_scope": quote.metadata.get("analysis_scope", "realtime_proxy"),
                    "quality_tier": self._quality_tier(quote),
                    "quality_score": self._quality_score(quote),
                    "sector_name": quote.metadata.get("primary_sector", "其他"),
                    "concepts": quote.metadata.get("concepts", []),
                    "sector_heat_score": round(sector_heat, 2),
                    "theme_heat_score": round(theme_heat, 2),
                    "theme_signal_used": theme_valid,
                    "theme_signal_quality": quote.metadata.get("theme_signal_quality", "unavailable"),
                    "theme_catalyst_status": quote.metadata.get("theme_catalyst_status", "unavailable"),
                    "theme_summary": quote.metadata.get("theme_summary", "未检测到显著板块共振"),
                    "theme_signals": quote.metadata.get("theme_signals", []),
                    "short_sentiment_signal_used": short_valid,
                    "short_sentiment_phase": short_phase,
                    "short_sentiment_score": round(short_heat, 2),
                    "short_sentiment_confidence": round(short_confidence, 3),
                    "short_sentiment_role": quote.metadata.get("short_sentiment_role", "none"),
                    "short_sentiment_summary": quote.metadata.get("short_sentiment_summary", "未检测到龙头点火与板块扩散"),
                    "short_sentiment_signals": quote.metadata.get("short_sentiment_signals", []),
                    "flow_score": round(flow_score, 2),
                    "flow_signal_used": flow_live,
                    "sector_signal_used": concept_valid,
                    "news_signal_used": news_valid,
                    "execution_reject_reasons": execution_reject_reasons,
                    "news_score": round(news_score, 2),
                    "news_summary": quote.metadata.get("news_summary", "消息面未获取"),
                    "market_regime": market_regime,
                    "market_regime_label": quote.metadata.get("market_regime_label", "市场状态未知"),
                    "market_advice": market_advice,
                    "market_context_summary": market_summary,
                    "market_context_quality": quote.metadata.get("market_context_quality", "unavailable"),
                    "market_context_scope": quote.metadata.get("market_context_scope", "hot_universe_proxy"),
                    "market_relative_strength": quote.metadata.get("market_relative_strength", 0.0),
                    "news_positive_count": quote.metadata.get("news_positive_count", 0),
                    "news_negative_count": quote.metadata.get("news_negative_count", 0),
                    **quote.metadata,
                    "raw_score_trace": {
                        "version": "realtime-score-trace-v1",
                        "groups": trace.groups({"technical_score": round(technical, 2),
                                                "sentiment_score": round(sentiment, 2),
                                                "liquidity_score": round(liquidity, 2),
                                                "risk_score": round(min(100.0, risk), 2)}),
                    },
                },
            ))
        return result

    @staticmethod
    def _quality_tier(quote: QuoteSnapshot) -> str:
        if quote.stale:
            return "invalid"
        explicit = str(quote.metadata.get("quality_tier") or "")
        if explicit:
            return explicit
        legacy = str(quote.metadata.get("analysis_scope") or "realtime_proxy")
        return {
            "stale": "invalid",
            "realtime_proxy": "realtime",
            "technical_proxy": "technical_core",
            "technical_sentiment": "technical_full",
        }.get(legacy, legacy)

    @classmethod
    def _quality_score(cls, quote: QuoteSnapshot) -> float:
        explicit = quote.metadata.get("quality_score")
        if explicit is not None:
            try:
                return round(max(0.0, min(100.0, float(explicit))), 2)
            except (TypeError, ValueError):
                pass
        kline_live = quote.metadata.get("kline_quality") == "live" and int(quote.metadata.get("kline_count", 0) or 0) >= 20
        intraday_live = quote.metadata.get("intraday_quality") == "live"
        flow_quality = quote.metadata.get("flow_quality")
        concept_valid = quote.metadata.get("concept_quality") in {"live", "cached"}
        news_checked = quote.metadata.get("news_quality") in {"live", "cached", "checked_no_event"}
        return round(
            25
            + (25 if kline_live else 0)
            + (20 if intraday_live else 0)
            + (15 if flow_quality == "live" else 3 if flow_quality == "estimated" else 0)
            + (8 if concept_valid else 0)
            + (7 if news_checked else 0),
            2,
        )
