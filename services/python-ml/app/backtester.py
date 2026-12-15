import math
from typing import Any
import numpy as np
import pandas as pd

from .schemas import BacktestRequest


INTERVAL_BARS_PER_YEAR = {
    "1m": 525600,
    "5m": 105120,
    "15m": 35040,
    "30m": 17520,
    "1h": 8760,
    "4h": 2190,
    "1d": 365,
}


def _compute_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi.fillna(50.0)


def _estimate_ob_slippage_bps(
    order_book_depth: dict[str, list[list[float]]] | None,
    notional_usd: float,
    mid_price: float,
) -> float:
    """Estimate execution slippage in bps from L2 order book depth."""
    if not order_book_depth or mid_price <= 0:
        return 0.0
    asks = order_book_depth.get("asks", [])
    if not asks:
        return 0.0
    target_qty = notional_usd / mid_price
    remaining = target_qty
    cost = 0.0
    for level in asks:
        price, qty = float(level[0]), float(level[1])
        take = min(remaining, qty)
        cost += take * price
        remaining -= take
        if remaining <= 1e-12:
            break
    if remaining > 1e-12:
        # Exhausted visible depth: penalize extra 25 bps
        last_price = float(asks[-1][0]) * 1.0025
        cost += remaining * last_price
    avg_price = cost / max(target_qty, 1e-12)
    return max(0.0, ((avg_price - mid_price) / mid_price) * 10000.0)


def _safe_float(val: float, default: float = 0.0) -> float:
    if val is None or math.isnan(val) or math.isinf(val):
        return default
    return round(float(val), 4)


def run_backtest(req: BacktestRequest) -> dict[str, Any]:
    if len(req.candles) < 30:
        raise ValueError("At least 30 candles are required for backtesting.")

    df = pd.DataFrame([c.model_dump() for c in req.candles]).sort_values("timestamp").reset_index(drop=True)
    close = df["close"].astype(float)

    # Generate target position signal: 1 = long, 0 = flat
    signal = pd.Series(0, index=df.index, dtype=int)
    params = req.params

    if req.strategy == "buy_and_hold":
        signal[:] = 1
    elif req.strategy == "sma_crossover":
        fast = int(params.get("fast_window", 10))
        slow = int(params.get("slow_window", 30))
        if fast >= slow:
            raise ValueError("fast_window must be strictly less than slow_window.")
        sma_fast = close.rolling(fast).mean()
        sma_slow = close.rolling(slow).mean()
        signal = (sma_fast > sma_slow).astype(int)
        signal.iloc[:slow] = 0
    elif req.strategy == "rsi_reversion":
        period = int(params.get("rsi_period", 14))
        oversold = float(params.get("oversold", 30))
        overbought = float(params.get("overbought", 70))
        rsi = _compute_rsi(close, period)
        pos = 0
        sigs = []
        for i, val in enumerate(rsi):
            if i < period:
                sigs.append(0)
                continue
            if pos == 0 and val < oversold:
                pos = 1
            elif pos == 1 and val > overbought:
                pos = 0
            sigs.append(pos)
        signal = pd.Series(sigs, index=df.index, dtype=int)
    elif req.strategy == "bollinger_reversion":
        period = int(params.get("bb_period", 20))
        num_std = float(params.get("bb_std", 2.0))
        mid = close.rolling(period).mean()
        std = close.rolling(period).std()
        lower = mid - num_std * std
        upper = mid + num_std * std
        pos = 0
        sigs = []
        for i in range(len(df)):
            if i < period or pd.isna(lower.iloc[i]):
                sigs.append(0)
                continue
            c_val = close.iloc[i]
            if pos == 0 and c_val < lower.iloc[i]:
                pos = 1
            elif pos == 1 and c_val >= mid.iloc[i]:
                pos = 0
            elif pos == 1 and c_val > upper.iloc[i]:
                pos = 0
            sigs.append(pos)
        signal = pd.Series(sigs, index=df.index, dtype=int)

    # Execution simulation (signal at bar t executes on bar t close / t+1 open equivalent)
    # Shift signal by 1 bar to strictly avoid look-ahead bias
    exec_signal = signal.shift(1).fillna(0).astype(int)

    effective_slippage_bps = req.slippage_bps
    if req.use_order_book_impact and req.order_book_depth:
        ob_slip = _estimate_ob_slippage_bps(
            req.order_book_depth,
            req.initial_capital,
            float(close.iloc[-1]),
        )
        effective_slippage_bps = max(effective_slippage_bps, ob_slip)

    cost_rate = (req.fee_bps + effective_slippage_bps) / 10000.0

    cash = float(req.initial_capital)
    units = 0.0
    equity_curve = []
    trades = []
    open_trade: dict[str, Any] | None = None

    for i in range(len(df)):
        price = float(close.iloc[i])
        ts = int(df["timestamp"].iloc[i])
        desired = int(exec_signal.iloc[i])

        if desired == 1 and units == 0.0:
            exec_price = price * (1.0 + cost_rate)
            units = cash / exec_price
            cash = 0.0
            open_trade = {
                "entry_timestamp": ts,
                "entry_price": round(exec_price, 6),
                "qty": round(units, 6),
                "side": "LONG",
            }
        elif desired == 0 and units > 0.0:
            exec_price = price * (1.0 - cost_rate)
            proceeds = units * exec_price
            pnl = proceeds - (open_trade["qty"] * open_trade["entry_price"]) if open_trade else 0.0
            ret_pct = ((exec_price / open_trade["entry_price"]) - 1.0) * 100.0 if open_trade else 0.0
            cash = proceeds
            units = 0.0
            if open_trade:
                open_trade["exit_timestamp"] = ts
                open_trade["exit_price"] = round(exec_price, 6)
                open_trade["pnl"] = round(pnl, 2)
                open_trade["return_pct"] = round(ret_pct, 2)
                trades.append(open_trade)
                open_trade = None

        equity = cash + units * price
        equity_curve.append({
            "timestamp": ts,
            "equity": round(equity, 2),
            "close": round(price, 4),
            "position": 1 if units > 0 else 0,
        })

    # Close any open trade at the end for reporting
    final_equity = equity_curve[-1]["equity"]
    eq_series = pd.Series([p["equity"] for p in equity_curve], dtype=float)
    running_max = eq_series.cummax()
    dd_series = ((eq_series - running_max) / running_max) * 100.0
    for i, point in enumerate(equity_curve):
        point["drawdown_pct"] = round(float(dd_series.iloc[i]), 3)

    returns = eq_series.pct_change().dropna()
    bars_per_year = INTERVAL_BARS_PER_YEAR.get(req.interval, 8760)
    total_return_pct = ((final_equity / req.initial_capital) - 1.0) * 100.0
    n_bars = max(len(df), 1)
    years = n_bars / bars_per_year
    annualized_return_pct = (((final_equity / req.initial_capital) ** (1.0 / max(years, 1e-4))) - 1.0) * 100.0

    std_ret = returns.std()
    sharpe = (returns.mean() / std_ret) * math.sqrt(bars_per_year) if std_ret and std_ret > 0 else 0.0

    downside = returns[returns < 0]
    down_std = downside.std()
    sortino = (returns.mean() / down_std) * math.sqrt(bars_per_year) if down_std and down_std > 0 else 0.0

    max_drawdown_pct = float(dd_series.min()) if len(dd_series) else 0.0

    winning_trades = [t for t in trades if t["pnl"] > 0]
    losing_trades = [t for t in trades if t["pnl"] <= 0]
    win_rate_pct = (len(winning_trades) / len(trades) * 100.0) if trades else 0.0
    gross_profit = sum(t["pnl"] for t in winning_trades)
    gross_loss = abs(sum(t["pnl"] for t in losing_trades))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (gross_profit if gross_profit > 0 else 0.0)

    benchmark_return_pct = ((float(close.iloc[-1]) / float(close.iloc[0])) - 1.0) * 100.0

    return {
        "symbol": req.symbol,
        "interval": req.interval,
        "strategy": req.strategy,
        "initial_capital": req.initial_capital,
        "final_equity": round(final_equity, 2),
        "effective_slippage_bps": round(effective_slippage_bps, 2),
        "metrics": {
            "total_return_pct": _safe_float(total_return_pct),
            "annualized_return_pct": _safe_float(annualized_return_pct),
            "benchmark_return_pct": _safe_float(benchmark_return_pct),
            "sharpe_ratio": _safe_float(sharpe),
            "sortino_ratio": _safe_float(sortino),
            "max_drawdown_pct": _safe_float(max_drawdown_pct),
            "win_rate_pct": _safe_float(win_rate_pct),
            "profit_factor": _safe_float(profit_factor),
            "total_trades": len(trades),
        },
        "equity_curve": equity_curve,
        "trades": trades[-100:],
    }

