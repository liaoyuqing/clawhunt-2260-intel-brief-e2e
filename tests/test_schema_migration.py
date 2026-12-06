"""The alembic migration and the ORM metadata must describe the same schema."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not os.environ.get("E2E_MIGRATION_URL"), reason="migration target database is not configured")
def test_alembic_upgrade_creates_every_business_table():
    url = os.environ["E2E_MIGRATION_URL"]
    env = dict(os.environ)
    env["DATABASE_URL"] = url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr

    import psycopg

    plain = url.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(plain) as connection:
        rows = connection.execute(
            "select table_name from information_schema.tables where table_schema = 'public'"
        ).fetchall()
    tables = {row[0] for row in rows}
    expected = {
        "app_user",
        "source_site",
        "fetch_attempt",
        "intel_item",
        "item_review",
        "brief",
        "brief_item",
        "brief_export",
        "daily_reminder",
        "audit_log",
    }
    assert expected <= tables


def test_every_business_table_carries_the_audit_columns():
    from app.models import Base

    required = {"id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at"}
    for table in Base.metadata.sorted_tables:
        columns = {column.name for column in table.columns}
        missing = required - columns
        assert not missing, f"{table.name} is missing {sorted(missing)}"
