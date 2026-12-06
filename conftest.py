"""Session fixtures: one PostgreSQL schema, in-process stub servers.

The suite boots the stub services in this process on free ports and points the
application at them through logical host names resolved by an alias map, so the
SSRF allowlist and the real socket target stay separate concerns.
"""

from __future__ import annotations

import itertools
import os
import sys
import threading
import uuid
from pathlib import Path

import pytest
import uvicorn

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from app.net import base_url, free_port, loopback, wait_for  # noqa: E402
from stubs import crm, model_gateway, notifier, source_site  # noqa: E402

SITE_HOST = "site-stub.example"
MODEL_HOST = "model-gateway.example"
CRM_HOST = "crm-stub.example"
NOTIFIER_HOST = "notifier-stub.example"


class StubServer:
    """uvicorn in a daemon thread; the port is chosen by the OS."""

    def __init__(self, name: str, factory) -> None:
        self.name = name
        self.port = free_port()
        config = uvicorn.Config(factory(self.port), host=loopback(), port=self.port, log_level="warning", access_log=False)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True, name=f"stub-{self.name}")

    def start(self) -> "StubServer":
        self.thread.start()
        if not wait_for(self.port, timeout=40):
            raise RuntimeError(f"stub {self.name} did not become ready")
        return self

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=15)

    @property
    def url(self) -> str:
        return base_url(self.port)


@pytest.fixture(scope="session")
def stub_stack():
    servers = [
        StubServer("site", lambda port: source_site.build(base_url(port))),
        StubServer("model", lambda port: model_gateway.app),
        StubServer("crm", lambda port: crm.app),
        StubServer("notifier", lambda port: notifier.app),
    ]
    for server in servers:
        server.start()
    site, model, crm_server, notifier_server = servers
    stack = {
        "site": f"http://{SITE_HOST}",
        "model": f"http://{MODEL_HOST}",
        "crm": f"http://{CRM_HOST}",
        "notifier": f"http://{NOTIFIER_HOST}",
        "aliases": {
            SITE_HOST: (loopback(), site.port),
            MODEL_HOST: (loopback(), model.port),
            CRM_HOST: (loopback(), crm_server.port),
            NOTIFIER_HOST: (loopback(), notifier_server.port),
        },
        "ports": {
            "site": site.port,
            "model": model.port,
            "crm": crm_server.port,
            "notifier": notifier_server.port,
        },
        "servers": servers,
    }
    yield stack
    for server in servers:
        server.stop()


@pytest.fixture(scope="session")
def admin_database_url():
    url = os.environ.get("E2E_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("E2E_DATABASE_URL is not configured")
    return url


@pytest.fixture(scope="session")
def run_schema(admin_database_url):
    """One schema per test session; tables are truncated between cases."""
    from sqlalchemy import create_engine, text

    schema_name = f"e2e_{uuid.uuid4().hex[:10]}"
    admin = create_engine(admin_database_url, future=True, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema_name}"'))
    scoped_url = admin_database_url
    info = {"name": schema_name, "admin_url": admin_database_url, "url": scoped_url, "admin": admin}
    yield info
    with admin.connect() as connection:
        connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
    admin.dispose()


@pytest.fixture(scope="session")
def schema_engine(run_schema):
    from sqlalchemy import create_engine

    engine = create_engine(
        run_schema["admin_url"],
        future=True,
        connect_args={"options": f"-csearch_path={run_schema['name']}"},
    )
    yield engine
    engine.dispose()


TABLES = [
    "audit_log",
    "brief_export",
    "brief_item",
    "brief",
    "daily_reminder",
    "item_review",
    "intel_item",
    "fetch_attempt",
    "source_site",
    "app_user",
]


def _truncate(engine) -> None:
    from sqlalchemy import text

    with engine.begin() as connection:
        for table in TABLES:
            connection.execute(text(f"TRUNCATE TABLE {table} CASCADE"))


@pytest.fixture(autouse=True)
def clean_tables(request):
    """Every API case starts from empty tables in the shared schema."""
    needs_database = {"api", "client"} & set(request.fixturenames)
    if not needs_database:
        yield
        return
    engine = request.getfixturevalue("schema_engine")
    _truncate(engine)
    yield
    _truncate(engine)



