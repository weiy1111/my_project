from __future__ import annotations

import json
from datetime import date

from app.config import Settings
from app.market_schedule import AShareMarketSchedule
from data.index_regime import TencentIndexDailyProvider, TencentIndexRegimeProvider
from data.etf_regime import ETFRegimeService
from data.cache import FallbackProvider, QuoteCache
from data.artifacts import SnapshotStore
from data.auction import TencentAuctionProvider
from data.archive import DailyMarketArchive
from data.dynamic import DynamicHotQuoteProvider
from data.enrichment import MarketFeatureEnricher
from data.sector_cache import SectorCacheProvider
from data.ifind import IfindFeatureProvider
from data.news_research import CommandNewsResearchProvider, NewsResearchProvider
from data.tencent import TencentProvider
from data.universe import TencentUniverseProvider
from decision.rule import RuleDecisionProvider
from decision.semif import SemIfDecisionProvider, SemIfGateConfig
from decision.mimo import MiMoDecisionProvider
from decision.openai import OpenAIDecisionProvider
from features.theme import MarketThemeDetector
from features.short_term_sentiment import ShortTermSentimentDetector
from notification.console import ConsoleNotifier
from notification.feishu_cli import FeishuCliNotifier
from notification.webhooks import DingTalkNotifier, FeishuNotifier, WeComNotifier
from storage.sqlite import SQLiteRepository
from universe.filters import eligible_codes


def build_news_research_provider(settings: Settings):
    if settings.news_research_enabled and settings.news_research_command:
        return CommandNewsResearchProvider(
            command=settings.news_research_command,
            timeout=settings.news_research_timeout,
            max_symbols=settings.news_research_max_symbols,
            refresh_interval_seconds=settings.news_research_refresh_seconds,
            path=settings.news_research_path,
            limit=settings.news_research_limit,
            max_age_seconds=settings.news_research_max_age_seconds,
        )
    if settings.news_research_enabled:
        return NewsResearchProvider(
            path=settings.news_research_path,
            limit=settings.news_research_limit,
            max_age_seconds=settings.news_research_max_age_seconds,
        )
    return None


def build_pipeline(channels: list[str], settings: Settings | None = None, include_star: bool = False):
    from app.pipeline import MonitorPipeline

    settings = settings or Settings()
    theme_detector = MarketThemeDetector(
        config_path=settings.theme_groups_path,
        min_members=settings.theme_min_members,
        min_heat_score=settings.theme_min_heat_score,
    ) if settings.theme_detection_enabled else None
    theme_watch_codes = sorted({
        code
        for group in (theme_detector.groups if theme_detector is not None else [])
        for code in group["codes"]
    })
    tencent_quotes = TencentProvider()
    tencent_auction = TencentAuctionProvider()
    quote_provider = FallbackProvider(tencent_quotes, None, QuoteCache(settings.cache_path))
    universe_provider = TencentUniverseProvider(
        limit=settings.universe_limit,
        include_star=include_star,
        cache_path=settings.universe_cache_path,
        cache_ttl=settings.universe_cache_ttl,
        quote_provider=tencent_quotes,
        auction_provider=tencent_auction,
    )
    provider = DynamicHotQuoteProvider(universe_provider, quote_provider, explicit_codes=theme_watch_codes)
    notifiers = []
    for channel in channels:
        if channel == "console":
            notifiers.append(ConsoleNotifier())
        elif channel in {"feishu", "feishu-cli"} and settings.feishu_chat_id:
            notifiers.append(FeishuCliNotifier(
                chat_id=settings.feishu_chat_id,
                profile=settings.feishu_cli_profile,
                executable=settings.feishu_cli_path,
                timeout=settings.feishu_cli_timeout,
            ))
        elif channel == "feishu" and settings.feishu_webhook:
            notifiers.append(FeishuNotifier(settings.feishu_webhook))
        elif channel == "wecom" and settings.wecom_webhook:
            notifiers.append(WeComNotifier(settings.wecom_webhook))
        elif channel == "dingtalk" and settings.dingtalk_webhook:
            notifiers.append(DingTalkNotifier(settings.dingtalk_webhook))
        elif channel != "console":
            raise ValueError(f"channel {channel!r} 未配置 FEISHU_CHAT_ID 或 webhook")
    gate_config = SemIfGateConfig(
        model_weight=settings.decision_model_weight,
        baseline_weight=settings.decision_baseline_weight,
        min_pass_probability=settings.decision_min_confidence,
        min_combined_score=settings.decision_min_combined_score,
        max_risk_score=settings.decision_max_risk_score,
        temperature=settings.semif_temperature,
        require_technical_sentiment=settings.decision_require_technical_sentiment,
        min_quality_tier=settings.decision_min_quality_tier,
        min_quality_score=settings.decision_min_quality_score,
        reject_limit_move=settings.decision_reject_limit_move,
        core_min_pass_probability=settings.decision_core_min_confidence,
        core_min_combined_score=settings.decision_core_min_combined_score,
    )
    if settings.decision_provider == "mimo":
        decision_provider = MiMoDecisionProvider(
            model=settings.mimo_model,
            expected_model=settings.mimo_expected_model,
            api_key=settings.mimo_api_key,
            base_url=settings.mimo_base_url,
            opencode_config_path=settings.mimo_opencode_config,
            opencode_provider=settings.mimo_opencode_provider,
            timeout=settings.mimo_timeout,
            retries=settings.mimo_retries,
            max_tokens=settings.mimo_max_tokens,
            extra_headers=json.loads(settings.mimo_extra_headers_json),
            config=gate_config,
        )
    elif settings.decision_provider == "openai":
        decision_provider = OpenAIDecisionProvider(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            expected_model=settings.openai_expected_model,
            base_url=settings.openai_base_url,
            timeout=settings.openai_timeout,
            retries=settings.openai_retries,
            reasoning_effort=settings.openai_reasoning_effort,
            extra_headers=json.loads(settings.openai_extra_headers_json),
            config=gate_config,
        )
    elif settings.decision_provider == "semif" or settings.semif_enabled:
        decision_provider = SemIfDecisionProvider(
            model=settings.semif_model,
            revision=settings.semif_revision,
            source_path=settings.semif_source_path,
            device=settings.semif_device,
            dtype=settings.semif_dtype,
            max_tokens=settings.semif_max_tokens,
            config=gate_config,
        )
    elif settings.decision_provider == "rule":
        decision_provider = RuleDecisionProvider()
    else:
        raise ValueError("DECISION_PROVIDER must be mimo, openai, semif, or rule")
    ifind = IfindFeatureProvider(
        max_symbols=settings.enrichment_limit,
        news_limit=settings.ifind_news_limit,
        performance_enabled=settings.ifind_performance_enabled,
        quote_enabled=settings.ifind_quote_enabled,
    ) if settings.ifind_enabled else None
    news_research = build_news_research_provider(settings)
    short_sentiment_detector = ShortTermSentimentDetector(
        theme_detector=theme_detector,
        history_minutes=settings.short_sentiment_history_minutes,
        min_followers=settings.short_sentiment_min_followers,
        ignition_return_3m=settings.short_sentiment_ignition_return_3m,
        ignition_amount_ratio=settings.short_sentiment_ignition_amount_ratio,
        min_confidence=settings.short_sentiment_min_confidence,
        state_path=settings.short_sentiment_state_path,
    ) if settings.short_sentiment_enabled and theme_detector is not None else None
    repository = SQLiteRepository(settings.db_path)
    stored_context = repository.latest_market_context()
    index_provider = TencentIndexRegimeProvider(
        # Long-term market-cycle stages need enough history to locate the
        # current bull-cycle start; the regular KDJ panel remains unchanged.
        kline=TencentIndexDailyProvider(count=1200),
        ttl_seconds=settings.index_refresh_seconds,
        weights=json.loads(settings.index_weights_json),
        schedule=AShareMarketSchedule(holidays={
            date.fromisoformat(item.strip()) for item in settings.trading_holidays.split(",") if item.strip()
        }),
        initial_context=stored_context["payload"] if stored_context else None,
    )
    etf_provider = ETFRegimeService(
        ttl_seconds=settings.index_refresh_seconds,
        schedule=AShareMarketSchedule(holidays={
            date.fromisoformat(item.strip()) for item in settings.trading_holidays.split(",") if item.strip()
        }),
        cache_path="data/etf_regime_cache.json",
    )
    return MonitorPipeline(
        provider=provider,
        decision_provider=decision_provider,
        notifiers=notifiers,
        repository=repository,
        index_regime_provider=index_provider,
        etf_regime_provider=etf_provider,
        snapshot_store=SnapshotStore(settings.snapshot_dir),
        archive_store=DailyMarketArchive(settings.archive_dir),
        enricher=MarketFeatureEnricher(
            settings.enrichment_limit,
            settings.enrichment_workers,
            news_limit=settings.news_limit,
            news_research=news_research,
            ifind=ifind,
            concepts=SectorCacheProvider(settings.sector_cache_path, settings.sector_cache_max_age_days),
            theme_detector=theme_detector,
            short_sentiment_detector=short_sentiment_detector,
        ),
        model_cooldown_seconds=settings.decision_model_cooldown_seconds,
        model_max_calls_per_cycle=settings.decision_model_max_calls_per_cycle,
        model_stability_window=settings.decision_model_stability_window,
        model_stability_minimum=settings.decision_model_stability_minimum,
        breadth_path=settings.universe_cache_path,
    )


def parse_codes(value: str | None) -> list[str]:
    if not value:
        return []
    return eligible_codes(value.split(","))
