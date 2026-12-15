import math
import os
import tempfile

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["CELERY_BROKER_URL"] = "memory://"

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.backtests import get_enqueue
from app.config import settings
from app.db import Base, get_db
from app.main import app
from app.strategy_client import ResolvedStrategy, get_strategy_client
from common.errors import AppError, ErrorCode

HOUR = 3_600_000
START = 1_704_067_200_000  # 2024-01-01 UTC

DEFINITION = {
    "indicators": [
        {"id": "fast", "type": "SMA", "params": {"period": 3}},
        {"id": "slow", "type": "SMA", "params": {"period": 8}},
    ],
    "entry": {"left": {"indicator": "fast"}, "op": "crosses_above", "right": {"indicator": "slow"}},
    "exit": {"left": {"indicator": "fast"}, "op": "crosses_below", "right": {"indicator": "slow"}},
}


def write_candles(root, symbol="BTC/USDT", timeframe="1h", count=500, exchange="binance"):
    prices = [100 + 20 * math.sin(i / 12) + i * 0.02 for i in range(count)]
    frame = pd.DataFrame(
        {
            "ts": [START + i * HOUR for i in range(count)],
            "open": prices,
            "high": [p + 1 for p in prices],
            "low": [p - 1 for p in prices],
            "close": [p + 0.5 for p in prices],
            "volume": [10.0] * count,
        }
    )
    directory = os.path.join(root, exchange, symbol.replace("/", "-"), timeframe)
    os.makedirs(directory, exist_ok=True)
    pq.write_table(pa.Table.from_pandas(frame, preserve_index=False), os.path.join(directory, "2024.parquet"))


@pytest.fixture
def data_store():
    original = settings.DATA_STORE_DIR
    with tempfile.TemporaryDirectory() as root:
        settings.DATA_STORE_DIR = root
        write_candles(root)
        yield root
    settings.DATA_STORE_DIR = original


@pytest.fixture
def session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False)


class FakeStrategies:
    def __init__(self):
        self.calls = []

    def resolve(self, strategy_id, version):
        self.calls.append((strategy_id, version))
        if version == 99:
            raise AppError("no such version", ErrorCode.NOT_FOUND, 404)
        return ResolvedStrategy("SMA cross", version or 3, DEFINITION)


@pytest.fixture
def enqueued():
    return []


@pytest.fixture
def client(session_factory, enqueued):
    def override_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_strategy_client] = FakeStrategies
    app.dependency_overrides[get_enqueue] = lambda: enqueued.append
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.clear()
