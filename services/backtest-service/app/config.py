"""Configuration for the Backtest Service API and worker, loaded from the environment."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/stocksense"
    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    STRATEGY_SERVICE_URL: str = "http://localhost:8002"
    EXCHANGE_ID: str = "binance"
    DATA_STORE_DIR: str = "./data_store"

    BACKTEST_TIMEOUT_SECONDS: int = 1800
    BACKTEST_MAX_BARS: int = 2_000_000
    MAX_EQUITY_POINTS: int = 2000
    MAX_STORED_TRADES: int = 5000
    LOG_LEVEL: str = "INFO"


settings = Settings()
