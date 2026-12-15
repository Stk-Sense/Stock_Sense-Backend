from typing import Any, Literal

from pydantic import BaseModel, Field


class Candle(BaseModel):
    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume: float


class BacktestRequest(BaseModel):
    symbol: str = "BTCUSDT"
    interval: str = "1h"
    strategy: Literal["sma_crossover", "rsi_reversion", "bollinger_reversion", "buy_and_hold"] = "sma_crossover"
    initial_capital: float = Field(default=10000.0, gt=0)
    fee_bps: float = Field(default=10.0, ge=0)
    slippage_bps: float = Field(default=0.0, ge=0)
    use_order_book_impact: bool = False
    order_book_depth: dict[str, list[list[float]]] | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    candles: list[Candle]


class OrderBookLevel(BaseModel):
    price: float
    qty: float


class OrderBookSimulateRequest(BaseModel):
    bids: list[list[float]] = Field(default_factory=list)
    asks: list[list[float]] = Field(default_factory=list)
    mid_price: float = 50000.0
    steps: int = Field(default=40, ge=1, le=500)
    market_order_prob: float = Field(default=0.35, ge=0.0, le=1.0)
    cancel_prob: float = Field(default=0.20, ge=0.0, le=1.0)
    test_order_side: Literal["buy", "sell"] = "buy"
    test_order_qty: float = Field(default=1.0, gt=0)
    seed: int = 42


class OrderBookImpactRequest(BaseModel):
    bids: list[list[float]]
    asks: list[list[float]]
    side: Literal["buy", "sell"] = "buy"
    sizes: list[float] = Field(default_factory=lambda: [0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 25.0])


class RegressionRequest(BaseModel):
    symbol: str = "BTCUSDT"
    interval: str = "1h"
    test_ratio: float = Field(default=0.2, ge=0.1, le=0.5)
    candles: list[Candle]

