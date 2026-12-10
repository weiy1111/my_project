from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


@dataclass(frozen=True)
class Settings:
    index_refresh_seconds: int = int(os.getenv("INDEX_REFRESH_SECONDS", "600"))
    # When false, the monitor only refreshes index context and index alerts.
    # Stock scanning, recommendation, model calls and their storage are skipped.
    stock_recommendation_enabled: bool = os.getenv("STOCK_RECOMMENDATION_ENABLED", "false").lower() in {"1", "true", "yes", "on"}
    index_weights_json: str = os.getenv("INDEX_WEIGHTS_JSON", '{"sh000001":0.30,"sh000300":0.25,"sz399006":0.25,"sh000688":0.20}')
    db_path: str = os.getenv("MONITOR_DB_PATH", "data/monitor.db")
    cache_path: str = os.getenv("MONITOR_CACHE_PATH", "data/quotes.json")
    snapshot_dir: str = os.getenv("MONITOR_SNAPSHOT_DIR", "data/snapshots")
    archive_dir: str = os.getenv("MONITOR_ARCHIVE_DIR", "data/market_data")
    enrichment_limit: int = int(os.getenv("MONITOR_ENRICHMENT_LIMIT", "40"))
    enrichment_workers: int = int(os.getenv("MONITOR_ENRICHMENT_WORKERS", "8"))
    news_limit: int = int(os.getenv("MONITOR_NEWS_LIMIT", "20"))
    news_research_enabled: bool = os.getenv("NEWS_RESEARCH_ENABLED", "false").lower() in {"1", "true", "yes", "on"}
    news_research_path: str = os.getenv("NEWS_RESEARCH_PATH", "data/news_research.jsonl")
    news_research_limit: int = int(os.getenv("NEWS_RESEARCH_LIMIT", "5"))
    news_research_max_age_seconds: int = int(os.getenv("NEWS_RESEARCH_MAX_AGE_SECONDS", "86400"))
    news_research_command: str = os.getenv("NEWS_RESEARCH_COMMAND", "").strip()
    news_research_timeout: float = float(os.getenv("NEWS_RESEARCH_TIMEOUT", "60"))
    news_research_max_symbols: int = int(os.getenv("NEWS_RESEARCH_MAX_SYMBOLS", "8"))
    news_research_refresh_seconds: int = int(os.getenv("NEWS_RESEARCH_REFRESH_SECONDS", "900"))
    ifind_enabled: bool = os.getenv("IFIND_ENABLED", "false").lower() in {"1", "true", "yes", "on"}
    ifind_auth_token: str = os.getenv("IFIND_AUTH_TOKEN", "")
    ifind_agent_name: str = os.getenv("IFIND_AGENT_NAME", "codex")
    ifind_base_url: str = os.getenv("IFIND_BASE_URL", "https://api-mcp.51ifind.com:8643/ds-mcp-servers")
    ifind_news_limit: int = int(os.getenv("IFIND_NEWS_LIMIT", "5"))
    ifind_performance_enabled: bool = os.getenv("IFIND_PERFORMANCE_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
    ifind_quote_enabled: bool = os.getenv("IFIND_QUOTE_ENABLED", "false").lower() in {"1", "true", "yes", "on"}
    universe_cache_path: str = os.getenv("MONITOR_UNIVERSE_CACHE_PATH", "data/hot_universe_tencent.json")
    universe_limit: int = int(os.getenv("MONITOR_UNIVERSE_LIMIT", "300"))
    universe_cache_ttl: int = int(os.getenv("MONITOR_UNIVERSE_CACHE_TTL", "300"))
    sector_cache_path: str = os.getenv("MONITOR_SECTOR_CACHE_PATH", "data/stock_sector_cache.json")
    sector_cache_max_age_days: int = int(os.getenv("MONITOR_SECTOR_CACHE_MAX_AGE_DAYS", "30"))
    theme_detection_enabled: bool = os.getenv("THEME_DETECTION_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
    theme_groups_path: str = os.getenv("THEME_GROUPS_PATH", "data/theme_groups.json")
    theme_min_members: int = int(os.getenv("THEME_MIN_MEMBERS", "3"))
    theme_min_heat_score: float = float(os.getenv("THEME_MIN_HEAT_SCORE", "70"))
    short_sentiment_enabled: bool = os.getenv("SHORT_SENTIMENT_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
    short_sentiment_history_minutes: int = int(os.getenv("SHORT_SENTIMENT_HISTORY_MINUTES", "20"))
    short_sentiment_min_followers: int = int(os.getenv("SHORT_SENTIMENT_MIN_FOLLOWERS", "2"))
    short_sentiment_ignition_return_3m: float = float(os.getenv("SHORT_SENTIMENT_IGNITION_RETURN_3M", "2.0"))
    short_sentiment_ignition_amount_ratio: float = float(os.getenv("SHORT_SENTIMENT_IGNITION_AMOUNT_RATIO", "1.8"))
    short_sentiment_min_confidence: float = float(os.getenv("SHORT_SENTIMENT_MIN_CONFIDENCE", "0.70"))
    short_sentiment_state_path: str = os.getenv("SHORT_SENTIMENT_STATE_PATH", "data/short_term_sentiment_state.json")
    feishu_webhook: str = os.getenv("FEISHU_WEBHOOK_URL", "")
    wecom_webhook: str = os.getenv("WECOM_WEBHOOK_URL", "")
    dingtalk_webhook: str = os.getenv("DINGTALK_WEBHOOK_URL", "")
    feishu_cli_path: str = os.getenv("FEISHU_CLI_PATH", "lark-cli")
    feishu_cli_profile: str = os.getenv("FEISHU_CLI_PROFILE", "")
    feishu_chat_id: str = os.getenv("FEISHU_CHAT_ID", "")
    feishu_cli_timeout: float = float(os.getenv("FEISHU_CLI_TIMEOUT", "20"))
    trading_holidays: str = os.getenv("MONITOR_TRADING_HOLIDAYS", "")
    auction_interval: int = int(os.getenv("MONITOR_AUCTION_INTERVAL", "60"))
    semif_enabled: bool = os.getenv("SEMIF_ENABLED", "false").lower() in {"1", "true", "yes", "on"}
    semif_model: str = os.getenv("SEMIF_MODEL", "Qwen/Qwen3.5-4B")
    semif_revision: str = os.getenv("SEMIF_REVISION", "")
    semif_source_path: str = os.getenv("SEMIF_SOURCE_PATH", "")
    semif_device: str = os.getenv("SEMIF_DEVICE", "auto")
    semif_dtype: str = os.getenv("SEMIF_DTYPE", "bfloat16")
    semif_max_tokens: int = int(os.getenv("SEMIF_MAX_TOKENS", "4096"))
    semif_model_weight: float = float(os.getenv("SEMIF_MODEL_WEIGHT", "0.70"))
    semif_baseline_weight: float = float(os.getenv("SEMIF_BASELINE_WEIGHT", "0.30"))
    semif_min_pass_probability: float = float(os.getenv("SEMIF_MIN_PASS_PROBABILITY", "0.70"))
    semif_min_combined_score: float = float(os.getenv("SEMIF_MIN_COMBINED_SCORE", "0.68"))
    semif_max_risk_score: float = float(os.getenv("SEMIF_MAX_RISK_SCORE", "45"))
    semif_temperature: float = float(os.getenv("SEMIF_TEMPERATURE", "1.0"))
    semif_require_technical_sentiment: bool = os.getenv("SEMIF_REQUIRE_TECHNICAL_SENTIMENT", "true").lower() in {"1", "true", "yes", "on"}
    decision_provider: str = os.getenv("DECISION_PROVIDER", "mimo").lower()
    mimo_model: str = os.getenv("MIMO_MODEL", "xiaomi/mimo-v2.6-pro")
    mimo_expected_model: str = os.getenv("MIMO_EXPECTED_MODEL", "mimo-v2.6-pro")
    mimo_api_key: str = os.getenv("MIMO_API_KEY", "")
    mimo_base_url: str = os.getenv("MIMO_BASE_URL", "")
    mimo_opencode_config: str = os.getenv("MIMO_OPENCODE_CONFIG", "~/.config/opencode/opencode.json")
    mimo_opencode_provider: str = os.getenv("MIMO_OPENCODE_PROVIDER", "Mify-Xiaomi")
    mimo_timeout: float = float(os.getenv("MIMO_TIMEOUT", "60"))
    mimo_retries: int = int(os.getenv("MIMO_RETRIES", "1"))
    mimo_max_tokens: int = int(os.getenv("MIMO_MAX_TOKENS", "1024"))
    mimo_extra_headers_json: str = os.getenv("MIMO_EXTRA_HEADERS_JSON", "{}")
    openai_api_key: str = os.getenv("OPENAI_API_KEY", os.getenv("CODEX_GATE_API_KEY", ""))
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-5.2")
    openai_expected_model: str = os.getenv("OPENAI_EXPECTED_MODEL", "gpt-5.6-luna")
    openai_base_url: str = os.getenv("OPENAI_BASE_URL", "https://api-router.evad.mioffice.cn/v1")
    openai_timeout: float = float(os.getenv("OPENAI_TIMEOUT", "20"))
    openai_retries: int = int(os.getenv("OPENAI_RETRIES", "2"))
    openai_reasoning_effort: str = os.getenv("OPENAI_REASONING_EFFORT", "xhigh")
    openai_extra_headers_json: str = os.getenv("OPENAI_EXTRA_HEADERS_JSON", "{}")
    decision_model_weight: float = float(os.getenv("DECISION_MODEL_WEIGHT", os.getenv("SEMIF_MODEL_WEIGHT", "0.70")))
    decision_baseline_weight: float = float(os.getenv("DECISION_BASELINE_WEIGHT", os.getenv("SEMIF_BASELINE_WEIGHT", "0.30")))
    decision_min_confidence: float = float(os.getenv("DECISION_MIN_CONFIDENCE", os.getenv("SEMIF_MIN_PASS_PROBABILITY", "0.70")))
    decision_min_combined_score: float = float(os.getenv("DECISION_MIN_COMBINED_SCORE", os.getenv("SEMIF_MIN_COMBINED_SCORE", "0.68")))
    decision_max_risk_score: float = float(os.getenv("DECISION_MAX_RISK_SCORE", os.getenv("SEMIF_MAX_RISK_SCORE", "45")))
    decision_require_technical_sentiment: bool = os.getenv(
        "DECISION_REQUIRE_TECHNICAL_SENTIMENT", os.getenv("SEMIF_REQUIRE_TECHNICAL_SENTIMENT", "false")
    ).lower() in {"1", "true", "yes", "on"}
    decision_min_quality_tier: str = os.getenv("DECISION_MIN_QUALITY_TIER", "technical_core")
    decision_min_quality_score: float = float(os.getenv("DECISION_MIN_QUALITY_SCORE", "60"))
    decision_reject_limit_move: bool = os.getenv("DECISION_REJECT_LIMIT_MOVE", "true").lower() in {"1", "true", "yes", "on"}
    decision_model_cooldown_seconds: int = int(os.getenv("DECISION_MODEL_COOLDOWN_SECONDS", "1800"))
    decision_model_max_calls_per_cycle: int = int(os.getenv("DECISION_MODEL_MAX_CALLS_PER_CYCLE", "3"))
    decision_model_stability_window: int = int(os.getenv("DECISION_MODEL_STABILITY_WINDOW", "5"))
    decision_model_stability_minimum: int = int(os.getenv("DECISION_MODEL_STABILITY_MINIMUM", "3"))
    decision_core_min_confidence: float = float(os.getenv("DECISION_CORE_MIN_CONFIDENCE", "0.85"))
    decision_core_min_combined_score: float = float(os.getenv("DECISION_CORE_MIN_COMBINED_SCORE", "0.80"))
