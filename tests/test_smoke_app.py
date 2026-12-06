"""Application wiring smoke test: health, meta, auth and clock control."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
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


def test_identity_needs_the_suite_token(client, api):
    """A bare X-Actor is not enough: the suite token gates both surface types."""
    forged = client.post("/api/v1/sources", headers={"X-Actor": STAFF}, json={"name": "forged", "base_url": "http://site-stub.example"})
    assert forged.status_code == 401
    assert forged.json()["detail"]["code"] == "actor_token_required"

    page = client.post(
        "/ui/sources/new",
        data={"actor_id": "supervisor.zhou", "name": "forged page", "base_url": "http://site-stub.example", "crawl_paths": "/news/"},
    )
    assert page.status_code == 403
    assert page.json()["detail"]["code"] == "actor_token_required"


def test_an_unconfigured_suite_token_refuses_service(app):
    """Fail closed: no configured token means no service, never an open door."""
    unguarded_settings = app.state.settings.with_overrides(actor_token="")
    with TestClient(create_app(unguarded_settings)) as unguarded:
        response = unguarded.post(
            "/api/v1/sources",
            headers={"X-Actor": STAFF},
            json={"name": "no token", "base_url": "http://site-stub.example"},
        )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "actor_token_unconfigured"


def test_seed_is_idempotent(api):
    again = api.seed()
    assert again["created"] == []
    assert again["total"] == 4


def test_clock_can_be_advanced(api):
    first = api.advance(days=1)
    second = api.advance(days=1)
    assert second["today"] > first["today"]
