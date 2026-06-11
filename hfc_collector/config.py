from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HFC_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./data/hfcollector.db"
    api_url: str = "http://127.0.0.1:8000"
    enable_scheduler: bool = True
    weekly_cron: str = "0 9 * * 1"

    llm_api_key: str | None = None
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4.1-mini"

    opencli_command: str = "opencli"
    opencli_profile: str | None = None
    opencli_ai_providers: str = "deepseek,doubao,qwen,yuanbao,gemini"
    opencli_window: str = "background"
    opencli_timeout_seconds: int = 120
    enable_sample_fallback: bool = True
    max_sources_per_run: int = 10
    wechat_accounts_per_keyword: int = 3
    daily_brief_max_items: int = 10
    daily_brief_candidate_limit: int = 60
    daily_brief_min_score: float = 7.0
    daily_brief_min_relevance: float = 6.0
    playwright_cli_command: str = "playwright"
    deepseek_url: str = "https://chat.deepseek.com"
    doubao_url: str = "https://www.doubao.com/chat"
    qwen_url: str = "https://chat.qwen.ai"
    yuanbao_url: str = "https://yuanbao.tencent.com/chat"
    gemini_url: str = "https://gemini.google.com/app"

    wechat_exporter_url: str | None = "http://127.0.0.1:3000"
    wechat_exporter_auth_key: str | None = None
    request_timeout_seconds: float = 45.0
    data_dir: Path = Field(default_factory=lambda: Path("data"))


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return settings
