from __future__ import annotations

import json
from pathlib import Path

from app.config import Settings


def main() -> None:
    settings = Settings()
    print(json.dumps({
        "decision_provider": settings.decision_provider,
        "mimo_model": settings.mimo_model,
        "mimo_expected_model": settings.mimo_expected_model,
        "mimo_opencode_provider": settings.mimo_opencode_provider,
        "mimo_opencode_config_exists": Path(settings.mimo_opencode_config).expanduser().is_file(),
        "mimo_api_key_override_configured": bool(settings.mimo_api_key),
        "model": settings.openai_model,
        "expected_model": settings.openai_expected_model,
        "base_url": settings.openai_base_url,
        "reasoning_effort": settings.openai_reasoning_effort,
        "api_key_configured": bool(settings.openai_api_key),
        "feishu_webhook_configured": bool(settings.feishu_webhook),
        "feishu_cli_profile_configured": bool(settings.feishu_cli_profile),
        "feishu_chat_id_configured": bool(settings.feishu_chat_id),
        "ifind_enabled": settings.ifind_enabled,
        "ifind_auth_token_configured": bool(settings.ifind_auth_token),
        "ifind_base_url": settings.ifind_base_url,
        "news_research_enabled": settings.news_research_enabled,
        "news_research_path": settings.news_research_path,
        "news_research_file_exists": Path(settings.news_research_path).expanduser().is_file(),
        "news_research_limit": settings.news_research_limit,
        "news_research_command_configured": bool(settings.news_research_command),
        "news_research_timeout": settings.news_research_timeout,
        "news_research_max_symbols": settings.news_research_max_symbols,
        "news_research_refresh_seconds": settings.news_research_refresh_seconds,
        "theme_detection_enabled": settings.theme_detection_enabled,
        "theme_groups_path": settings.theme_groups_path,
        "theme_groups_file_exists": Path(settings.theme_groups_path).expanduser().is_file(),
        "short_sentiment_enabled": settings.short_sentiment_enabled,
        "short_sentiment_history_minutes": settings.short_sentiment_history_minutes,
        "short_sentiment_min_confidence": settings.short_sentiment_min_confidence,
        "short_sentiment_state_path": settings.short_sentiment_state_path,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
