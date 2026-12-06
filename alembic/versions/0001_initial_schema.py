"""Initial schema for the intelligence briefing platform.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None

AUDIT_COLUMNS = (
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column("org_id", sa.String(64), nullable=False),
    sa.Column("site_id", sa.String(64), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("created_by", sa.String(64), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
)

TABLES = ("audit_log", "daily_reminder", "brief_export", "brief_item", "brief", "item_review", "intel_item", "fetch_attempt", "source_site", "app_user")


def _audit(columns=None):
    return [column.copy() for column in AUDIT_COLUMNS] + list(columns or [])


def upgrade() -> None:
    op.create_table(
        "app_user",
        *_audit(
            [
                sa.Column("login", sa.String(64), nullable=False, unique=True),
                sa.Column("display_name", sa.String(120), nullable=False),
                sa.Column("role", sa.String(32), nullable=False),
                sa.Column("member_org", sa.String(120), nullable=False, server_default=""),
            ]
        ),
    )
    op.create_table(
        "source_site",
        *_audit(
            [
                sa.Column("name", sa.String(120), nullable=False),
                sa.Column("base_url", sa.String(400), nullable=False),
                sa.Column("crawl_paths", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
                sa.Column("robots_policy", sa.String(32), nullable=False, server_default="respect"),
                sa.Column("active", sa.Boolean, nullable=False, server_default=sa.text("true")),
            ]
        ),
    )
    op.create_table(
        "fetch_attempt",
        *_audit(
            [
                sa.Column("source_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("source_site.id"), nullable=False),
                sa.Column("url", sa.String(600), nullable=False),
                sa.Column("status", sa.String(32), nullable=False),
                sa.Column("http_status", sa.Integer, nullable=True),
                sa.Column("reason", sa.String(64), nullable=False, server_default=""),
                sa.Column("target", sa.String(600), nullable=False, server_default=""),
                sa.Column("detail", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            ]
        ),
    )
    op.create_table(
        "intel_item",
        *_audit(
            [
                sa.Column("source_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("source_site.id"), nullable=False),
                sa.Column("url", sa.String(600), nullable=False),
                sa.Column("title", sa.String(300), nullable=False),
                sa.Column("origin_url", sa.String(600), nullable=False, server_default=""),
                sa.Column("summary", sa.Text, nullable=False, server_default=""),
                sa.Column("tags", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
                sa.Column("status", sa.String(32), nullable=False),
                sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
                sa.Column("reviewer_id", sa.String(64), nullable=False, server_default=""),
                sa.Column("approver_id", sa.String(64), nullable=False, server_default=""),
                sa.Column("review_note", sa.Text, nullable=False, server_default=""),
                sa.Column("cost_cents", sa.Integer, nullable=False, server_default="0"),
            ]
        ),
    )
    op.create_table(
        "item_review",
        *_audit(
            [
                sa.Column("item_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("intel_item.id"), nullable=False),
                sa.Column("reviewer_id", sa.String(64), nullable=False),
                sa.Column("decision", sa.String(32), nullable=False),
                sa.Column("note", sa.Text, nullable=False, server_default=""),
                sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
            ]
        ),
    )
    op.create_table(
        "brief",
        *_audit(
            [
                sa.Column("title", sa.String(200), nullable=False),
                sa.Column("week_start", sa.Date, nullable=False),
                sa.Column("status", sa.String(32), nullable=False),
                sa.Column("approved_by", sa.String(64), nullable=False, server_default=""),
                sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
                sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
                sa.UniqueConstraint("week_start", name="uq_brief_week_start"),
            ]
        ),
    )
    op.create_table(
        "brief_item",
        *_audit(
            [
                sa.Column("brief_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("brief.id"), nullable=False),
                sa.Column("item_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("intel_item.id"), nullable=False),
                sa.Column("section", sa.String(64), nullable=False, server_default="members"),
                sa.Column("snapshot", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            ]
        ),
    )
    op.create_table(
        "brief_export",
        *_audit(
            [
                sa.Column("brief_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("brief.id"), nullable=False),
                sa.Column("variant", sa.String(16), nullable=False),
                sa.Column("storage_key", sa.String(400), nullable=False),
                sa.Column("size_bytes", sa.Integer, nullable=False, server_default="0"),
                sa.Column("checksum", sa.String(80), nullable=False, server_default=""),
            ]
        ),
    )
    op.create_table(
        "daily_reminder",
        *_audit(
            [
                sa.Column("manager_id", sa.String(64), nullable=False),
                sa.Column("reminder_date", sa.Date, nullable=False),
                sa.Column("payload", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
                sa.Column("delivery_status", sa.String(32), nullable=False, server_default="queued"),
                sa.Column("channel_ref", sa.String(120), nullable=False, server_default=""),
            ]
        ),
    )
    op.create_table(
        "audit_log",
        *_audit(
            [
                sa.Column("event_type", sa.String(64), nullable=False),
                sa.Column("actor_id", sa.String(64), nullable=False, server_default="system"),
                sa.Column("subject_type", sa.String(64), nullable=False, server_default=""),
                sa.Column("subject_id", sa.String(64), nullable=False, server_default=""),
                sa.Column("detail", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            ]
        ),
    )

    op.create_index("ix_audit_log_event_type", "audit_log", ["event_type"])
    op.create_index("ix_intel_item_status", "intel_item", ["status"])
    op.create_index("ix_fetch_attempt_status", "fetch_attempt", ["status"])
    op.create_index("ix_brief_status", "brief", ["status"])


def downgrade() -> None:
    op.drop_index("ix_brief_status", table_name="brief")
    op.drop_index("ix_fetch_attempt_status", table_name="fetch_attempt")
    op.drop_index("ix_intel_item_status", table_name="intel_item")
    op.drop_index("ix_audit_log_event_type", table_name="audit_log")
    for table in TABLES:
        op.drop_table(table)
