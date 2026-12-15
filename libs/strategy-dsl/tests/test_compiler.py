"""RuleStrategy driven through the real engine, asserting exact fills."""

import pytest

from engine import EventDrivenEngine, ExecutionSimulator, MemoryDataFeed, ZeroFeeModel, ZeroSlippage
from engine.models.account import Account
from engine.models.candle import Bar
from engine.models.order import OrderSide
from strategy_dsl import RuleStrategy, parse_definition

HOUR = 3_600_000


def make_bars(rows):
    """rows are (open, high, low, close)."""
    return [Bar(i * HOUR, *row, 10.0, "BTC/USDT") for i, row in enumerate(rows)]


def flat(price):
    return (price, price, price, price)


def run(definition, rows, futures=False):
    feed = MemoryDataFeed(make_bars(rows), symbol="BTC/USDT", timeframe="1h")
    strategy = RuleStrategy(parse_definition(definition))
    engine = EventDrivenEngine(
        data_feed=feed,
        strategy=strategy,
        account=Account(initial_cash=1000.0, is_futures_mode=futures),
        simulator=ExecutionSimulator(fee_model=ZeroFeeModel(), slippage_model=ZeroSlippage()),
    )
    return engine.run(), engine.account


def close_gt(value):
    return {"left": {"price": "close"}, "op": "gt", "right": {"value": value}}


def close_lt(value):
    return {"left": {"price": "close"}, "op": "lt", "right": {"value": value}}


def test_entry_signal_fills_at_next_open_and_exit_rule_closes():
    rows = [flat(100), (100, 111, 100, 110), (112, 112, 112, 112), (112, 112, 90, 90), (95, 95, 95, 95)]
    report, account = run({"entry": close_gt(105), "exit": close_lt(100), "sizing": {"percent_equity": 100}}, rows)

    assert [(t.side, t.price, t.timestamp) for t in account.trades] == [
        (OrderSide.BUY, 112, 2 * HOUR),   # signal on bar 1, filled at bar 2 open
        (OrderSide.SELL, 95, 4 * HOUR),   # signal on bar 3, filled at bar 4 open
    ]
    # Sized from the signal bar's close: 1000 / 110
    assert account.trades[0].quantity == pytest.approx(1000 / 110)
    assert report.trade_statistics["closed_trades"] == 1


def test_crossover_requires_a_real_cross():
    definition = {
        "indicators": [{"id": "s", "type": "SMA", "params": {"period": 2}}],
        "entry": {"left": {"price": "close"}, "op": "crosses_above", "right": {"indicator": "s"}},
        "stop_loss_pct": 50,
    }
    # Warm-up ends at bar 1. Close stays above the SMA from bar 1, so nothing ever crosses.
    _, account = run(definition, [flat(10), flat(20), flat(30), flat(40)])
    assert account.trades == []

    # close <= SMA on bar 2, then above on bar 3: one cross, filled at bar 4.
    _, account = run(definition, [flat(10), flat(20), flat(15), flat(30), flat(31)])
    assert [t.price for t in account.trades] == [31]


def test_stop_loss_exits_and_cancels_take_profit():
    rows = [flat(100), flat(100), flat(100), (100, 101, 90, 95), (100, 200, 100, 150), flat(150)]
    definition = {"entry": close_gt(99), "stop_loss_pct": 5, "take_profit_pct": 20, "sizing": {"percent_equity": 50}}
    _, account = run(definition, rows)
    # Enter at bar 1 open, stopped at 95 on bar 3. The rally through 120 on bar 4 must not
    # fill the cancelled take-profit. Bar 4's close signals a fresh entry, filled at bar 5.
    assert [(t.side, t.price) for t in account.trades] == [
        (OrderSide.BUY, 100),
        (OrderSide.SELL, 95),
        (OrderSide.BUY, 150),
    ]


def test_take_profit_fills_at_target():
    rows = [flat(100), flat(100), flat(100), (100, 125, 100, 120)]
    definition = {"entry": close_gt(99), "stop_loss_pct": 5, "take_profit_pct": 20, "sizing": {"percent_equity": 50}}
    _, account = run(definition, rows)
    assert [t.price for t in account.trades] == [100, 120]


def test_stop_wins_when_both_brackets_trigger_in_one_bar():
    rows = [flat(100), flat(100), flat(100), (100, 130, 90, 100)]
    definition = {"entry": close_gt(99), "stop_loss_pct": 5, "take_profit_pct": 20, "sizing": {"percent_equity": 50}}
    _, account = run(definition, rows)
    assert [t.price for t in account.trades] == [100, 95]


def test_exit_rule_cancels_resting_brackets():
    rows = [flat(100), flat(100), flat(90), (90, 200, 90, 200), flat(200)]
    definition = {"entry": {"all": [close_gt(99), close_lt(101)]}, "exit": close_lt(95), "take_profit_pct": 10,
                  "sizing": {"percent_equity": 50}}
    _, account = run(definition, rows)
    # Exit signal on bar 2 fills at bar 3 open (90); the 110 take-profit must not also fill on bar 3.
    assert [t.price for t in account.trades] == [100, 90]


def test_short_profits_when_price_falls():
    rows = [flat(100), flat(100), flat(80), flat(70), flat(70)]
    definition = {"side": "short", "entry": close_gt(99), "exit": close_lt(75), "sizing": {"percent_equity": 100}}
    report, account = run(definition, rows, futures=True)
    assert [t.side for t in account.trades][:2] == [OrderSide.SELL, OrderSide.BUY]
    # Short 10 units at 100, covered at 70
    assert account.trades[1].realized_pnl == pytest.approx(300)
    assert report.final_equity == pytest.approx(1300)


def test_no_look_ahead_future_bars_do_not_change_earlier_trades():
    rows = [flat(100 + (i % 5) * 3) for i in range(40)]
    definition = {
        "indicators": [{"id": "r", "type": "RSI", "params": {"period": 3}}],
        "entry": {"left": {"indicator": "r"}, "op": "lt", "right": {"value": 50}},
        "exit": {"left": {"indicator": "r"}, "op": "gt", "right": {"value": 60}},
    }
    _, baseline = run(definition, rows)
    changed = rows[:30] + [flat(1000) for _ in range(10)]
    _, altered = run(definition, changed)

    def before_cut(account):
        return [(t.side, t.price, t.timestamp) for t in account.trades if t.timestamp < 30 * HOUR]

    assert baseline.trades and before_cut(baseline) == before_cut(altered)
