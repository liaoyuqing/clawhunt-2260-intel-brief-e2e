"""Review, approval, reminder, brief drafting, brief approval and export."""

from __future__ import annotations

import datetime as dt

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import constants as c
from ..logging_setup import event
from ..models import AuditLog, Brief, BriefExport, BriefItem, Item, ItemReview, Reminder, User
from .pipeline import remove_from_unpublished_drafts
from .stubs import StubClients

TEMPLATE_DIR = str(__import__("pathlib").Path(__file__).resolve().parent.parent / "templates")


class WorkflowError(Exception):
    """Carries the HTTP semantics the API layer translates."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class Workflow:
    def __init__(self, clients: StubClients, clock, storage) -> None:
        self.clients = clients
        self.clock = clock
        self.storage = storage
        self.env = Environment(
            loader=FileSystemLoader(TEMPLATE_DIR),
            autoescape=select_autoescape(["html", "xml"]),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self.env.filters["md"] = lambda value: value

    # ---------- item level ----------
    def submit_review(self, session: Session, item_id, reviewer: User, decision: str, note: str) -> dict:
        item = session.get(Item, item_id)
        if item is None or item.deleted_at is not None:
            raise WorkflowError(404, "item_not_found", "item does not exist")
        if item.status != c.ITEM_PENDING_REVIEW:
            raise WorkflowError(409, "item_not_pending_review", f"item status is {item.status}")
        if decision not in (c.REVIEW_APPROVE, c.REVIEW_REJECT):
            raise WorkflowError(422, "invalid_decision", "decision must be approve or reject")
        item.reviewer_id = reviewer.login
        item.review_note = note
        item.status = c.ITEM_REVIEWED if decision == c.REVIEW_APPROVE else c.ITEM_REJECTED
        session.add(
            ItemReview(
                item_id=item.id,
                reviewer_id=reviewer.login,
                decision=decision,
                note=note,
                reviewed_at=self.clock.now(),
                created_by=reviewer.login,
            )
        )
        session.add(
            AuditLog(
                event_type=c.AUDIT_ITEM_REVIEWED,
                actor_id=reviewer.login,
                subject_type="item",
                subject_id=str(item.id),
                detail={"decision": decision, "note": note},
                created_by=reviewer.login,
            )
        )
        session.commit()
        event(c.AUDIT_ITEM_REVIEWED, actor_id=reviewer.login, subject_type="item", subject_id=str(item.id), detail={"decision": decision})
        return {"item_id": str(item.id), "status": item.status, "reviewer_id": item.reviewer_id}

    def approve_item(self, session: Session, item_id, approver: User) -> dict:
        item = session.get(Item, item_id)
        if item is None or item.deleted_at is not None:
            raise WorkflowError(404, "item_not_found", "item does not exist")
        if item.status != c.ITEM_REVIEWED:
            raise WorkflowError(409, "item_not_ready_for_approval", f"item status is {item.status}")
        if item.reviewer_id and item.reviewer_id == approver.login:
            session.add(
                AuditLog(
                    event_type=c.AUDIT_SELF_APPROVAL_DENIED,
                    actor_id=approver.login,
                    subject_type="item",
                    subject_id=str(item.id),
                    detail={"reviewer_id": item.reviewer_id, "approver_id": approver.login, "http_status": 403},
                    created_by=approver.login,
                )
            )
            session.commit()
            event(
                c.AUDIT_SELF_APPROVAL_DENIED,
                actor_id=approver.login,
                status_code=403,
                subject_type="item",
                subject_id=str(item.id),
                detail={"reviewer_id": item.reviewer_id},
            )
            raise WorkflowError(403, "self_approval_forbidden", "a reviewer cannot approve an item they reviewed")
        item.approver_id = approver.login
        item.status = c.ITEM_APPROVED
        session.add(
            AuditLog(
                event_type=c.AUDIT_ITEM_APPROVED,
                actor_id=approver.login,
                subject_type="item",
                subject_id=str(item.id),
                detail={"reviewer_id": item.reviewer_id},
                created_by=approver.login,
            )
        )
        session.commit()
        event(c.AUDIT_ITEM_APPROVED, actor_id=approver.login, subject_type="item", subject_id=str(item.id))
        return {"item_id": str(item.id), "status": item.status, "approver_id": item.approver_id}

    # ---------- reminder ----------
    def daily_reminder(self, session: Session, manager: User) -> dict:
        today = self.clock.today()
        existing = session.execute(
            select(Reminder).where(Reminder.manager_id == manager.login).where(Reminder.reminder_date == today)
        ).scalars().first()
        if existing is not None:
            return {"reminder_id": str(existing.id), "duplicate": True, "items": len(existing.payload.get("items", []))}
        pending = session.execute(
            select(Item)
            .where(Item.status == c.ITEM_APPROVED)
            .where(Item.deleted_at.is_(None))
            .order_by(Item.created_at)
        ).scalars().all()
        payload_items = [
            {"item_id": str(item.id), "title": item.title, "origin_url": item.origin_url, "tags": item.tags}
            for item in pending
        ]
        reminder = Reminder(
            manager_id=manager.login,
            reminder_date=today,
            payload={"items": payload_items, "generated_for": manager.member_org},
            delivery_status="queued",
            created_by="scheduler",
        )
        session.add(reminder)
        session.flush()
        receipt = self.clients.notify(
            channel="inapp",
            recipient=manager.login,
            subject=f"Today's intelligence digest for {manager.member_org}",
            body=f"{len(payload_items)} approved items are ready for review.",
            idempotency_key=f"reminder:{manager.login}:{today.isoformat()}",
        )
        reminder.delivery_status = "sent"
        reminder.channel_ref = receipt.get("notification_id", "")
        session.add(
            AuditLog(
                event_type=c.AUDIT_REMINDER_SENT,
                actor_id="scheduler",
                subject_type="reminder",
                subject_id=str(reminder.id),
                detail={"manager_id": manager.login, "items": len(payload_items), "channel_ref": reminder.channel_ref},
                created_by="scheduler",
            )
        )
        session.commit()
        event(
            c.AUDIT_REMINDER_SENT,
            actor_id="scheduler",
            subject_type="reminder",
            subject_id=str(reminder.id),
            detail={"manager_id": manager.login, "items": len(payload_items)},
        )
        return {"reminder_id": str(reminder.id), "duplicate": False, "items": len(payload_items), "channel_ref": reminder.channel_ref}

    # ---------- brief ----------
    def draft_weekly_brief(self, session: Session, actor: User) -> dict:
        today = self.clock.today()
        week_start = today - dt.timedelta(days=today.weekday())
        existing = session.execute(select(Brief).where(Brief.week_start == week_start)).scalars().first()
        if existing is not None:
            return {"brief_id": str(existing.id), "duplicate": True, "status": existing.status, "items": 0}
        approved = session.execute(
            select(Item).where(Item.status == c.ITEM_APPROVED).where(Item.deleted_at.is_(None)).order_by(Item.created_at)
        ).scalars().all()
        brief = Brief(
            title=f"Weekly intelligence brief, week of {week_start.isoformat()}",
            week_start=week_start,
            status=c.BRIEF_DRAFT,
            created_by=actor.login,
        )
        session.add(brief)
        session.flush()
        for item in approved:
            session.add(
                BriefItem(
                    brief_id=brief.id,
                    item_id=item.id,
                    section="members",
                    snapshot={
                        "title": item.title,
                        "summary": item.summary,
                        "origin_url": item.origin_url,
                        "tags": item.tags,
                        "reviewer_id": item.reviewer_id,
                        "approver_id": item.approver_id,
                    },
                    created_by=actor.login,
                )
            )
        session.add(
            AuditLog(
                event_type=c.AUDIT_BRIEF_DRAFTED,
                actor_id=actor.login,
                subject_type="brief",
                subject_id=str(brief.id),
                detail={"items": len(approved), "week_start": week_start.isoformat()},
                created_by=actor.login,
            )
        )
        session.commit()
        event(c.AUDIT_BRIEF_DRAFTED, actor_id=actor.login, subject_type="brief", subject_id=str(brief.id), detail={"items": len(approved)})
        return {"brief_id": str(brief.id), "duplicate": False, "status": brief.status, "items": len(approved)}

    def submit_brief(self, session: Session, brief_id, actor: User) -> dict:
        brief = session.get(Brief, brief_id)
        if brief is None:
            raise WorkflowError(404, "brief_not_found", "brief does not exist")
        if brief.status != c.BRIEF_DRAFT:
            raise WorkflowError(409, "brief_not_draft", f"brief status is {brief.status}")
        brief.status = c.BRIEF_PENDING_APPROVAL
        session.commit()
        return {"brief_id": str(brief.id), "status": brief.status}

    def approve_brief(self, session: Session, brief_id, approver: User) -> dict:
        brief = session.get(Brief, brief_id)
        if brief is None:
            raise WorkflowError(404, "brief_not_found", "brief does not exist")
        if brief.status not in (c.BRIEF_DRAFT, c.BRIEF_PENDING_APPROVAL):
            raise WorkflowError(409, "brief_not_pending_approval", f"brief status is {brief.status}")
        rows = session.execute(select(BriefItem).where(BriefItem.brief_id == brief.id).where(BriefItem.deleted_at.is_(None))).scalars().all()
        if not rows:
            raise WorkflowError(409, "brief_is_empty", "brief has no items to publish")
        brief.status = c.BRIEF_APPROVED
        brief.approved_by = approver.login
        brief.approved_at = self.clock.now()
        session.add(
            AuditLog(
                event_type=c.AUDIT_BRIEF_APPROVED,
                actor_id=approver.login,
                subject_type="brief",
                subject_id=str(brief.id),
                detail={"items": len(rows)},
                created_by=approver.login,
            )
        )
        session.commit()
        event(c.AUDIT_BRIEF_APPROVED, actor_id=approver.login, subject_type="brief", subject_id=str(brief.id), detail={"items": len(rows)})
        return {"brief_id": str(brief.id), "status": brief.status, "items": len(rows)}

    # ---------- export ----------
    def export_brief(self, session: Session, brief_id, actor: User) -> dict:
        brief = session.get(Brief, brief_id)
        if brief is None:
            raise WorkflowError(404, "brief_not_found", "brief does not exist")
        if brief.status not in (c.BRIEF_APPROVED, c.BRIEF_PUBLISHED):
            raise WorkflowError(409, "brief_not_approved", f"brief status is {brief.status}")
        rows = session.execute(select(BriefItem).where(BriefItem.brief_id == brief.id).where(BriefItem.deleted_at.is_(None))).scalars().all()
        sections = []
        for row in rows:
            item = session.get(Item, row.item_id)
            if item is None or item.deleted_at is not None or item.status == c.ITEM_EXPIRED_OFFLINE:
                continue
            sections.append({"id": str(item.id), "title": item.title, "summary": item.summary, "origin_url": item.origin_url, "tags": item.tags, "reviewer": item.reviewer_id, "approver": item.approver_id})
        if brief.status == c.BRIEF_APPROVED:
            brief.status = c.BRIEF_PUBLISHED
            brief.published_at = self.clock.now()
        exports = {}
        for variant in (c.EXPORT_STAFF, c.EXPORT_PUBLIC):
            for fmt in ("md", "html"):
                template = self.env.get_template(f"brief_{variant}.{fmt}.j2")
                rendered = template.render(
                    brief=brief,
                    items=sections,
                    generated_at=self.clock.now().isoformat(),
                    generated_for=brief.created_by,
                    public_view=variant == c.EXPORT_PUBLIC,
                ).encode("utf-8")
                key = f"exports/{brief.id}/{variant}.{fmt}"
                stored = self.storage.put(key, rendered)
                session.add(
                    BriefExport(
                        brief_id=brief.id,
                        variant=variant,
                        storage_key=key,
                        size_bytes=stored["size"],
                        checksum=stored["checksum"],
                        created_by=actor.login,
                    )
                )
                exports[f"{variant}.{fmt}"] = {"key": key, "uri": stored["uri"], "size": stored["size"], "checksum": stored["checksum"]}
        session.add(
            AuditLog(
                event_type=c.AUDIT_BRIEF_EXPORTED,
                actor_id=actor.login,
                subject_type="brief",
                subject_id=str(brief.id),
                detail={"variants": [c.EXPORT_STAFF, c.EXPORT_PUBLIC], "formats": ["md", "html"], "items": len(sections)},
                created_by=actor.login,
            )
        )
        session.commit()
        event(c.AUDIT_BRIEF_EXPORTED, actor_id=actor.login, subject_type="brief", subject_id=str(brief.id), detail={"items": len(sections)})
        return {"brief_id": str(brief.id), "status": brief.status, "items": len(sections), "exports": exports}

    def run_maintenance(self, session: Session) -> dict:
        from .pipeline import expire_items

        expired = expire_items(session, self.clock.now())
        touched = remove_from_unpublished_drafts(session, expired["expired"], "scheduler")
        session.commit()
        return {"expired": len(expired["expired"]), "removed_from_drafts": len(expired["removed_from_drafts"]) + len(touched)}
