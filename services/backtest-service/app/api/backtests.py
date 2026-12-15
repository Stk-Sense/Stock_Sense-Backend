"""Backtest submission and results endpoints."""

import uuid
from typing import Callable, Optional

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, undefer

from app.config import settings
from app.db import FAILED, BacktestRun, fail_lost_runs, get_db, utcnow
from app.schemas import BacktestCreate, BacktestDetail, BacktestList
from app.strategy_client import StrategyClient, get_strategy_client
from app.worker import run_backtest_task
from common.errors import AppError, ErrorCode
from common.logging import get_logger
from strategy_dsl import DslValidationError, parse_definition

logger = get_logger("backtests")
router = APIRouter(tags=["Backtests"])


def get_enqueue() -> Callable[[str], None]:
    return lambda run_id: run_backtest_task.apply_async(args=[run_id], retry=False)


@router.post("/backtests", response_model=BacktestDetail, status_code=status.HTTP_202_ACCEPTED)
def submit_backtest(
    body: BacktestCreate,
    db: Session = Depends(get_db),
    strategies: StrategyClient = Depends(get_strategy_client),
    enqueue: Callable[[str], None] = Depends(get_enqueue),
) -> BacktestRun:
    """Queue a backtest. The strategy version is snapshotted now, so later edits cannot change it."""
    strategy = strategies.resolve(body.strategy_id, body.strategy_version)
    try:
        parse_definition(strategy.definition)
    except DslValidationError as exc:
        raise AppError(
            message="Stored strategy definition is no longer valid",
            code=ErrorCode.INVALID_INPUT,
            status_code=422,
            details={"issues": [issue.model_dump() for issue in exc.issues]},
        ) from exc

    run = BacktestRun(
        strategy_id=body.strategy_id,
        strategy_version=strategy.version,
        strategy_name=strategy.name,
        definition=strategy.definition,
        exchange=settings.EXCHANGE_ID,
        symbol=body.symbol,
        timeframe=body.timeframe,
        start_ts=body.start_ts,
        end_ts=body.end_ts,
        initial_cash=body.initial_cash,
        maker_fee_bps=body.maker_fee_bps,
        taker_fee_bps=body.taker_fee_bps,
        slippage_bps=body.slippage_bps,
    )
    db.add(run)
    db.commit()

    # Enqueue after commit so a fast worker can always see the row.
    try:
        enqueue(str(run.id))
    except Exception as exc:
        logger.exception(f"Could not enqueue backtest {run.id}: {exc}")
        run.status = FAILED
        run.error = "Could not reach the job queue"
        run.finished_at = utcnow()
        db.commit()
        raise AppError(
            message="Job queue is unavailable, try again shortly",
            code=ErrorCode.SERVICE_UNAVAILABLE,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc

    db.refresh(run)
    return _load_detail(db, run.id)


@router.get("/backtests", response_model=BacktestList)
def list_backtests(
    strategy_id: Optional[uuid.UUID] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> BacktestList:
    fail_lost_runs(db)
    condition = True if strategy_id is None else BacktestRun.strategy_id == strategy_id
    total = db.scalar(select(func.count()).select_from(BacktestRun).where(condition)) or 0
    rows = db.scalars(
        select(BacktestRun).where(condition).order_by(BacktestRun.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return BacktestList(items=rows, total=total)


def _load_detail(db: Session, run_id: uuid.UUID) -> BacktestRun:
    run = db.scalar(
        select(BacktestRun)
        .where(BacktestRun.id == run_id)
        .options(
            undefer(BacktestRun.definition),
            undefer(BacktestRun.trade_statistics),
            undefer(BacktestRun.equity_curve),
            undefer(BacktestRun.trades),
        )
    )
    if run is None:
        raise AppError(
            message=f"Backtest '{run_id}' not found",
            code=ErrorCode.NOT_FOUND,
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return run


@router.get("/backtests/{run_id}", response_model=BacktestDetail)
def get_backtest(run_id: uuid.UUID, db: Session = Depends(get_db)) -> BacktestRun:
    fail_lost_runs(db)
    return _load_detail(db, run_id)
