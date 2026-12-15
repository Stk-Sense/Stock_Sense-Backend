"""Streaming technical indicators.

Each indicator consumes one completed bar at a time and only ever sees the past,
so a strategy built on them cannot look ahead. An output is ``None`` until the
indicator has enough history (its warm-up period).
"""

import math
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Optional

from engine.models.candle import Bar

Outputs = dict[str, Optional[float]]


class Indicator(ABC):
    outputs: tuple[str, ...] = ("value",)

    @abstractmethod
    def update(self, bar: Bar) -> Outputs:
        """Advance by one completed bar and return the current output values."""


class _Sma:
    def __init__(self, period: int) -> None:
        self.period = period
        self.window: deque[float] = deque(maxlen=period)
        self.total = 0.0

    def update(self, value: float) -> Optional[float]:
        if len(self.window) == self.period:
            self.total -= self.window[0]
        self.window.append(value)
        self.total += value
        return self.total / self.period if len(self.window) == self.period else None


class _Ema:
    """Exponential average seeded with the SMA of its first ``period`` values."""

    def __init__(self, period: int) -> None:
        self.alpha = 2.0 / (period + 1)
        self.seed = _Sma(period)
        self.value: Optional[float] = None

    def update(self, value: float) -> Optional[float]:
        if self.value is None:
            self.value = self.seed.update(value)
        else:
            self.value += self.alpha * (value - self.value)
        return self.value


class _Wilder:
    """Wilder's smoothing, seeded with the SMA of its first ``period`` values."""

    def __init__(self, period: int) -> None:
        self.period = period
        self.seed = _Sma(period)
        self.value: Optional[float] = None

    def update(self, value: float) -> Optional[float]:
        if self.value is None:
            self.value = self.seed.update(value)
        else:
            self.value = (self.value * (self.period - 1) + value) / self.period
        return self.value


class Sma(Indicator):
    def __init__(self, period: int) -> None:
        self._sma = _Sma(period)

    def update(self, bar: Bar) -> Outputs:
        return {"value": self._sma.update(bar.close)}


class Ema(Indicator):
    def __init__(self, period: int) -> None:
        self._ema = _Ema(period)

    def update(self, bar: Bar) -> Outputs:
        return {"value": self._ema.update(bar.close)}


class Rsi(Indicator):
    """Wilder's Relative Strength Index, in the range 0-100."""

    def __init__(self, period: int) -> None:
        self._gain = _Wilder(period)
        self._loss = _Wilder(period)
        self._prev_close: Optional[float] = None

    def update(self, bar: Bar) -> Outputs:
        prev, self._prev_close = self._prev_close, bar.close
        if prev is None:
            return {"value": None}
        change = bar.close - prev
        gain = self._gain.update(max(change, 0.0))
        loss = self._loss.update(max(-change, 0.0))
        if gain is None or loss is None:
            return {"value": None}
        if loss == 0.0:
            # No losses in the window: a flat market is neutral, otherwise fully overbought.
            return {"value": 50.0 if gain == 0.0 else 100.0}
        return {"value": 100.0 - 100.0 / (1.0 + gain / loss)}


class Macd(Indicator):
    outputs = ("macd", "signal", "histogram")

    def __init__(self, fast: int, slow: int, signal: int) -> None:
        self._fast = _Ema(fast)
        self._slow = _Ema(slow)
        self._signal = _Ema(signal)

    def update(self, bar: Bar) -> Outputs:
        fast = self._fast.update(bar.close)
        slow = self._slow.update(bar.close)
        if fast is None or slow is None:
            return {"macd": None, "signal": None, "histogram": None}
        macd = fast - slow
        signal = self._signal.update(macd)
        return {
            "macd": macd,
            "signal": signal,
            "histogram": None if signal is None else macd - signal,
        }


class BollingerBands(Indicator):
    outputs = ("upper", "middle", "lower")

    def __init__(self, period: int, stddev: float) -> None:
        self._sma = _Sma(period)
        self._stddev = stddev

    def update(self, bar: Bar) -> Outputs:
        middle = self._sma.update(bar.close)
        if middle is None:
            return {"upper": None, "middle": None, "lower": None}
        variance = sum((v - middle) ** 2 for v in self._sma.window) / self._sma.period
        band = self._stddev * math.sqrt(variance)
        return {"upper": middle + band, "middle": middle, "lower": middle - band}


class Atr(Indicator):
    """Wilder's Average True Range."""

    def __init__(self, period: int) -> None:
        self._avg = _Wilder(period)
        self._prev_close: Optional[float] = None

    def update(self, bar: Bar) -> Outputs:
        if self._prev_close is None:
            true_range = bar.high - bar.low
        else:
            true_range = max(
                bar.high - bar.low,
                abs(bar.high - self._prev_close),
                abs(bar.low - self._prev_close),
            )
        self._prev_close = bar.close
        return {"value": self._avg.update(true_range)}


@dataclass(frozen=True)
class ParamSpec:
    kind: type  # int or float
    default: Any
    minimum: float
    maximum: float
    description: str


@dataclass(frozen=True)
class IndicatorMeta:
    name: str
    description: str
    params: dict[str, ParamSpec]
    outputs: tuple[str, ...]
    factory: Callable[..., Indicator]


def _period(default: int) -> ParamSpec:
    return ParamSpec(int, default, 1, 1000, "Lookback window in bars")


CATALOG: dict[str, IndicatorMeta] = {
    "SMA": IndicatorMeta("Simple Moving Average", "Arithmetic mean of the last N closes.",
                         {"period": _period(20)}, Sma.outputs, Sma),
    "EMA": IndicatorMeta("Exponential Moving Average", "Moving average weighted towards recent closes.",
                         {"period": _period(20)}, Ema.outputs, Ema),
    "RSI": IndicatorMeta("Relative Strength Index", "Wilder momentum oscillator from 0 to 100.",
                         {"period": _period(14)}, Rsi.outputs, Rsi),
    "MACD": IndicatorMeta(
        "MACD", "Difference of a fast and slow EMA, with a signal line and histogram.",
        {
            "fast": ParamSpec(int, 12, 1, 1000, "Fast EMA period"),
            "slow": ParamSpec(int, 26, 1, 1000, "Slow EMA period"),
            "signal": ParamSpec(int, 9, 1, 1000, "Signal EMA period"),
        },
        Macd.outputs, Macd,
    ),
    "BBANDS": IndicatorMeta(
        "Bollinger Bands", "SMA with bands a number of standard deviations either side.",
        {"period": _period(20), "stddev": ParamSpec(float, 2.0, 0.1, 10.0, "Band width in standard deviations")},
        BollingerBands.outputs, BollingerBands,
    ),
    "ATR": IndicatorMeta("Average True Range", "Wilder average of the true range, a volatility measure.",
                         {"period": _period(14)}, Atr.outputs, Atr),
}


def create_indicator(indicator_type: str, params: dict[str, float]) -> Indicator:
    """Instantiate an indicator, applying catalog defaults for omitted parameters."""
    meta = CATALOG[indicator_type]
    resolved = {name: spec.kind(params.get(name, spec.default)) for name, spec in meta.params.items()}
    return meta.factory(**resolved)


def describe_catalog() -> list[dict[str, Any]]:
    """JSON-serializable indicator catalog for API clients."""
    return [
        {
            "type": indicator_type,
            "name": meta.name,
            "description": meta.description,
            "outputs": list(meta.outputs),
            "params": [
                {
                    "name": name,
                    "kind": spec.kind.__name__,
                    "default": spec.default,
                    "minimum": spec.minimum,
                    "maximum": spec.maximum,
                    "description": spec.description,
                }
                for name, spec in meta.params.items()
            ],
        }
        for indicator_type, meta in CATALOG.items()
    ]
