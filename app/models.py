"""ORM models: every business table carries the mandated audit columns."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from . import constants as c


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Base(DeclarativeBase):
    pass


class AuditColumns:
    id: Mapped[uuid.UUID] = mapped_column(PgUuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[str] = mapped_column(String(64), nullable=False, default=c.ORG_ID)
    site_id: Mapped[str] = mapped_column(String(64), nullable=False, default=c.SITE_ID)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class User(AuditColumns, Base):
    __tablename__ = "app_user"

    login: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    member_org: Mapped[str] = mapped_column(String(120), nullable=False, default="")


class SourceSite(AuditColumns, Base):
    __tablename__ = "source_site"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    base_url: Mapped[str] = mapped_column(String(400), nullable=False)
    crawl_paths: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    robots_policy: Mapped[str] = mapped_column(String(32), nullable=False, default="respect")
    active: Mapped[bool] = mapped_column(default=True, nullable=False)


class FetchAttempt(AuditColumns, Base):
    """One crawl/pipeline attempt, including the blocked ones."""

    __tablename__ = "fetch_attempt"

    source_id: Mapped[uuid.UUID] = mapped_column(PgUuid(as_uuid=True), ForeignKey("source_site.id"), nullable=False)
    url: Mapped[str] = mapped_column(String(600), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reason: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    target: Mapped[str] = mapped_column(String(600), nullable=False, default="")
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class Item(AuditColumns, Base):
    __tablename__ = "intel_item"

    source_id: Mapped[uuid.UUID] = mapped_column(PgUuid(as_uuid=True), ForeignKey("source_site.id"), nullable=False)
    url: Mapped[str] = mapped_column(String(600), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    origin_url: Mapped[str] = mapped_column(String(600), nullable=False, default="")
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tags: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=c.ITEM_CRAWLED)
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewer_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    approver_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    review_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    cost_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ItemReview(AuditColumns, Base):
    __tablename__ = "item_review"

    item_id: Mapped[uuid.UUID] = mapped_column(PgUuid(as_uuid=True), ForeignKey("intel_item.id"), nullable=False)
    reviewer_id: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reviewed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Brief(AuditColumns, Base):
    __tablename__ = "brief"
    __table_args__ = (UniqueConstraint("week_start", name="uq_brief_week_start"),)

    title: Mapped[str] = mapped_column(String(200), nullable=False)
    week_start: Mapped[dt.date] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=c.BRIEF_DRAFT)
    approved_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BriefItem(AuditColumns, Base):
    __tablename__ = "brief_item"

    brief_id: Mapped[uuid.UUID] = mapped_column(PgUuid(as_uuid=True), ForeignKey("brief.id"), nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(PgUuid(as_uuid=True), ForeignKey("intel_item.id"), nullable=False)
    section: Mapped[str] = mapped_column(String(64), nullable=False, default="members")
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class BriefExport(AuditColumns, Base):
    __tablename__ = "brief_export"

    brief_id: Mapped[uuid.UUID] = mapped_column(PgUuid(as_uuid=True), ForeignKey("brief.id"), nullable=False)
    variant: Mapped[str] = mapped_column(String(16), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(400), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    checksum: Mapped[str] = mapped_column(String(80), nullable=False, default="")


class Reminder(AuditColumns, Base):
    __tablename__ = "daily_reminder"

    manager_id: Mapped[str] = mapped_column(String(64), nullable=False)
    reminder_date: Mapped[dt.date] = mapped_column(nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    delivery_status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    channel_ref: Mapped[str] = mapped_column(String(120), nullable=False, default="")


class AuditLog(AuditColumns, Base):
    __tablename__ = "audit_log"

    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    subject_type: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    subject_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
