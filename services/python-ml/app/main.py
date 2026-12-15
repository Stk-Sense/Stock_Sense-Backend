from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from .backtester import run_backtest
from .orderbook import compute_impact_curve, simulate_order_book
from .regression import run_regression
from .schemas import (
    BacktestRequest,
    OrderBookImpactRequest,
    OrderBookSimulateRequest,
    RegressionRequest,
)

app = FastAPI(title="StockSense Python Quant & ML Service", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "stocksense-python"}


@app.post("/api/backtest")
def api_backtest(req: BacktestRequest):
    try:
        return run_backtest(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/orderbook/simulate")
def api_orderbook_simulate(req: OrderBookSimulateRequest):
    try:
        return simulate_order_book(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/orderbook/impact")
def api_orderbook_impact(req: OrderBookImpactRequest):
    try:
        return compute_impact_curve(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/regression/train-predict")
def api_regression(req: RegressionRequest):
    try:
        return run_regression(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

