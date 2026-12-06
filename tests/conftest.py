"""App fixtures: one FastAPI instance bound to the session schema and stub stack."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.main import create_app  # noqa: E402
from app.settings import Settings  # noqa: E402


def scoped_url(url: str, schema: str) -> str:
    parsed = make_url(url)
    options = parsed.query.get("options")
    search_path = f"-csearch_path={schema}"
    if options:
        search_path = f"{options} {search_path}"
    return parsed.update_query_dict({"options": search_path}).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def settings(run_schema, stub_stack, tmp_path_factory):
    log_dir = tmp_path_factory.mktemp("app-logs")
    storage_dir = tmp_path_factory.mktemp("exports")
    alias_env = ",".join(f"{host}={addr[0]}:{addr[1]}" for host, addr in stub_stack["aliases"].items())
    os.environ["STUB_HOST_ALIASES"] = alias_env
    return Settings(
        database_url=scoped_url(run_schema["admin_url"], run_schema["name"]),
        redis_url=os.environ.get("E2E_REDIS_URL", ""),
        redis_key_prefix="intel2260",
        storage_backend="fs",
        storage_dir=str(storage_dir),
        source_site_base_url=stub_stack["site"],
        model_gateway_base_url=stub_stack["model"],
        crm_base_url=stub_stack["crm"],
        notifier_base_url=stub_stack["notifier"],
        ssrf_allow_hosts=("site-stub.example",),
        http_timeout_seconds=10.0,
        log_dir=str(log_dir),
        ui_staff_id="staff.lin",
        ui_supervisor_id="supervisor.zhou",
    )


@pytest.fixture(scope="session")
def app(settings):
    return create_app(settings)


@pytest.fixture(scope="session")
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def api(client):
    from tests.helpers import Api

    api = Api(client)
    api.seed()
    return api
