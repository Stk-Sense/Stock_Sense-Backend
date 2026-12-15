import os

os.environ["DATABASE_URL"] = "sqlite://"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app


@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)

    def override():
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def definition():
    return {
        "indicators": [
            {"id": "fast", "type": "EMA", "params": {"period": 12}},
            {"id": "slow", "type": "EMA", "params": {"period": 26}},
        ],
        "entry": {"left": {"indicator": "fast"}, "op": "crosses_above", "right": {"indicator": "slow"}},
        "exit": {"left": {"indicator": "fast"}, "op": "crosses_below", "right": {"indicator": "slow"}},
    }
