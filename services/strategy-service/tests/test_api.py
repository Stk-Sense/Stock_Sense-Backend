import uuid


def create(client, definition, name="EMA cross"):
    response = client.post("/v1/strategies", json={"name": name, "definition": definition})
    assert response.status_code == 201, response.text
    return response.json()


def test_health_and_ready(client):
    assert client.get("/v1/health").json() == {"status": "ok"}
    assert client.get("/v1/ready").json() == {"status": "ready"}
    assert client.get("/v1/metrics").status_code == 200


def test_indicator_catalog(client):
    types = {item["type"] for item in client.get("/v1/indicators").json()["items"]}
    assert {"SMA", "EMA", "RSI", "MACD", "BBANDS", "ATR"} == types


def test_create_normalizes_definition_and_starts_at_version_one(client, definition):
    body = create(client, definition)
    assert body["latest_version"] == 1
    assert body["definition"]["sizing"] == {"percent_equity": 95.0}
    assert body["definition"]["side"] == "long"


def test_invalid_definition_is_rejected_with_issue_paths(client, definition):
    definition["entry"]["left"]["indicator"] = "ghost"
    response = client.post("/v1/strategies", json={"name": "bad", "definition": definition})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "INVALID_INPUT"
    assert error["details"]["issues"][0]["path"] == "entry.left.indicator"
    assert client.get("/v1/strategies").json()["total"] == 0


def test_malformed_body_uses_the_standard_error_envelope(client):
    response = client.post("/v1/strategies", json={"name": "x"})
    assert response.status_code == 422
    assert response.json()["error"]["details"]["issues"][0]["path"] == "body.definition"


def test_duplicate_name_conflicts(client, definition):
    create(client, definition)
    response = client.post("/v1/strategies", json={"name": "EMA cross", "definition": definition})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"


def test_versions_are_immutable_and_increment(client, definition):
    strategy_id = create(client, definition)["id"]
    original = client.get(f"/v1/strategies/{strategy_id}/versions/1").json()["definition"]

    changed = {**definition, "stop_loss_pct": 3}
    body = {"definition": changed, "change_note": "stop"}
    response = client.post(f"/v1/strategies/{strategy_id}/versions", json=body)
    assert response.status_code == 201
    assert response.json()["version"] == 2

    assert client.get(f"/v1/strategies/{strategy_id}/versions/1").json()["definition"] == original
    detail = client.get(f"/v1/strategies/{strategy_id}").json()
    assert detail["latest_version"] == 2
    assert detail["definition"]["stop_loss_pct"] == 3
    assert [v["version"] for v in client.get(f"/v1/strategies/{strategy_id}/versions").json()] == [2, 1]


def test_invalid_new_version_does_not_change_latest(client, definition):
    strategy_id = create(client, definition)["id"]
    response = client.post(f"/v1/strategies/{strategy_id}/versions", json={"definition": {"entry": {}}})
    assert response.status_code == 422
    assert client.get(f"/v1/strategies/{strategy_id}").json()["latest_version"] == 1


def test_archive_hides_strategy_but_keeps_versions(client, definition):
    strategy_id = create(client, definition)["id"]
    assert client.delete(f"/v1/strategies/{strategy_id}").status_code == 204
    assert client.get("/v1/strategies").json()["total"] == 0
    assert client.get("/v1/strategies", params={"include_archived": True}).json()["total"] == 1
    assert client.get(f"/v1/strategies/{strategy_id}/versions/1").status_code == 200
    response = client.post(f"/v1/strategies/{strategy_id}/versions", json={"definition": definition})
    assert response.status_code == 409


def test_not_found(client):
    missing = uuid.uuid4()
    assert client.get(f"/v1/strategies/{missing}").status_code == 404
    assert client.get(f"/v1/strategies/{missing}/versions/1").status_code == 404
    assert client.delete(f"/v1/strategies/{missing}").status_code == 404


def test_validate_endpoint_reports_without_saving(client, definition):
    response = client.post("/v1/strategies/validate", json={"definition": definition})
    assert response.json() == {"valid": True, "issues": []}
    del definition["exit"]
    body = client.post("/v1/strategies/validate", json={"definition": definition}).json()
    assert body["valid"] is False and body["issues"]
    assert client.get("/v1/strategies").json()["total"] == 0


def test_correlation_id_is_echoed(client):
    response = client.get("/v1/health", headers={"X-Correlation-ID": "abc"})
    assert response.headers["X-Correlation-ID"] == "abc"
