"""Settings must parse the way docker-compose and .env.example provide them."""

from app.config import Settings


def test_comma_separated_lists_from_the_environment(monkeypatch):
    monkeypatch.setenv("DEFAULT_SYMBOLS", "BTC/USDT, ETH/USDT")
    monkeypatch.setenv("DEFAULT_TIMEFRAMES", "1h,1d")
    settings = Settings()
    assert settings.DEFAULT_SYMBOLS == ["BTC/USDT", "ETH/USDT"]
    assert settings.DEFAULT_TIMEFRAMES == ["1h", "1d"]
