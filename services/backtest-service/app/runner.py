"""Run one backtest: the pure computation between a stored request and its stored result."""

from dataclasses import dataclass
from typing import Any

from app.config import settings
from engine import (
    Account,
    EventDrivenEngine,
    ExecutionSimulator,
    FixedBpsSlippage,
    MakerTakerFeeModel,
    ParquetDataFeed,
)
from strategy_dsl import RuleStrategy, parse_definition


class BacktestInputError(Exception):
    """The request cannot run as specified. The message is shown to the user."""


@dataclass(frozen=True)
class BacktestParams:
    definition: dict[str, Any]
    strategy_name: str
    exchange: str
    symbol: str
    timeframe: str
    start_ts: int | None
    end_ts: int | None
    initial_cash: float
    maker_fee_bps: float
    taker_fee_bps: float
    slippage_bps: float


def downsample_equity(points: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Thin an equity curve for storage, always keeping the ends and the deepest drawdown."""
    if len(points) <= limit:
        return points
    step = (len(points) - 1) / (limit - 2)
    indexes = {round(i * step) for i in range(limit - 1)}
    indexes.add(len(points) - 1)
    indexes.add(max(range(len(points)), key=lambda i: points[i].get("drawdown_pct", 0.0)))
    return [points[i] for i in sorted(indexes)]


def run_backtest(params: BacktestParams) -> dict[str, Any]:
    """Execute the backtest and return ``summary``, ``trade_statistics``, ``equity_curve`` and ``trades``."""
    definition = parse_definition(params.definition)

    feed = ParquetDataFeed(
        settings.DATA_STORE_DIR,
        params.symbol,
        params.timeframe,
        exchange=params.exchange,
        start_ts=params.start_ts,
        end_ts=params.end_ts,
    )
    bars = len(feed)
    if bars == 0:
        raise BacktestInputError(
            f"No {params.timeframe} candles for {params.symbol} on {params.exchange} in the requested "
            "range. Sync this market in the Data console first."
        )
    if bars > settings.BACKTEST_MAX_BARS:
        raise BacktestInputError(
            f"The range holds {bars:,} bars; the limit is {settings.BACKTEST_MAX_BARS:,}. Narrow the range."
        )

    engine = EventDrivenEngine(
        data_feed=feed,
        strategy=RuleStrategy(definition),
        # Only futures accounting values a short position's liability; spot would overstate its equity.
        account=Account(initial_cash=params.initial_cash, is_futures_mode=definition.side == "short"),
        simulator=ExecutionSimulator(
            fee_model=MakerTakerFeeModel(
                maker_fee_rate=params.maker_fee_bps / 10_000.0,
                taker_fee_rate=params.taker_fee_bps / 10_000.0,
            ),
            slippage_model=FixedBpsSlippage(bps=params.slippage_bps),
        ),
        name=params.strategy_name,
    )
    report = engine.run().to_dict()

    all_trades = report["trades"]
    report["trades"] = all_trades[: settings.MAX_STORED_TRADES]
    report["summary"]["total_trades_stored"] = len(report["trades"])
    report["summary"]["total_trades_executed"] = len(all_trades)
    report["equity_curve"] = downsample_equity(report["equity_curve"], settings.MAX_EQUITY_POINTS)
    return report
