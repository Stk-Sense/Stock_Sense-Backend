import json
import os
import uuid

from conftest import DEFINITION, HOUR, START

from app.config import settings
from app.db import FAILED, RUNNING, SUCCEEDED, BacktestRun
from app.runner import downsample_equity
from app.worker import process_run


def add_run(session_factory, **overrides):
    values = dict(
        strategy_id=uuid.uuid4(), strategy_version=1, strategy_name="SMA cross", definition=DEFINITION,
        exchange="binance", symbol="BTC/USDT", timeframe="1h", start_ts=None, end_ts=None,
        initial_cash=10_000.0, maker_fee_bps=2.0, taker_fee_bps=4.0, slippage_bps=5.0,
    )
    values.update(overrides)
    with session_factory() as db:
        run = BacktestRun(**values)
        db.add(run)
        db.commit()
        return run.id


def load(session_factory, run_id):
    with session_factory(expire_on_commit=False) as db:
        run = db.get(BacktestRun, run_id)
        for column in ("trade_statistics", "equity_curve", "trades"):
            getattr(run, column)
        db.expunge(run)
        return run


def test_successful_run_stores_a_json_safe_report(session_factory, data_store):
    run_id = add_run(session_factory)
    process_run(run_id, session_factory)
    run = load(session_factory, run_id)

    assert run.status == SUCCEEDED and run.error is None
    assert run.started_at and run.finished_at
    assert run.summary["total_bars"] == 500
    assert run.summary["strategy_name"] == "SMA cross"
    assert run.trades and run.trade_statistics["closed_trades"] > 0
    assert len(run.equity_curve) == 500
    # Postgres JSONB rejects NaN and Infinity, so the report must be strictly valid JSON.
    json.dumps([run.summary, run.trade_statistics, run.equity_curve, run.trades], allow_nan=False)


def test_equity_reconciles_with_realized_pnl(session_factory, data_store):
    # With no costs and a flat book at the end, equity must equal cash plus realized PnL exactly.
    definition = {**DEFINITION, "exit": {"left": {"value": 1}, "op": "lt", "right": {"price": "close"}}}
    run_id = add_run(
        session_factory,
        definition=definition,
        maker_fee_bps=0.0,
        taker_fee_bps=0.0,
        slippage_bps=0.0,
        end_ts=START + 400 * HOUR,
    )
    process_run(run_id, session_factory)
    run = load(session_factory, run_id)

    assert run.trades[-1]["side"] == "SELL", "fixture must finish flat for this check to mean anything"
    realized = sum(t["realized_pnl"] for t in run.trades)
    assert realized != 0
    assert run.summary["final_equity"] == round(10_000.0 + realized, 2)


def test_fees_reduce_the_final_equity(session_factory, data_store):
    free = add_run(session_factory, maker_fee_bps=0.0, taker_fee_bps=0.0, slippage_bps=0.0)
    costly = add_run(session_factory, taker_fee_bps=50.0, slippage_bps=50.0)
    process_run(free, session_factory)
    process_run(costly, session_factory)
    assert load(session_factory, costly).summary["final_equity"] < load(session_factory, free).summary["final_equity"]


def test_date_range_limits_the_bars(session_factory, data_store):
    run_id = add_run(session_factory, start_ts=START + 100 * HOUR, end_ts=START + 200 * HOUR)
    process_run(run_id, session_factory)
    summary = load(session_factory, run_id).summary
    assert summary["total_bars"] == 100
    assert summary["start_timestamp"] == START + 100 * HOUR


def test_missing_market_data_fails_with_an_actionable_message(session_factory, data_store):
    run_id = add_run(session_factory, symbol="DOGE/USDT")
    process_run(run_id, session_factory)
    run = load(session_factory, run_id)
    assert run.status == FAILED
    assert "No 1h candles for DOGE/USDT" in run.error


def test_bar_limit_is_enforced(session_factory, data_store, monkeypatch):
    monkeypatch.setattr(settings, "BACKTEST_MAX_BARS", 10)
    run_id = add_run(session_factory)
    process_run(run_id, session_factory)
    assert "limit" in load(session_factory, run_id).error


def test_corrupt_partition_fails_instead_of_skipping_data(session_factory, data_store):
    path = os.path.join(data_store, "binance", "BTC-USDT", "1h", "2023.parquet")
    with open(path, "wb") as handle:
        handle.write(b"not parquet")
    run_id = add_run(session_factory)
    process_run(run_id, session_factory)
    run = load(session_factory, run_id)
    assert run.status == FAILED and run.error.startswith("Backtest failed")


def test_invalid_stored_definition_fails_cleanly(session_factory, data_store):
    run_id = add_run(session_factory, definition={"entry": {}})
    process_run(run_id, session_factory)
    assert load(session_factory, run_id).status == FAILED


def test_redelivered_message_does_not_run_twice(session_factory, data_store):
    run_id = add_run(session_factory)
    process_run(run_id, session_factory)
    first = load(session_factory, run_id).finished_at
    process_run(run_id, session_factory)
    assert load(session_factory, run_id).finished_at == first


def test_claimed_run_is_skipped(session_factory, data_store):
    run_id = add_run(session_factory, status=RUNNING)
    process_run(run_id, session_factory)
    assert load(session_factory, run_id).status == RUNNING


def test_unknown_run_is_ignored(session_factory, data_store):
    process_run(uuid.uuid4(), session_factory)


def test_downsample_keeps_ends_and_deepest_drawdown():
    points = [{"timestamp": i, "equity": 1.0, "drawdown_pct": 0.0} for i in range(10_000)]
    points[4321]["drawdown_pct"] = 50.0
    thinned = downsample_equity(points, 100)
    assert len(thinned) <= 101
    assert thinned[0]["timestamp"] == 0 and thinned[-1]["timestamp"] == 9999
    assert any(p["drawdown_pct"] == 50.0 for p in thinned)
    assert [p["timestamp"] for p in thinned] == sorted(p["timestamp"] for p in thinned)


def test_downsample_leaves_short_curves_untouched():
    points = [{"timestamp": i} for i in range(5)]
    assert downsample_equity(points, 100) == points
