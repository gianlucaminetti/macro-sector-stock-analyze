from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    app_env: str = "development"
    app_host: str = "127.0.0.1"
    app_port: int = 8765
    app_timezone: str = "Europe/Rome"
    database_url: str = f"sqlite:///{(ROOT_DIR / 'data' / 'analyzer.db').as_posix()}"
    demo_mode: bool = True
    request_timeout_seconds: float = Field(15, gt=0, le=120)
    max_retries: int = Field(3, ge=0, le=10)
    cache_ttl_seconds: int = Field(3600, ge=60)
    log_level: str = "INFO"
    public_api_user_agent: str = "MacroSectorStockAnalyzer/1.9 local-research-app"
    fred_api_key: str | None = None
    ecb_enabled: bool = True
    eurostat_enabled: bool = True
    eurostat_geographies: tuple[str, ...] = ("EA21", "EA20", "EU27_2020")
    world_bank_enabled: bool = True
    world_bank_countries: tuple[str, ...] = ("USA", "ITA", "DEU")
    commodities_enabled: bool = True
    sec_enabled: bool = True
    sec_user_agent: str | None = None
    sec_max_companies: int = Field(30, ge=1, le=50)
    official_news_enabled: bool = True
    official_news_max_items: int = Field(20, ge=1, le=100)
    geopolitical_enabled: bool = True
    geopolitical_max_items: int = Field(40, ge=5, le=100)
    geopolitical_lookback_days: int = Field(120, ge=7, le=365)
    ibkr_enabled: bool = False
    ibkr_host: str = "127.0.0.1"
    ibkr_port: int = Field(7497, ge=1, le=65535)
    ibkr_auto_detect_port: bool = True
    ibkr_client_id: int = Field(77, ge=0, le=9999)
    ibkr_market_data_type: int = Field(3, ge=1, le=4)
    ibkr_universe_enabled: bool = True
    ibkr_universe_client_id: int = Field(92, ge=0, le=9999)
    ibkr_scanner_rows: int = Field(50, ge=5, le=50)
    ibkr_universe_max_symbols: int = Field(200, ge=10, le=200)
    ibkr_ratio_batch_size: int = Field(20, ge=5, le=50)
    ibkr_universe_timeout_seconds: float = Field(60, gt=10, le=300)
    ibkr_etf_client_id: int = Field(93, ge=0, le=9999)
    ibkr_etf_timeout_seconds: float = Field(45, gt=10, le=180)
    ibkr_gold_history_client_id: int = Field(94, ge=0, le=9999)
    news_provider: str = "disabled"
    news_api_key: str | None = None
    llm_provider: str = "disabled"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5"
    ollama_timeout_seconds: float = Field(90, gt=0, le=300)
    ollama_max_documents: int = Field(8, ge=1, le=20)
    openai_api_key: str | None = None

    @field_validator("ollama_base_url")
    @classmethod
    def ollama_must_be_local(cls, value: str) -> str:
        from urllib.parse import urlparse

        parsed = urlparse(value)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Ollama deve usare un endpoint HTTP locale")
        return value.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()
