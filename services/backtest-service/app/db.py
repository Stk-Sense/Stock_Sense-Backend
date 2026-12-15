"""Database engine, session factory and the backtest run table."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Generator, Optional

from sqlalchemy import JSON, BigInteger, DateTime, Float, Index, Integer, String, Text, Uuid, create_engine, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, deferred, mapped_column, sessionmaker

from app.config import settings

engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

_Json = JSON().with_variant(JSONB, "postgresql")

QUEUED = "QUEUED"
RUNNING = "RUNNING"
SUCCEEDED = "SUCCEEDED"
FAILED = "FAILED"


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class BacktestRun(Base):
    __tablename__ = "backtest_runs"
    __table_args__ = (Index("idx_backtest_runs_created", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

    # Snapshot of what was requested, so a run can be reproduced whatever happens to the strategy later.
    strategy_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    strategy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    strategy_name: Mapped[str] = mapped_column(String(120), nullable=False)
    definition: Mapped[dict[str, Any]] = deferred(mapped_column(_Json, nullable=False))
    exchange: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    start_ts: Mapped[Optional[int]] = mapped_column(BigInteger)
    end_ts: Mapped[Optional[int]] = mapped_column(BigInteger)
    initial_cash: Mapped[float] = mapped_column(Float, nullable=False)
    maker_fee_bps: Mapped[float] = mapped_column(Float, nullable=False)
    taker_fee_bps: Mapped[float] = mapped_column(Float, nullable=False)
    slippage_bps: Mapped[float] = mapped_column(Float, nullable=False)

    status: Mapped[str] = mapped_column(String(16), nullable=False, default=QUEUED, index=True)
    error: Mapped[Optional[str]] = mapped_column(Text)
    summary: Mapped[Optional[dict[str, Any]]] = mapped_column(_Json)
    trade_statistics: Mapped[Optional[dict[str, Any]]] = deferred(mapped_column(_Json))
    equity_curve: Mapped[Optional[list[dict[str, Any]]]] = deferred(mapped_column(_Json))
    trades: Mapped[Optional[list[dict[str, Any]]]] = deferred(mapped_column(_Json))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


def init_db() -> None:
    Base.metadata.create_all(bind=engine)


def fail_lost_runs(db: Session) -> None:
    """Fail runs still RUNNING past the time limit, whose worker must have died.

    A worker killed outright cannot record its own failure, so this runs on reads.
    """
    # The margin keeps this from racing the worker's own soft-timeout handling.
    cutoff = utcnow() - timedelta(seconds=settings.BACKTEST_TIMEOUT_SECONDS + 60)
    result = db.execute(
        update(BacktestRun)
        .where(BacktestRun.status == RUNNING, BacktestRun.started_at < cutoff)
        .values(status=FAILED, error="Worker was lost or the run exceeded its time limit", finished_at=utcnow())
    )
    if result.rowcount:
        db.commit()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
