"""Application wiring smoke test: health, meta, auth and clock control."""

from __future__ import annotations

from tests.helpers import STAFF


def test_health_reports_dependencies(client):
    payload = client.get("/healthz").json()
    assert payload["status"] == "ok"
    assert payload["redis"] in {"ok", "degraded"}


def test_meta_never_echoes_credentials(client):
    payload = client.get("/api/v1/meta").json()
    assert payload["settings"]["database_url"] == "set"
    assert "password" not in str(payload).lower()
    assert payload["clock"].startswith("20")


def test_requests_require_an_actor(client):
    response = client.post("/api/v1/sources", json={"name": "x", "base_url": "http://site-stub.example"})
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "unauthenticated"


def test_seed_is_idempotent(api):
    again = api.seed()
    assert again["created"] == []
    assert again["total"] == 4


def test_clock_can_be_advanced(api):
    first = api.advance(days=1)
    second = api.advance(days=1)
    assert second["today"] > first["today"]
