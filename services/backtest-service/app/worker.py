"""Celery worker. The database, not Celery, holds job state and results.

Start with: celery -A app.worker worker --loglevel=INFO
"""

import uuid
from typing import Callable

from celery import Celery
from celery.signals import worker_process_init
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.config import settings
from app.db import FAILED, QUEUED, RUNNING, SUCCEEDED, BacktestRun, SessionLocal, engine, utcnow
from app.runner import BacktestInputError, BacktestParams, run_backtest
from common.logging import configure_logging, get_logger, set_correlation_id
from strategy_dsl import DslValidationError

configure_logging(settings.LOG_LEVEL)
logger = get_logger("worker")

celery_app = Celery("backtest", broker=settings.CELERY_BROKER_URL)
celery_app.conf.update(
    task_ignore_result=True,
    # A backtest is long and CPU-bound: don't let one process hoard queued jobs.
    worker_prefetch_multiplier=1,
    task_soft_time_limit=settings.BACKTEST_TIMEOUT_SECONDS,
    task_time_limit=settings.BACKTEST_TIMEOUT_SECONDS + 30,
    # Must outlast the time limit, or Redis redelivers jobs that are still running.
    broker_transport_options={"visibility_timeout": settings.BACKTEST_TIMEOUT_SECONDS * 2},
    broker_connection_retry_on_startup=True,
)


@worker_process_init.connect
def _reset_db_pool(**_: object) -> None:
    """Forked workers must not share the parent's database connections."""
    engine.dispose(close=False)


def _claim(db: Session, run_id: uuid.UUID) -> bool:
    """Atomically move QUEUED to RUNNING, so a redelivered message cannot run a job twice."""
    result = db.execute(
        update(BacktestRun)
        .where(BacktestRun.id == run_id, BacktestRun.status == QUEUED)
        .values(status=RUNNING, started_at=utcnow())
    )
    db.commit()
    return result.rowcount == 1


def _params(run: BacktestRun) -> BacktestParams:
    return BacktestParams(
        definition=run.definition,
        strategy_name=run.strategy_name,
        exchange=run.exchange,
        symbol=run.symbol,
        timeframe=run.timeframe,
        start_ts=run.start_ts,
        end_ts=run.end_ts,
        initial_cash=run.initial_cash,
        maker_fee_bps=run.maker_fee_bps,
        taker_fee_bps=run.taker_fee_bps,
        slippage_bps=run.slippage_bps,
    )


def process_run(run_id: uuid.UUID, session_factory: Callable[[], Session] = SessionLocal) -> None:
    """Claim a run, execute it and record the outcome. Never raises for a failed backtest."""
    with session_factory() as db:
        if not _claim(db, run_id):
            logger.info(f"Backtest {run_id} is missing or already claimed; skipping")
            return
        params = _params(db.get_one(BacktestRun, run_id))

    outcome: dict[str, object]
    try:
        report = run_backtest(params)
        outcome = {
            "status": SUCCEEDED,
            "summary": report["summary"],
            "trade_statistics": report["trade_statistics"],
            "equity_curve": report["equity_curve"],
            "trades": report["trades"],
        }
    except (BacktestInputError, DslValidationError) as exc:
        outcome = {"status": FAILED, "error": str(exc)}
    except Exception as exc:  # includes SoftTimeLimitExceeded
        logger.exception(f"Backtest {run_id} failed: {exc}")
        outcome = {"status": FAILED, "error": f"Backtest failed: {exc!s}"[:2000]}

    with session_factory() as db:
        # Only a run this worker still owns may be finished; the read-side reaper may have failed it.
        db.execute(
            update(BacktestRun)
            .where(BacktestRun.id == run_id, BacktestRun.status == RUNNING)
            .values(finished_at=utcnow(), **outcome)
        )
        db.commit()
    logger.info(f"Backtest {run_id} finished: {outcome['status']}")


@celery_app.task(name="backtest.run")
def run_backtest_task(run_id: str) -> None:
    set_correlation_id(run_id)
    process_run(uuid.UUID(run_id))
