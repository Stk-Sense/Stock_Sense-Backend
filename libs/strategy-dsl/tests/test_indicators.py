"""Indicators checked against hand-computed values and independent pandas calculations."""

import numpy as np
import pandas as pd
import pytest

from engine.models.candle import Bar
from strategy_dsl.indicators import CATALOG, create_indicator, describe_catalog


def bar(close, high=None, low=None, ts=0):
    return Bar(ts, close, high if high is not None else close, low if low is not None else close, close, 1.0, "T")


def series(indicator_type, params, closes, output="value"):
    indicator = create_indicator(indicator_type, params)
    return [indicator.update(bar(c))[output] for c in closes]


@pytest.fixture
def closes():
    return list(100 + np.cumsum(np.random.default_rng(7).normal(0, 1, 300)))


def test_sma_known_values():
    assert series("SMA", {"period": 3}, [1, 2, 3, 4]) == [None, None, 2.0, 3.0]


def test_ema_is_seeded_with_sma():
    # seed = mean(1,2,3) = 2; alpha = 0.5 -> 2 + 0.5*(4-2) = 3
    assert series("EMA", {"period": 3}, [1, 2, 3, 4]) == [None, None, 2.0, 3.0]


def test_ema_matches_pandas_after_seed(closes):
    period = 10
    ours = series("EMA", {"period": period}, closes)
    seeded = pd.Series([sum(closes[:period]) / period] + closes[period:])
    expected = seeded.ewm(span=period, adjust=False).mean().tolist()
    assert ours[period - 1:] == pytest.approx(expected)


def test_rsi_matches_wilder_reference(closes):
    period = 14
    delta = np.diff(closes)
    gains, losses = np.clip(delta, 0, None), np.clip(-delta, 0, None)
    avg_gain, avg_loss = gains[:period].mean(), losses[:period].mean()
    expected = [100 - 100 / (1 + avg_gain / avg_loss)]
    for gain, loss in zip(gains[period:], losses[period:], strict=True):
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        expected.append(100 - 100 / (1 + avg_gain / avg_loss))
    ours = series("RSI", {"period": period}, closes)
    assert ours[:period] == [None] * period
    assert ours[period:] == pytest.approx(expected)


@pytest.mark.parametrize("values,expected", [([1, 2, 3, 4], 100.0), ([5, 5, 5, 5], 50.0), ([4, 3, 2, 1], 0.0)])
def test_rsi_boundaries(values, expected):
    assert series("RSI", {"period": 3}, values)[-1] == expected


def test_macd_is_fast_minus_slow(closes):
    params = {"fast": 3, "slow": 6, "signal": 3}
    macd = series("MACD", params, closes, "macd")
    fast, slow = series("EMA", {"period": 3}, closes), series("EMA", {"period": 6}, closes)
    assert macd[:5] == [None] * 5
    assert macd[5:] == pytest.approx([f - s for f, s in zip(fast[5:], slow[5:], strict=True)])

    indicator = create_indicator("MACD", params)
    last = [indicator.update(bar(c)) for c in closes][-1]
    assert last["histogram"] == pytest.approx(last["macd"] - last["signal"])


def test_bollinger_matches_pandas(closes):
    indicator = create_indicator("BBANDS", {"period": 20, "stddev": 2})
    results = [indicator.update(bar(c)) for c in closes]
    frame = pd.Series(closes).rolling(20)
    upper = (frame.mean() + 2 * frame.std(ddof=0)).tolist()
    assert results[18]["upper"] is None
    assert [r["upper"] for r in results[19:]] == pytest.approx(upper[19:])


def test_atr_uses_true_range_across_gaps():
    indicator = create_indicator("ATR", {"period": 2})
    assert indicator.update(bar(10, high=11, low=9))["value"] is None
    # Gap up: true range is high - previous close = 20 - 10 = 10, not high - low = 1
    assert indicator.update(bar(20, high=20, low=19))["value"] == pytest.approx((2 + 10) / 2)


def test_indicators_are_causal(closes):
    """Changing future prices must not change any earlier indicator value."""
    altered = closes[:150] + [c * 3 for c in closes[150:]]
    for indicator_type in CATALOG:
        original = create_indicator(indicator_type, {})
        changed = create_indicator(indicator_type, {})
        first = [original.update(bar(c)) for c in closes]
        second = [changed.update(bar(c)) for c in altered]
        assert first[:150] == second[:150], indicator_type
        assert first[-1] != second[-1], indicator_type


def test_catalog_describes_every_indicator():
    described = {item["type"]: item for item in describe_catalog()}
    assert set(described) == {"SMA", "EMA", "RSI", "MACD", "BBANDS", "ATR"}
    assert described["MACD"]["outputs"] == ["macd", "signal", "histogram"]
