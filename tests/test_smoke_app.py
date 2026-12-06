"""Application wiring smoke test: health, meta, auth and clock control."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.settings import ConfigurationError
from tests.helpers import STAFF, SUITE_TOKEN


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


@pytest.mark.parametrize(
    "supplied",
    [
        pytest.param("", id="empty"),
        pytest.param("short-value", id="too-short"),
        pytest.param("suite-scoped-token", id="published-default"),
        pytest.param("changeme", id="tutorial-default"),
    ],
)
def test_a_published_suite_token_stops_the_boot(app, supplied):
    """Fail fast: a published or weak token is refused before anything listens."""
    with pytest.raises(ConfigurationError) as refused:
        create_app(app.state.settings.with_overrides(actor_token=supplied))
    assert "run-scoped random value" in str(refused.value)


def test_the_suite_token_is_not_a_repository_value(app):
    """The running token is minted per run, so no file can preselect it."""
    assert len(SUITE_TOKEN) >= 16
    assert SUITE_TOKEN.lower() not in {"suite-scoped-token", "changeme", "test", "secret"}
    assert app.state.settings.actor_token == SUITE_TOKEN


def test_admin_bootstrap_surfaces_still_need_credentials(client):
    """Seeding runs before users exist, so it takes the token only; the clock takes a role."""
    seeded = client.post("/api/v1/admin/seed")
    assert seeded.status_code == 401
    assert seeded.json()["detail"]["code"] == "actor_token_required"

    clocked = client.post("/api/v1/admin/clock", headers={"X-Actor-Token": SUITE_TOKEN}, json={"advance_days": 1})
    assert clocked.status_code == 401
    assert clocked.json()["detail"]["code"] == "unauthenticated"


def test_seed_is_idempotent(api):
    again = api.seed()
    assert again["created"] == []
    assert again["total"] == 4


def test_clock_can_be_advanced(api):
    first = api.advance(days=1)
    second = api.advance(days=1)
    assert second["today"] > first["today"]