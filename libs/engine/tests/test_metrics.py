"""Unit tests for quantitative risk and performance metric formulas."""

import numpy as np
import pandas as pd
import pytest
from engine.metrics.drawdown import calculate_drawdown_metrics
from engine.metrics.returns import cagr_pct, total_return_pct
from engine.metrics.risk import (
    annualized_volatility_pct,
    calmar_ratio,
    sharpe_ratio,
    sortino_ratio,
)
from engine.metrics.trade_stats import calculate_trade_statistics
from engine.models.order import OrderSide
from engine.models.trade import Trade


def test_total_return_and_cagr():
    assert total_return_pct(100.0, 150.0) == 50.0
    assert total_return_pct(100.0, 80.0) == -20.0

    # Doubled in exactly 1 year (365.25 days) -> 100% CAGR
    assert round(cagr_pct(100.0, 200.0, 365.25), 1) == 100.0


def test_drawdown_calculation():
    # Peak at 100, drops to 80 (20% drawdown), recovers to 110
    equity = pd.Series([100.0, 100.0, 90.0, 80.0, 85.0, 110.0])
    max_dd, max_dd_dollar, max_dur, underwater = calculate_drawdown_metrics(equity)

    assert max_dd == 20.0
    assert max_dd_dollar == 20.0
    assert max_dur == 3  # bars at index 2, 3, 4 were below 100


def test_sharpe_and_sortino_ratios():
    # Constant 1% positive return series with low noise
    returns = pd.Series([0.01, 0.012, 0.009, 0.011, 0.010, 0.013])
    sharpe = sharpe_ratio(returns, risk_free_rate=0.0)
    assert sharpe > 0.0

    # Sortino ratio: with zero negative returns, Sortino is positive infinity
    sortino = sortino_ratio(returns, risk_free_rate=0.0)
    assert sortino == float("inf")

    # Introducing negative returns
    returns_with_loss = pd.Series([0.01, -0.02, 0.015, -0.01, 0.02])
    sortino_loss = sortino_ratio(returns_with_loss, risk_free_rate=0.0)
    assert sortino_loss > 0.0


def test_calmar_ratio():
    assert calmar_ratio(annualized_return_pct=30.0, max_drawdown_pct=15.0) == 2.0
    assert calmar_ratio(annualized_return_pct=20.0, max_drawdown_pct=0.0) == float("inf")


def test_trade_statistics():
    trades = [
        Trade(order_id="1", symbol="BTC/USDT", side=OrderSide.BUY, quantity=1.0, price=100.0, fee=1.0, timestamp=1000, realized_pnl=0.0),
        Trade(order_id="2", symbol="BTC/USDT", side=OrderSide.SELL, quantity=1.0, price=150.0, fee=1.0, timestamp=2000, realized_pnl=50.0),   # Win +50
        Trade(order_id="3", symbol="BTC/USDT", side=OrderSide.BUY, quantity=1.0, price=150.0, fee=1.0, timestamp=3000, realized_pnl=0.0),
        Trade(order_id="4", symbol="BTC/USDT", side=OrderSide.SELL, quantity=1.0, price=130.0, fee=1.0, timestamp=4000, realized_pnl=-20.0), # Loss -20
    ]

    stats = calculate_trade_statistics(trades)
    assert stats["total_trades"] == 4
    assert stats["closed_trades"] == 2
    assert stats["winning_trades"] == 1
    assert stats["losing_trades"] == 1
    assert stats["win_rate_pct"] == 50.0
    assert stats["gross_profit"] == 50.0
    assert stats["gross_loss"] == 20.0
    assert stats["profit_factor"] == 2.5
    assert stats["average_win"] == 50.0
    assert stats["average_loss"] == 20.0
    assert stats["payoff_ratio"] == 2.5
    # Expectancy = (0.5 * 50) - (0.5 * 20) = 25 - 10 = 15.0
    assert stats["expectancy"] == 15.0


def test_periods_per_year_follows_timeframe():
    from engine.metrics.risk import periods_per_year

    assert periods_per_year("1h") == pytest.approx(8766.0)
    assert periods_per_year("1d") == pytest.approx(365.25)
    assert periods_per_year("15m") == pytest.approx(35064.0)
    with pytest.raises(ValueError):
        periods_per_year("hourly")


def test_event_driven_ratios_are_annualized_for_the_feed_timeframe(synthetic_bars):
    """The same bars labelled 1d instead of 1h must annualize by sqrt(24) less."""
    from engine.backtest.event_driven import EventDrivenEngine
    from engine.data.memory_feed import MemoryDataFeed
    from engine.strategy.base import Strategy

    class BuyOnce(Strategy):
        def on_bar(self, bar):
            if not self.get_position(bar.symbol).is_open:
                self.buy(symbol=bar.symbol, quantity=1.0)

    def run(timeframe):
        feed = MemoryDataFeed(synthetic_bars, symbol="BTC/USDT", timeframe=timeframe)
        return EventDrivenEngine(data_feed=feed, strategy=BuyOnce()).run()

    hourly, daily = run("1h"), run("1d")
    assert hourly.sharpe_ratio != 0
    assert hourly.sharpe_ratio / daily.sharpe_ratio == pytest.approx(24**0.5)


def test_report_serializes_undefined_ratios_as_null():
    import json

    from engine.metrics.report import BacktestReport

    report = BacktestReport(
        strategy_name="s", symbol="BTC/USDT", timeframe="1h", initial_cash=100.0, final_equity=110.0,
        total_return_pct=10.0, cagr_pct=10.0, annualized_volatility_pct=1.0, sharpe_ratio=1.0,
        sortino_ratio=float("inf"), calmar_ratio=float("inf"), max_drawdown_pct=0.0,
        max_drawdown_duration_bars=0, trade_statistics={}, total_bars=1, start_timestamp=0,
        end_timestamp=0, equity_curve=[], trades=[],
    )
    parsed = json.loads(report.to_json(), parse_constant=lambda c: pytest.fail(f"non-JSON constant {c}"))
    assert parsed["summary"]["sortino_ratio"] is None
