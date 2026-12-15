import uuid
from datetime import timedelta

import httpx
import pytest
from conftest import DEFINITION

from app.api.backtests import get_enqueue
from app.db import FAILED, RUNNING, BacktestRun, utcnow
from app.main import app
from app.strategy_client import StrategyClient
from common.errors import AppError

BODY = {"strategy_id": str(uuid.uuid4()), "symbol": "btc/usdt", "timeframe": "1h"}


def test_submit_queues_and_snapshots_strategy(client, enqueued):
    response = client.post("/v1/backtests", json=BODY)
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "QUEUED"
    assert body["strategy_version"] == 3
    assert body["definition"] == DEFINITION
    assert body["symbol"] == "BTC/USDT"
    assert enqueued == [body["id"]]


def test_pinned_version_is_used(client):
    assert client.post("/v1/backtests", json={**BODY, "strategy_version": 2}).json()["strategy_version"] == 2


def test_unknown_strategy_version_is_404_and_nothing_queued(client, enqueued):
    response = client.post("/v1/backtests", json={**BODY, "strategy_version": 99})
    assert response.status_code == 404
    assert enqueued == []


@pytest.mark.parametrize("change", [
    {"symbol": "../../etc/passwd"},
    {"symbol": "BTC/../USDT"},
    {"timeframe": "hourly"},
    {"timeframe": "0h"},
    {"timeframe": "../1h"},
    {"start_ts": 200, "end_ts": 100},
    {"initial_cash": 0},
    {"taker_fee_bps": -1},
])
def test_invalid_requests_are_rejected(client, enqueued, change):
    response = client.post("/v1/backtests", json={**BODY, **change})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_INPUT"
    assert enqueued == []


def test_queue_outage_fails_the_run_visibly(client):
    def broken(_):
        raise ConnectionError("redis down")

    app.dependency_overrides[get_enqueue] = lambda: broken
    response = client.post("/v1/backtests", json=BODY)
    assert response.status_code == 503
    run = client.get("/v1/backtests").json()["items"][0]
    assert run["status"] == "FAILED"
    assert "queue" in run["error"]


def test_list_filters_and_paginates(client):
    other = str(uuid.uuid4())
    client.post("/v1/backtests", json=BODY)
    client.post("/v1/backtests", json=BODY)
    client.post("/v1/backtests", json={**BODY, "strategy_id": other})

    assert client.get("/v1/backtests").json()["total"] == 3
    assert client.get("/v1/backtests", params={"strategy_id": other}).json()["total"] == 1
    page = client.get("/v1/backtests", params={"limit": 1, "offset": 1}).json()
    assert page["total"] == 3 and len(page["items"]) == 1
    assert "equity_curve" not in page["items"][0]


def test_get_missing_run_is_404(client):
    assert client.get(f"/v1/backtests/{uuid.uuid4()}").status_code == 404


def test_run_abandoned_by_a_dead_worker_is_failed_on_read(client, session_factory):
    run_id = client.post("/v1/backtests", json=BODY).json()["id"]
    with session_factory() as db:
        run = db.get(BacktestRun, uuid.UUID(run_id))
        run.status = RUNNING
        run.started_at = utcnow() - timedelta(days=1)
        db.commit()
    body = client.get(f"/v1/backtests/{run_id}").json()
    assert body["status"] == FAILED
    assert "Worker was lost" in body["error"]


def test_recent_running_run_is_left_alone(client, session_factory):
    run_id = client.post("/v1/backtests", json=BODY).json()["id"]
    with session_factory() as db:
        run = db.get(BacktestRun, uuid.UUID(run_id))
        run.status = RUNNING
        run.started_at = utcnow()
        db.commit()
    assert client.get(f"/v1/backtests/{run_id}").json()["status"] == RUNNING


def test_health(client):
    assert client.get("/v1/health").json() == {"status": "ok"}
    assert client.get("/v1/ready").json() == {"status": "ready"}


class TestStrategyClient:
    strategy_id = uuid.uuid4()

    def client(self, handler):
        return StrategyClient(base_url="http://strategy", transport=httpx.MockTransport(handler))

    def test_resolves_latest(self):
        def handler(request):
            assert request.url.path == f"/v1/strategies/{self.strategy_id}"
            return httpx.Response(200, json={"name": "n", "latest_version": 4, "definition": {"a": 1}})

        resolved = self.client(handler).resolve(self.strategy_id, None)
        assert (resolved.name, resolved.version, resolved.definition) == ("n", 4, {"a": 1})

    def test_pinned_version_uses_that_versions_definition(self):
        def handler(request):
            if request.url.path.endswith("/versions/2"):
                return httpx.Response(200, json={"version": 2, "definition": {"old": True}})
            return httpx.Response(200, json={"name": "n", "latest_version": 4, "definition": {"new": True}})

        assert self.client(handler).resolve(self.strategy_id, 2).definition == {"old": True}

    def test_not_found_maps_to_404(self):
        def handler(_):
            return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "gone"}})

        with pytest.raises(AppError) as exc:
            self.client(handler).resolve(self.strategy_id, None)
        assert exc.value.status_code == 404 and exc.value.message == "gone"

    @pytest.mark.parametrize("handler", [
        lambda _: httpx.Response(500),
        lambda _: (_ for _ in ()).throw(httpx.ConnectError("refused")),
    ])
    def test_outage_maps_to_503(self, handler):
        with pytest.raises(AppError) as exc:
            self.client(handler).resolve(self.strategy_id, None)
        assert exc.value.status_code == 503
