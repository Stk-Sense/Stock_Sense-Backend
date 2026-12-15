import math
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.preprocessing import StandardScaler

from .backtester import _compute_rsi
from .schemas import RegressionRequest


def run_regression(req: RegressionRequest) -> dict[str, Any]:
    if len(req.candles) < 60:
        raise ValueError("At least 60 candles are required for regression training and testing.")

    df = pd.DataFrame([c.model_dump() for c in req.candles]).sort_values("timestamp").reset_index(drop=True)
    close = df["close"].astype(float)
    volume = df["volume"].astype(float)

    # Feature engineering (strictly using past/current info at bar t)
    ret_1 = close.pct_change()
    df["lag_1"] = ret_1
    df["lag_2"] = ret_1.shift(1)
    df["lag_3"] = ret_1.shift(2)
    df["lag_5"] = close.pct_change(5)
    df["sma_ratio"] = close / close.rolling(10).mean() - 1.0
    df["ema_ratio"] = close / close.ewm(span=20, adjust=False).mean() - 1.0
    df["rsi_14"] = _compute_rsi(close, 14) / 100.0
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    df["macd_norm"] = (macd - macd.ewm(span=9, adjust=False).mean()) / close
    df["volatility_10"] = ret_1.rolling(10).std()
    df["vol_change"] = volume.pct_change().clip(-2.0, 5.0)

    # Target: next-period return (t -> t+1)
    df["target_return"] = close.shift(-1) / close - 1.0
    df["next_close"] = close.shift(-1)

    feature_cols = [
        "lag_1",
        "lag_2",
        "lag_3",
        "lag_5",
        "sma_ratio",
        "ema_ratio",
        "rsi_14",
        "macd_norm",
        "volatility_10",
        "vol_change",
    ]

    # Save last row features for live next-candle forecast before dropping NaN target
    latest_row = df.iloc[-1]
    clean = df.dropna(subset=feature_cols + ["target_return", "next_close"]).reset_index(drop=True)
    if len(clean) < 30:
        raise ValueError("Not enough valid rows after feature engineering.")

    split_idx = int(len(clean) * (1.0 - req.test_ratio))
    train_df = clean.iloc[:split_idx]
    test_df = clean.iloc[split_idx:]

    X_train = train_df[feature_cols].values
    y_train = train_df["target_return"].values
    X_test = test_df[feature_cols].values
    y_test = test_df["target_return"].values

    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)
    X_test_scaled = scaler.transform(X_test)

    models = {
        "linear": (LinearRegression(), True),
        "ridge": (Ridge(alpha=1.0), True),
        "random_forest": (RandomForestRegressor(n_estimators=120, max_depth=6, random_state=42), False),
    }

    metrics_out: dict[str, Any] = {}
    preds_by_model: dict[str, np.ndarray] = {}
    next_forecasts: dict[str, dict[str, float]] = {}
    feature_importance: list[dict[str, Any]] = []

    latest_X = latest_row[feature_cols].fillna(0.0).values.reshape(1, -1)
    latest_X_scaled = scaler.transform(latest_X)
    last_close = float(latest_row["close"])

    for name, (model, use_scaled) in models.items():
        X_tr = X_train_scaled if use_scaled else X_train
        X_te = X_test_scaled if use_scaled else X_test
        X_lat = latest_X_scaled if use_scaled else latest_X

        model.fit(X_tr, y_train)
        y_pred = model.predict(X_te)
        preds_by_model[name] = y_pred

        rmse = math.sqrt(mean_squared_error(y_test, y_pred))
        mae = mean_absolute_error(y_test, y_pred)
        r2 = r2_score(y_test, y_pred)
        dir_acc = float(np.mean(np.sign(y_pred) == np.sign(y_test)) * 100.0)

        metrics_out[name] = {
            "rmse": round(rmse, 6),
            "mae": round(mae, 6),
            "r2": round(float(r2), 4),
            "directional_accuracy_pct": round(dir_acc, 2),
        }

        next_ret = float(model.predict(X_lat)[0])
        next_forecasts[name] = {
            "predicted_return_pct": round(next_ret * 100.0, 4),
            "predicted_close": round(last_close * (1.0 + next_ret), 4),
        }

        if name == "random_forest":
            importances = model.feature_importances_
            feature_importance = sorted(
                [
                    {"feature": col, "importance": round(float(imp), 4)}
                    for col, imp in zip(feature_cols, importances, strict=True)
                ],
                key=lambda x: x["importance"],
                reverse=True,
            )

    # Build test-set comparison series
    series = []
    base_closes = test_df["close"].values
    actual_next_closes = test_df["next_close"].values
    timestamps = test_df["timestamp"].values

    for i in range(len(test_df)):
        base_c = float(base_closes[i])
        series.append({
            "timestamp": int(timestamps[i]),
            "actual_close": round(float(actual_next_closes[i]), 4),
            "actual_return_pct": round(float(y_test[i]) * 100.0, 4),
            "linear_close": round(base_c * (1.0 + float(preds_by_model["linear"][i])), 4),
            "ridge_close": round(base_c * (1.0 + float(preds_by_model["ridge"][i])), 4),
            "random_forest_close": round(base_c * (1.0 + float(preds_by_model["random_forest"][i])), 4),
        })

    return {
        "symbol": req.symbol,
        "interval": req.interval,
        "train_samples": len(train_df),
        "test_samples": len(test_df),
        "last_close": round(last_close, 4),
        "metrics": metrics_out,
        "next_forecasts": next_forecasts,
        "feature_importance": feature_importance,
        "predictions": series[-120:],
    }

