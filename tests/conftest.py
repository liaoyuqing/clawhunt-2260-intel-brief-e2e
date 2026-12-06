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
from tests.suite_token import SUITE_TOKEN  # noqa: E402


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
    # The orchestrated run points the export path at the object store; a local
    # run without one keeps the directory backend.
    backend = os.environ.get("E2E_STORAGE_BACKEND", "fs").strip().lower() or "fs"
    return Settings(
        database_url=scoped_url(run_schema["admin_url"], run_schema["name"]),
        redis_url=os.environ.get("E2E_REDIS_URL", ""),
        redis_key_prefix="intel2260",
        storage_backend=backend,
        storage_dir=str(storage_dir),
        s3_endpoint=os.environ.get("E2E_S3_ENDPOINT", ""),
        s3_bucket=os.environ.get("E2E_S3_BUCKET", "intel-brief"),
        s3_access_key=os.environ.get("E2E_S3_ACCESS_KEY", ""),
        s3_secret_key=os.environ.get("E2E_S3_SECRET_KEY", ""),
        source_site_base_url=stub_stack["site"],
        model_gateway_base_url=stub_stack["model"],
        crm_base_url=stub_stack["crm"],
        notifier_base_url=stub_stack["notifier"],
        ssrf_allow_hosts=("site-stub.example",),
        http_timeout_seconds=10.0,
        log_dir=str(log_dir),
        ui_staff_id="staff.lin",
        ui_supervisor_id="supervisor.zhou",
        # Minted per run by tests/suite_token.py: no value for it exists in the
        # repository, so a copied checkout cannot be started with a known token.
        actor_token=SUITE_TOKEN,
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
