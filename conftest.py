"""Session fixtures: one PostgreSQL schema, in-process stub servers.

The suite boots the stub services in this process on free ports and points the
application at them through logical host names resolved by an alias map, so the
SSRF allowlist and the real socket target stay separate concerns.
"""

from __future__ import annotations

import itertools
import os
import secrets
import subprocess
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


def _maybe_object_store(servers):
    """Start the in-process object store when this run asks for the S3 backend.

    The orchestrated stack passes the endpoint in through the environment, so this
    only acts when a local run selects the S3 backend without one: the stub is
    started here rather than by a separate process, so the local reproduction
    path stays a single pytest command.
    """
    endpoint = os.environ.get("E2E_S3_ENDPOINT", "").strip()
    if endpoint:
        return endpoint
    backend = (os.environ.get("E2E_STORAGE_BACKEND", "fs").strip().lower() or "fs")
    if backend != "s3":
        return ""
    access_key = os.environ.get("E2E_S3_ACCESS_KEY") or secrets.token_hex(16)
    secret_key = os.environ.get("E2E_S3_SECRET_KEY") or secrets.token_hex(32)
    # The stub reads its key pair at import time, so the values must be in the
    # environment before the module is first imported.
    os.environ["S3_ACCESS_KEY"] = access_key
    os.environ["S3_SECRET_KEY"] = secret_key
    os.environ["E2E_S3_ACCESS_KEY"] = access_key
    os.environ["E2E_S3_SECRET_KEY"] = secret_key
    os.environ.setdefault("E2E_S3_BUCKET", "intel-brief")
    from stubs import s3_store

    server = StubServer("object-store", lambda port: s3_store.create_app())
    server.start()
    servers.append(server)
    endpoint = base_url(server.port)
    os.environ["E2E_S3_ENDPOINT"] = endpoint
    return endpoint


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
    stack["object_store"] = _maybe_object_store(servers)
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
    """One schema per test session, built by the migration, truncated between cases."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    schema_name = f"e2e_{uuid.uuid4().hex[:10]}"
    admin = create_engine(admin_database_url, future=True, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema_name}"'))
    # The tables come from `alembic upgrade head`, exactly the way the
    # orchestrated run builds them: the application no longer creates its own
    # schema, so this fixture is the only thing that can hand it one.
    scoped_url = make_url(admin_database_url).update_query_dict(
        {"options": f"-csearch_path={schema_name}"}
    ).render_as_string(hide_password=False)
    env = dict(os.environ)
    env["DATABASE_URL"] = scoped_url
    migrated = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    if migrated.returncode != 0:
        raise RuntimeError(f"alembic upgrade head failed for {schema_name}: {migrated.stderr}")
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


