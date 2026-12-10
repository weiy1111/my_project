from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Sequence

from domain.models import QuoteSnapshot
from features.market_context import MarketContextDetector

from .fund_flow import TencentFundFlowProxyProvider
from .kline import TencentDailyKlineProvider
from .intraday import TencentIntradayProvider
from .concepts import TencentConceptProvider
from .news import TencentNewsProvider

logger = logging.getLogger(__name__)


class MarketFeatureEnricher:
    """Attach bounded historical and capital-flow evidence to live quotes."""

    def __init__(self, max_symbols: int = 40, workers: int = 8, kline=None, intraday=None, fund_flow=None, concepts=None, news_limit: int = 20, news=None, news_research=None, ifind=None, theme_detector=None, short_sentiment_detector=None, market_context_detector=None) -> None:
        self.max_symbols = max(0, max_symbols)
        self.workers = max(1, workers)
        self.kline = kline or TencentDailyKlineProvider()
        self.intraday = intraday or TencentIntradayProvider()
        self.fund_flow = fund_flow or TencentFundFlowProxyProvider()
        self.concepts = concepts or TencentConceptProvider(workers=workers)
        self.news_limit = max(0, news_limit)
        self.news = news or TencentNewsProvider(workers=min(workers, 6))
        self.news_research = news_research
        self.ifind = ifind
        self.theme_detector = theme_detector
        self.short_sentiment_detector = short_sentiment_detector
        self.market_context_detector = market_context_detector or MarketContextDetector()

    def enrich(self, quotes: Sequence[QuoteSnapshot], universe: Sequence[Any] = ()) -> list[QuoteSnapshot]:
        if not quotes or self.max_symbols == 0:
            return list(quotes)
        ranking = {str(item.get("code")): float(item.get("hot_score", 0) or 0) for item in universe if isinstance(item, dict)}
        selected = sorted(quotes, key=lambda quote: ranking.get(quote.code, float(quote.metadata.get("hot_score", 0) or 0)), reverse=True)[: self.max_symbols]
        metrics: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=self.workers) as executor:
            futures = {executor.submit(self.kline.fetch, quote.code): quote.code for quote in selected}
            intraday_futures = {executor.submit(self.intraday.fetch, quote.code): quote.code for quote in selected}
            for future in as_completed(futures):
                code = futures[future]
                try:
                    metrics[code] = future.result().to_dict()
                except Exception as exc:
                    metrics[code] = {"kline_error": str(exc), "kline_source": "", "kline_quality": "unavailable"}
                    logger.debug("kline enrichment failed for %s: %s", code, exc)
            for future in as_completed(intraday_futures):
                code = intraday_futures[future]
                try:
                    metrics[code] = {**metrics.get(code, {}), **future.result().to_dict()}
                except Exception as exc:
                    metrics.setdefault(code, {}).update({"intraday_error": str(exc), "intraday_source": "", "intraday_quality": "unavailable"})
                    logger.debug("intraday enrichment failed for %s: %s", code, exc)
        try:
            flows = self.fund_flow.fetch([quote.code for quote in selected])
        except Exception as exc:
            flows = {}
            logger.debug("fund flow enrichment failed: %s", exc)
        try:
            # SectorCacheProvider is local-first and Tencent's quote endpoint
            # has no stable industry field. Loading all rows here gives theme
            # breadth full cross-sectional coverage without consuming iFinD.
            concept_rows = self.concepts.fetch([quote.code for quote in quotes])
        except Exception as exc:
            concept_rows = {}
            logger.debug("concept enrichment failed: %s", exc)
        news_rows: dict[str, dict[str, Any]] = {}
        if self.news_research is not None:
            try:
                news_rows = self.news_research.fetch(selected)
            except Exception as exc:
                logger.debug("news research enrichment failed: %s", exc)
        elif self.news_limit:
            news_selected = selected[: self.news_limit]
            try:
                news_rows = self.news.fetch(news_selected)
            except Exception as exc:
                logger.debug("news enrichment failed: %s", exc)
        if self.ifind:
            try:
                ifind_rows = self.ifind.fetch(selected)
            except Exception as exc:
                ifind_rows = {}
                logger.debug("iFinD enrichment failed: %s", exc)
        else:
            ifind_rows = {}
        cache_update = getattr(self.concepts, "update", None)
        if callable(cache_update) and concept_rows:
            cache_update(concept_rows)
        if callable(cache_update) and ifind_rows:
            cache_update(ifind_rows)
        valid_changes = [quote.pct_change for quote in quotes]
        up_count = sum(1 for value in valid_changes if value > 0)
        down_count = sum(1 for value in valid_changes if value < 0)
        breadth = {
            "market_quote_count": len(valid_changes),
            "market_up_count": up_count,
            "market_down_count": down_count,
            "market_up_ratio": round(up_count / len(valid_changes), 4) if valid_changes else 0.0,
            "market_avg_pct_change": round(sum(valid_changes) / len(valid_changes), 3) if valid_changes else 0.0,
        }
        self.market_context_detector.attach(quotes)
        for quote in quotes:
            quote.metadata.update(breadth)
            if quote.code in metrics:
                quote.metadata.update(metrics[quote.code])
            else:
                quote.metadata.setdefault("kline_quality", "not_selected")
            if quote.code in flows:
                quote.metadata.update(flows[quote.code])
            else:
                quote.metadata.setdefault("flow_quality", "unavailable")
            if quote.code in concept_rows:
                quote.metadata.update(concept_rows[quote.code])
            else:
                quote.metadata.setdefault("concept_quality", "unavailable")
            if quote.code in news_rows:
                quote.metadata.update(news_rows[quote.code])
            else:
                quote.metadata.setdefault("news_quality", "not_selected")
            if quote.code in ifind_rows:
                quote.metadata.update(ifind_rows[quote.code])
            quote.metadata.setdefault("analysis_scope", "realtime")
            kline_live = (
                quote.metadata.get("kline_quality") == "live"
                and int(quote.metadata.get("kline_count", 0) or 0) >= 20
            )
            intraday_live = quote.metadata.get("intraday_quality") == "live"
            flow_live = quote.metadata.get("flow_quality") == "live"
            concept_valid = quote.metadata.get("concept_quality") in {"live", "cached"}
            news_checked = quote.metadata.get("news_quality") in {"live", "cached", "checked_no_event"}
            missing = []
            if not kline_live:
                missing.append("daily_kline")
            if not intraday_live:
                missing.append("intraday_kline")
            if not flow_live:
                missing.append("verified_fund_flow")
            if not concept_valid:
                missing.append("sector_concept")
            if not news_checked:
                missing.append("news_evidence")
            quality_score = (
                25
                + (25 if kline_live else 0)
                + (20 if intraday_live else 0)
                + (15 if flow_live else 3 if quote.metadata.get("flow_quality") == "estimated" else 0)
                + (8 if concept_valid else 0)
                + (7 if news_checked else 0)
            )
            if quote.stale:
                quality_tier = "invalid"
            elif kline_live and intraday_live:
                context_count = sum((flow_live, concept_valid, news_checked))
                quality_tier = "technical_full" if context_count == 3 else "technical_enriched" if context_count else "technical_core"
            else:
                quality_tier = "realtime"
            quote.metadata.update({
                "quality_tier": quality_tier,
                "quality_score": quality_score,
                "missing_evidence": missing,
                "analysis_scope": quality_tier,
            })
        self._attach_sector_stats(quotes)
        if self.theme_detector is not None:
            self.theme_detector.attach(quotes)
        if self.short_sentiment_detector is not None:
            self.short_sentiment_detector.attach(quotes)
        if self.theme_detector is not None or self.short_sentiment_detector is not None:
            for quote in quotes:
                short_phase = quote.metadata.get("short_sentiment_phase")
                has_market_context = (
                    quote.metadata.get("theme_signal_quality") == "market_derived"
                    or (
                        quote.metadata.get("short_sentiment_quality") == "market_derived"
                        and short_phase in {"diffusion", "confirmation"}
                        and bool(quote.metadata.get("short_sentiment_actionable"))
                    )
                )
                if not has_market_context:
                    continue
                missing = list(quote.metadata.get("missing_evidence") or [])
                quote.metadata["missing_evidence"] = [item for item in missing if item != "sector_concept"]
                quote.metadata["quality_score"] = min(
                    100.0, float(quote.metadata.get("quality_score", 0.0) or 0.0) + 8.0
                )
                if quote.metadata.get("quality_tier") == "technical_core":
                    quote.metadata["quality_tier"] = "technical_enriched"
                    quote.metadata["analysis_scope"] = "technical_enriched"
        return list(quotes)

    @staticmethod
    def _attach_sector_stats(quotes: Sequence[QuoteSnapshot]) -> None:
        buckets: dict[str, list[QuoteSnapshot]] = {}
        for quote in quotes:
            sector = str(quote.metadata.get("primary_sector") or "").strip()
            concept_quality = quote.metadata.get("concept_quality")
            if concept_quality is None:
                # Preserve a neutral synthetic bucket for direct feature tests
                # and callers that use this helper without enrichment metadata.
                sector = sector or "其他"
            valid = (
                concept_quality is None
                or (
                    concept_quality in {"live", "cached"}
                    and sector
                    and sector not in {"其他", "未分类", "腾讯未提供", "腾讯未提供板块"}
                )
            )
            if valid:
                buckets.setdefault(sector, []).append(quote)
            else:
                quote.metadata["sector_stats"] = {
                    "sector": "未分类",
                    "sector_quality": "unavailable",
                    "stock_count": 0,
                    "up_count": 0,
                    "down_count": 0,
                    "up_ratio": 0.0,
                    "avg_pct_change": 0.0,
                    "heat_score": 50.0,
                    "limit_up_count": 0,
                    "limit_down_count": 0,
                    "breadth_score": 50.0,
                }
                quote.metadata["sector_heat_score"] = 50.0
        for sector, rows in buckets.items():
            changes = [quote.pct_change for quote in rows]
            up_ratio = sum(1 for change in changes if change > 0) / len(changes)
            avg_change = sum(changes) / len(changes)
            avg_hot = sum(float(quote.metadata.get("hot_score", 0) or 0) for quote in rows) / len(rows)
            heat = max(0.0, min(100.0, up_ratio * 55 + max(0.0, min(25.0, avg_change * 4)) + min(20.0, avg_hot * 0.2)))
            summary = {
                "sector": sector,
                "sector_quality": "live",
                "stock_count": len(rows),
                "up_count": sum(1 for change in changes if change > 0),
                "down_count": sum(1 for change in changes if change < 0),
                "up_ratio": round(up_ratio, 4),
                "avg_pct_change": round(avg_change, 3),
                "heat_score": round(heat, 2),
                "limit_up_count": sum(1 for quote in rows if quote.pct_change >= (19.5 if quote.code.startswith(("3", "68")) else 9.5)),
                "limit_down_count": sum(1 for quote in rows if quote.pct_change <= (-19.5 if quote.code.startswith(("3", "68")) else -9.5)),
            }
            summary["breadth_score"] = round(max(0.0, min(100.0, summary["up_ratio"] * 60 + summary["limit_up_count"] * 8 - summary["limit_down_count"] * 10)), 2)
            for quote in rows:
                quote.metadata["sector_stats"] = summary
                quote.metadata["sector_heat_score"] = summary["heat_score"]
