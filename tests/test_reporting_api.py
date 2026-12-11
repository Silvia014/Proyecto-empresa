from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from kombu.exceptions import OperationalError

from services.reporting import routes


def _client():
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_current_inventory_user] = (
        lambda: {"id": "test-user", "is_active": True}
    )
    return TestClient(app)


def test_latest_pipeline_run_endpoint(monkeypatch):
    expected = {"run_id": "run-123", "status": "completed"}
    monkeypatch.setattr(routes, "get_latest_pipeline_run", lambda: expected)

    response = _client().get("/reporting/pipeline-runs/latest")

    assert response.status_code == 200
    assert response.json() == {"run": expected}


def test_weekly_performance_endpoint_passes_filters(monkeypatch):
    expected = {"week_start": "2026-11-02", "locations": []}
    captured = {}

    def fake_get_report(**kwargs):
        captured.update(kwargs)
        return expected

    monkeypatch.setattr(
        routes, "get_weekly_location_performance", fake_get_report
    )

    response = _client().get(
        "/reporting/weekly-location-performance",
        params={
            "week_start": "2026-11-02",
            "location_id": "CO-MDE-01",
            "country": "CO",
            "limit": 20,
        },
    )

    assert response.status_code == 200
    assert response.json() == expected
    assert captured["week_start"].isoformat() == "2026-11-02"
    assert captured["location_id"] == "CO-MDE-01"
    assert captured["country"] == "CO"
    assert captured["limit"] == 20


def test_manual_pipeline_trigger_returns_accepted(monkeypatch):
    calls = []

    monkeypatch.setattr(
        routes.run_weekly_business_report,
        "apply_async",
        lambda **kwargs: calls.append(kwargs) or SimpleNamespace(id="task-123"),
    )

    response = _client().post(
        "/reporting/pipeline-runs",
        json={"week_start": "2026-11-02"},
    )

    assert response.status_code == 202
    payload = response.json()
    assert payload["status"] == "pending"
    assert payload["week_start"] == "2026-11-02"
    assert payload["task_id"] == "task-123"
    assert payload["trigger_source"] == "manual"
    assert calls == [{"kwargs": {"week_start": "2026-11-02"}}]


def test_manual_pipeline_trigger_returns_unavailable_when_queue_fails(monkeypatch):
    def fail(**kwargs):
        raise OperationalError("queue unavailable")

    monkeypatch.setattr(routes.run_weekly_business_report, "apply_async", fail)

    response = _client().post("/reporting/pipeline-runs", json={})

    assert response.status_code == 503
    assert response.json() == {"detail": "The task queue is unavailable."}


def test_manual_pipeline_trigger_rejects_non_monday():
    response = _client().post(
        "/reporting/pipeline-runs",
        json={"week_start": "2026-11-03"},
    )
    assert response.status_code == 400
