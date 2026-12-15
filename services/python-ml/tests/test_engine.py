import math

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _make_candles(n: int = 120):
    candles = []
    price = 50000.0
    for i in range(n):
        price = price * (1.0 + 0.004 * math.sin(i / 5.0))
        candles.append({
            "timestamp": 1700000000000 + i * 3600000,
            "open": round(price * 0.999, 2),
            "high": round(price * 1.003, 2),
            "low": round(price * 0.997, 2),
            "close": round(price, 2),
            "volume": 100.0 + (i % 10) * 15.0,
        })
    return candles


def test_health():
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_backtest_sma():
    res = client.post("/api/backtest", json={
        "symbol": "BTCUSDT",
        "interval": "1h",
        "strategy": "sma_crossover",
        "initial_capital": 10000,
        "params": {"fast_window": 5, "slow_window": 15},
        "candles": _make_candles(100),
    })
    assert res.status_code == 200
    data = res.json()
    assert "metrics" in data
    assert len(data["equity_curve"]) == 100


def test_orderbook_simulate_and_impact():
    res = client.post("/api/orderbook/simulate", json={
        "mid_price": 50000.0,
        "steps": 20,
        "test_order_side": "buy",
        "test_order_qty": 1.5,
    })
    assert res.status_code == 200
    data = res.json()
    assert data["test_order_execution"]["filled_qty"] > 0
    assert len(data["timeline"]) == 20


def test_regression_train_predict():
    res = client.post("/api/regression/train-predict", json={
        "symbol": "BTCUSDT",
        "interval": "1h",
        "test_ratio": 0.2,
        "candles": _make_candles(120),
    })
    assert res.status_code == 200
    data = res.json()
    assert "linear" in data["metrics"]
    assert "ridge" in data["metrics"]
    assert "random_forest" in data["metrics"]
    assert len(data["feature_importance"]) > 0

