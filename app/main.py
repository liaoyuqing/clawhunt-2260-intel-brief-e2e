"""FastAPI application factory: controllers, auth, request audit and UI pages."""

from __future__ import annotations

import datetime as dt
import os
import secrets
import time
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import constants as c
from .clock import Clock
from .db import Database
from .logging_setup import configure as configure_logging
from .logging_setup import event, new_request_id, read_events
from .models import AuditLog, Base, Brief, BriefExport, BriefItem, FetchAttempt, Item, Reminder, SourceSite, User
from .security.ssrf import SsrfGuard
from .services.crawler import Crawler
from .services.pipeline import Pipeline
from .cache import JobLock
from .services.storage import build_storage
from .services.stubs import StubClients, parse_aliases
from .services.workflow import Workflow, WorkflowError
from .settings import Settings

APP_ROOT = Path(__file__).resolve().parent


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = (settings or Settings.from_env()).validate()
    configure_logging(settings.log_dir)

    database = Database(settings.database_url)
    # The schema belongs to the migration. The orchestrated run applies
    # `alembic upgrade head` in the schema stage before the suite starts, so the
    # application must not create tables behind it; the suite itself migrates the
    # per-session schema it runs against. APP_CREATE_ALL exists only for the
    # single-command local path (see README section 5) and is never set by the
    # compose stack or by CI, which keeps alembic the only writer of DDL there.
    if os.environ.get("APP_CREATE_ALL") == "1":
        Base.metadata.create_all(database.engine)

    clock = Clock()
    clients = StubClients(
        settings.source_site_base_url,
        settings.model_gateway_base_url,
        settings.crm_base_url,
        settings.notifier_base_url,
        settings.http_timeout_seconds,
        parse_aliases(os.environ.get("STUB_HOST_ALIASES", "")),
    )
    locks = JobLock(settings.redis_url, settings.redis_key_prefix)
    storage = build_storage(settings)
    guard = SsrfGuard(settings.ssrf_allow_hosts, settings.ssrf_deny_hosts)
    crawler = Crawler(guard, clients)
    pipeline = Pipeline(crawler, clients, clock)
    workflow = Workflow(clients, clock, storage)

    app = FastAPI(title="Member-space intel brief platform", version="1.0.0")
    app.state.settings = settings
    app.state.db = database
    app.state.clock = clock
    app.state.clients = clients
    app.state.storage = storage
    app.state.pipeline = pipeline
    app.state.workflow = workflow
    app.state.crawler = crawler
    app.state.guard = guard
    app.state.locks = locks

    templates = Jinja2Templates(directory=str(APP_ROOT / "templates"))
    app.mount("/static", StaticFiles(directory=str(APP_ROOT / "static")), name="static")

    def db_session() -> Session:
        session = database.session()
        try:
            yield session
        finally:
            session.close()

    # ---------- auth ----------
    def current_user(
        x_actor: str | None = Header(default=None),
        x_actor_token: str | None = Header(default=None),
        session: Session = Depends(db_session),
    ) -> User:
        if not x_actor:
            raise HTTPException(status_code=401, detail={"code": "unauthenticated", "message": "X-Actor header is required"})
        # Header pair is a test double for a real session: the shared token is not a
        # credential, it only stops an unrelated local process from claiming a role.
        # It fails closed: an unconfigured token refuses service instead of opening
        # the door, so leaving the variable empty can never turn the check off.
        if not settings.actor_token:
            raise HTTPException(status_code=503, detail={"code": "actor_token_unconfigured", "message": "the suite token must be configured before the app serves requests"})
        if not secrets.compare_digest(x_actor_token or "", settings.actor_token):
            raise HTTPException(status_code=401, detail={"code": "actor_token_required", "message": "the suite token is required alongside X-Actor"})
        user = session.execute(select(User).where(User.login == x_actor)).scalars().first()
        if user is None or user.deleted_at is not None:
            raise HTTPException(status_code=401, detail={"code": "unknown_actor", "message": "actor is not provisioned"})
        return user

    def require_roles(*roles: str):
        def dependency(user: User = Depends(current_user)) -> User:
            if user.role not in roles and user.role != c.ROLE_ADMIN:
                raise HTTPException(status_code=403, detail={"code": "role_forbidden", "message": f"role {user.role} may not perform this action"})
            return user

        return dependency

    def require_suite_token(x_actor_token: str | None = Header(default=None)) -> None:
        """Bootstrap guard: proves the caller holds the run token, no actor row needed.

        Seeding runs before any user exists, so it cannot demand a role; it still
        refuses to serve without the token, and still fails closed when the token
        is unconfigured.
        """
        if not settings.actor_token:
            raise HTTPException(status_code=503, detail={"code": "actor_token_unconfigured", "message": "the suite token must be configured before the app serves requests"})
        if not secrets.compare_digest(x_actor_token or "", settings.actor_token):
            raise HTTPException(status_code=401, detail={"code": "actor_token_required", "message": "the suite token is required for this surface"})

    def actor_from_form(form, default: str | None = None) -> str:
        """Resolve the acting login for an HTML form, gated by the suite token."""
        supplied = str(form.get("actor_token") or "")
        if not settings.actor_token:
            raise HTTPException(status_code=503, detail={"code": "actor_token_unconfigured", "message": "the suite token must be configured before the app serves requests"})
        if not secrets.compare_digest(supplied, settings.actor_token):
            raise HTTPException(status_code=403, detail={"code": "actor_token_required", "message": "the form must carry the suite token"})
        return str(form.get("actor_id") or default or settings.ui_staff_id)

    # ---------- request audit ----------
    @app.middleware("http")
    async def audit_requests(request: Request, call_next):
        request_id = new_request_id()
        started = time.perf_counter()
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        if not request.url.path.startswith("/static"):
            event(
                "http_request",
                request_id=request_id,
                actor_id=request.headers.get("x-actor", ""),
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                duration_ms=duration_ms,
            )
        response.headers["X-Request-Id"] = request_id
        return response

    @app.exception_handler(WorkflowError)
    async def workflow_error_handler(request: Request, exc: WorkflowError):
        event(
            "workflow_error",
            level=40,
            actor_id=request.headers.get("x-actor", ""),
            path=request.url.path,
            status_code=exc.status_code,
            reason=exc.code,
            detail={"message": exc.message},
        )
        return JSONResponse(status_code=exc.status_code, content={"detail": {"code": exc.code, "message": exc.message}})

    # ---------- health ----------
    @app.get("/healthz")
    def healthz():
        return {
            "status": "ok",
            "service": "intel-brief",
            "version": app.version,
            "redis": locks.ping(),
            "db": "ok",
        }

    @app.get("/api/v1/meta")
    def meta():
        return {
            "settings": settings.redacted(),
            "clock": clock.now().isoformat(),
            "roles": [c.ROLE_STAFF, c.ROLE_SUPERVISOR, c.ROLE_MANAGER],
        }

    # ---------- seed ----------
    @app.post("/api/v1/admin/seed", status_code=201)
    def seed(_: None = Depends(require_suite_token), session: Session = Depends(db_session)):
        if not settings.allow_admin_seed:
            raise HTTPException(status_code=403, detail={"code": "seed_disabled", "message": "seeding is disabled"})
        people = [
            ("staff.lin", "Lin Staffer", c.ROLE_STAFF, "Example Holdings"),
            ("supervisor.zhou", "Zhou Supervisor", c.ROLE_SUPERVISOR, "Example Holdings"),
            ("manager.wu", "Wu Account Manager", c.ROLE_MANAGER, "Example Holdings"),
            ("manager.he", "He Account Manager", c.ROLE_MANAGER, "Example Industrial Group"),
        ]
        created = []
        for login, name, role, org in people:
            existing = session.execute(select(User).where(User.login == login)).scalars().first()
            if existing is None:
                session.add(User(login=login, display_name=name, role=role, member_org=org, created_by="bootstrap"))
                created.append(login)
        session.commit()
        return {"created": created, "total": len(people)}

    # ---------- time control ----------
    @app.get("/api/v1/admin/clock")
    def read_clock(_: None = Depends(require_suite_token)):
        return {"now": clock.now().isoformat(), "today": clock.today().isoformat()}

    @app.post("/api/v1/admin/clock")
    def set_clock(payload: dict, user: User = Depends(require_roles(c.ROLE_STAFF, c.ROLE_SUPERVISOR))):
        if "now" in payload:
            value = clock.set(dt.datetime.fromisoformat(payload["now"]))
        else:
            value = clock.advance(
                days=int(payload.get("advance_days", payload.get("days", 0))),
                hours=int(payload.get("advance_hours", payload.get("hours", 0))),
                minutes=int(payload.get("advance_minutes", payload.get("minutes", 0))),
            )
        event("clock_advanced", actor_id=user.login, detail={"now": value.isoformat()})
        return {"now": value.isoformat(), "today": clock.today().isoformat()}

    # ---------- sources ----------
    @app.post("/api/v1/sources", status_code=201)
    def create_source(payload: dict, user: User = Depends(require_roles(c.ROLE_STAFF, c.ROLE_SUPERVISOR)), session: Session = Depends(db_session)):
        name = (payload.get("name") or "").strip()
        base_url = (payload.get("base_url") or "").strip().rstrip("/")
        paths = payload.get("crawl_paths") or ["/"]
        if not name or not base_url:
            raise HTTPException(status_code=422, detail={"code": "invalid_source", "message": "name and base_url are required"})
        decision = guard.check(base_url + "/")
        if not decision.allowed:
            event(
                c.AUDIT_SSRF_BLOCKED,
                actor_id=user.login,
                subject_type="source",
                subject_id="",
                detail={"blocked_url": base_url, "reason": decision.reason, "policy": "outbound-allowlist", "phase": "source_create"},
            )
            raise HTTPException(status_code=400, detail={"code": "unsafe_source_url", "reason": decision.reason, "message": decision.message})
        source = SourceSite(
            name=name,
            base_url=base_url,
            crawl_paths=paths,
            created_by=user.login,
        )
        session.add(source)
        session.flush()
        session.add(
            AuditLog(
                event_type=c.AUDIT_SOURCE_CREATED,
                actor_id=user.login,
                subject_type="source",
                subject_id=str(source.id),
                detail={"name": name, "base_url": base_url, "paths": paths},
                created_by=user.login,
            )
        )
        session.commit()
        event(c.AUDIT_SOURCE_CREATED, actor_id=user.login, subject_type="source", subject_id=str(source.id), detail={"base_url": base_url})
        return _source_json(source)

    @app.get("/api/v1/sources")
    def list_sources(session: Session = Depends(db_session)):
        rows = session.execute(select(SourceSite).where(SourceSite.deleted_at.is_(None))).scalars().all()
        return {"items": [_source_json(row) for row in rows], "total": len(rows)}

    @app.get("/api/v1/sources/{source_id}")
    def get_source(source_id: str, session: Session = Depends(db_session)):
        source = session.get(SourceSite, uuid.UUID(source_id))
        if source is None:
            raise HTTPException(status_code=404, detail={"code": "source_not_found"})
        return _source_json(source)

    @app.post("/api/v1/sources/{source_id}/test-crawl")
    def test_crawl(source_id: str, user: User = Depends(require_roles(c.ROLE_STAFF, c.ROLE_SUPERVISOR)), session: Session = Depends(db_session)):
        source = session.get(SourceSite, uuid.UUID(source_id))
        if source is None:
            raise HTTPException(status_code=404, detail={"code": "source_not_found"})
        path = source.crawl_paths[0] if source.crawl_paths else "/"
        allowed, _ = crawler.robots_allows(source.base_url, path)
        url = source.base_url.rstrip("/") + path
        if not allowed:
            event(
                c.AUDIT_ROBOTS_DISALLOWED,
                actor_id=user.login,
                subject_type="source",
                subject_id=str(source.id),
                detail={"url": crawler.display_url(url), "path": path, "policy": "robots.txt", "phase": "test_crawl"},
            )
            session.add(
                AuditLog(
                    event_type=c.AUDIT_ROBOTS_DISALLOWED,
                    actor_id=user.login,
                    subject_type="source",
                    subject_id=str(source.id),
                    detail={"url": crawler.display_url(url), "path": path, "policy": "robots.txt", "phase": "test_crawl"},
                    created_by=user.login,
                )
            )
            session.commit()
            return {"source_id": str(source.id), "path": path, "allowed": False, "status": c.ATTEMPT_BLOCKED_ROBOTS, "http_status": None}
        result = crawler.fetch(url)
        event(
            c.AUDIT_TEST_CRAWL,
            actor_id=user.login,
            subject_type="source",
            subject_id=str(source.id),
            detail={"url": url, "status": result.status, "http_status": result.http_status},
        )
        return {
            "source_id": str(source.id),
            "path": path,
            "allowed": True,
            "status": result.status,
            "http_status": result.http_status,
            "final_url": result.final_url,
            "bytes": len(result.body),
        }

    # ---------- scheduling ----------
    @app.post("/api/v1/jobs/crawl")
    def run_crawl_job(user: User = Depends(require_roles(c.ROLE_STAFF, c.ROLE_SUPERVISOR)), session: Session = Depends(db_session)):
        with locks.hold(f"crawl:{settings.redis_key_prefix}") as acquired:
            if not acquired:
                return JSONResponse(status_code=409, content={"detail": {"code": "crawl_already_running"}})
            sources = session.execute(
                select(SourceSite).where(SourceSite.active.is_(True)).where(SourceSite.deleted_at.is_(None))
            ).scalars().all()
            report = [pipeline.run_source(session, source, user.login) for source in sources]
        return {"ran_at": clock.now().isoformat(), "sources": len(report), "report": report}

    @app.post("/api/v1/jobs/reminders")
    def run_reminder_job(session: Session = Depends(db_session)):
        managers = session.execute(select(User).where(User.role == c.ROLE_MANAGER)).scalars().all()
        with locks.hold(f"reminders:{clock.today().isoformat()}") as acquired:
            if not acquired:
                return JSONResponse(status_code=409, content={"detail": {"code": "reminder_job_already_running"}})
            results = [workflow.daily_reminder(session, manager) for manager in managers]
        return {"ran_at": clock.now().isoformat(), "managers": len(results), "results": results}

    @app.post("/api/v1/jobs/weekly-brief")
    def run_weekly_brief_job(session: Session = Depends(db_session)):
        admin = session.execute(select(User).where(User.role == c.ROLE_SUPERVISOR)).scalars().first()
        actor = admin or User(login="scheduler")
        return workflow.draft_weekly_brief(session, actor)

    @app.post("/api/v1/jobs/maintenance")
    def run_maintenance_job(session: Session = Depends(db_session)):
        return workflow.run_maintenance(session)

    # ---------- items ----------
    @app.get("/api/v1/items")
    def list_items(status: str | None = None, session: Session = Depends(db_session)):
        query = select(Item)
        if status:
            query = query.where(Item.status == status)
        rows = session.execute(query.order_by(Item.created_at)).scalars().all()
        return {"items": [_item_json(row) for row in rows], "total": len(rows)}

    @app.get("/api/v1/items/{item_id}")
    def get_item(item_id: str, session: Session = Depends(db_session)):
        item = session.get(Item, uuid.UUID(item_id))
        if item is None:
            raise HTTPException(status_code=404, detail={"code": "item_not_found"})
        return _item_json(item)

    @app.post("/api/v1/items/{item_id}/review")
    def review_item(item_id: str, payload: dict, user: User = Depends(require_roles(c.ROLE_STAFF, c.ROLE_SUPERVISOR)), session: Session = Depends(db_session)):
        return workflow.submit_review(session, uuid.UUID(item_id), user, payload.get("decision", c.REVIEW_APPROVE), payload.get("note", ""))

    @app.post("/api/v1/items/{item_id}/approve")
    def approve_item(item_id: str, user: User = Depends(require_roles(c.ROLE_SUPERVISOR)), session: Session = Depends(db_session)):
        return workflow.approve_item(session, uuid.UUID(item_id), user)

    # ---------- briefs ----------
    @app.get("/api/v1/briefs")
    def list_briefs(session: Session = Depends(db_session)):
        rows = session.execute(select(Brief).order_by(Brief.week_start.desc())).scalars().all()
        return {"items": [_brief_json(row) for row in rows], "total": len(rows)}

    @app.get("/api/v1/briefs/{brief_id}")
    def get_brief(brief_id: str, session: Session = Depends(db_session)):
        brief = session.get(Brief, uuid.UUID(brief_id))
        if brief is None:
            raise HTTPException(status_code=404, detail={"code": "brief_not_found"})
        rows = session.execute(select(BriefItem).where(BriefItem.brief_id == brief.id).where(BriefItem.deleted_at.is_(None))).scalars().all()
        payload = _brief_json(brief)
        payload["items"] = [{"item_id": str(row.item_id), "section": row.section, "snapshot": row.snapshot} for row in rows]
        return payload

    @app.post("/api/v1/briefs/{brief_id}/submit")
    def submit_brief(brief_id: str, user: User = Depends(require_roles(c.ROLE_STAFF, c.ROLE_SUPERVISOR)), session: Session = Depends(db_session)):
        return workflow.submit_brief(session, uuid.UUID(brief_id), user)

    @app.post("/api/v1/briefs/{brief_id}/approve")
    def approve_brief(brief_id: str, user: User = Depends(require_roles(c.ROLE_SUPERVISOR)), session: Session = Depends(db_session)):
        return workflow.approve_brief(session, uuid.UUID(brief_id), user)

    @app.post("/api/v1/briefs/{brief_id}/export")
    def export_brief(brief_id: str, user: User = Depends(require_roles(c.ROLE_STAFF, c.ROLE_SUPERVISOR)), session: Session = Depends(db_session)):
        return workflow.export_brief(session, uuid.UUID(brief_id), user)

    @app.get("/api/v1/briefs/{brief_id}/exports")
    def list_exports(brief_id: str, session: Session = Depends(db_session)):
        rows = session.execute(select(BriefExport).where(BriefExport.brief_id == uuid.UUID(brief_id))).scalars().all()
        return {
            "items": [
                {"variant": row.variant, "storage_key": row.storage_key, "size_bytes": row.size_bytes, "checksum": row.checksum}
                for row in rows
            ],
            "total": len(rows),
        }

    @app.get("/api/v1/briefs/{brief_id}/exports/{variant}.{fmt}", response_class=PlainTextResponse)
    def read_export(brief_id: str, variant: str, fmt: str, session: Session = Depends(db_session)):
        rows = session.execute(
            select(BriefExport).where(BriefExport.brief_id == uuid.UUID(brief_id)).where(BriefExport.variant == variant)
        ).scalars().all()
        match = next((row for row in rows if row.storage_key.endswith(f"{variant}.{fmt}")), None)
        if match is None:
            raise HTTPException(status_code=404, detail={"code": "export_not_found"})
        payload = storage.read(match.storage_key)
        media = "text/markdown; charset=utf-8" if fmt == "md" else "text/html; charset=utf-8"
        return PlainTextResponse(content=payload.decode("utf-8"), media_type=media)

    # ---------- evidence helpers ----------
    @app.get("/api/v1/audit")
    def list_audit(event: str | None = None, session: Session = Depends(db_session)):
        query = select(AuditLog).where(AuditLog.deleted_at.is_(None))
        if event:
            query = query.where(AuditLog.event_type == event)
        rows = session.execute(query.order_by(AuditLog.created_at)).scalars().all()
        return {
            "items": [
                {
                    "event": row.event_type,
                    "actor_id": row.actor_id,
                    "subject_type": row.subject_type,
                    "subject_id": row.subject_id,
                    "detail": row.detail,
                    "created_at": row.created_at.isoformat(),
                }
                for row in rows
            ],
            "total": len(rows),
        }

    @app.get("/api/v1/attempts")
    def list_attempts(session: Session = Depends(db_session)):
        rows = session.execute(select(FetchAttempt).order_by(FetchAttempt.created_at)).scalars().all()
        return {
            "items": [
                {
                    "id": str(row.id),
                    "source_id": str(row.source_id),
                    "url": row.url,
                    "status": row.status,
                    "http_status": row.http_status,
                    "reason": row.reason,
                    "detail": row.detail,
                }
                for row in rows
            ],
            "total": len(rows),
        }

    @app.get("/api/v1/logs/events")
    def read_log_events(limit: int = 200, name: str | None = None):
        rows = read_events(settings.log_dir) if settings.log_dir else []
        if name:
            rows = [row for row in rows if row.get("event") == name]
        return {"items": rows[-limit:], "total": len(rows)}

    # ---------- pages ----------
    @app.get("/", response_class=HTMLResponse)
    def page_home(request: Request, session: Session = Depends(db_session)):
        sources = session.execute(select(SourceSite)).scalars().all()
        items = session.execute(select(Item).order_by(Item.created_at)).scalars().all()
        briefs = session.execute(select(Brief).order_by(Brief.created_at.desc())).scalars().all()
        return templates.TemplateResponse(
            request,
            "home.html.j2",
            {"sources": sources, "items": items, "briefs": briefs, "clock": clock.now()},
        )

    @app.get("/ui/sources/new", response_class=HTMLResponse)
    def page_source_new(request: Request):
        return templates.TemplateResponse(
            request, "source_new.html.j2", {"staff_id": settings.ui_staff_id, "actor_token": settings.actor_token}
        )

    @app.post("/ui/sources/new", response_class=HTMLResponse)
    async def page_source_create(request: Request, session: Session = Depends(db_session)):
        form = await request.form()
        actor = actor_from_form(form)
        user = session.execute(select(User).where(User.login == actor)).scalars().first()
        if user is None:
            return templates.TemplateResponse(request, "source_new.html.j2", {"staff_id": settings.ui_staff_id, "error": "actor not provisioned"}, status_code=400)
        name = str(form.get("name") or "").strip()
        base_url = str(form.get("base_url") or "").strip().rstrip("/")
        paths = [p.strip() for p in str(form.get("crawl_paths") or "/").split(",") if p.strip()]
        decision = guard.check(base_url + "/")
        if not decision.allowed:
            event(c.AUDIT_SSRF_BLOCKED, actor_id=user.login, subject_type="source", subject_id="", detail={"blocked_url": base_url, "reason": decision.reason, "phase": "ui"})
            return templates.TemplateResponse(request, "source_new.html.j2", {"staff_id": settings.ui_staff_id, "error": decision.message}, status_code=400)
        source = SourceSite(name=name, base_url=base_url, crawl_paths=paths, created_by=user.login)
        session.add(source)
        session.commit()
        return templates.TemplateResponse(request, "source_created.html.j2", {"source": source, "actor_id": user.login})

    @app.get("/ui/review", response_class=HTMLResponse)
    def page_review(request: Request, session: Session = Depends(db_session), status: str = c.ITEM_PENDING_REVIEW):
        rows = session.execute(select(Item).where(Item.status == status).order_by(Item.created_at)).scalars().all()
        return templates.TemplateResponse(
            request,
            "review.html.j2",
            {"items": rows, "staff_id": settings.ui_staff_id, "status": status, "actor_token": settings.actor_token},
        )

    @app.post("/ui/review/{item_id}", response_class=HTMLResponse)
    async def page_review_submit(item_id: str, request: Request, session: Session = Depends(db_session)):
        form = await request.form()
        actor = actor_from_form(form)
        user = session.execute(select(User).where(User.login == actor)).scalars().first()
        item = session.get(Item, uuid.UUID(item_id))
        if user is None or item is None:
            raise HTTPException(status_code=400, detail={"code": "invalid_review_submission"})
        decision = str(form.get("decision") or c.REVIEW_APPROVE)
        note = str(form.get("note") or "")
        result = workflow.submit_review(session, item.id, user, decision, note)
        remaining = session.execute(select(Item).where(Item.status == c.ITEM_PENDING_REVIEW)).scalars().all()
        return templates.TemplateResponse(request, "review_submitted.html.j2", {"result": result, "item": item, "remaining": len(remaining), "actor_id": user.login})

    @app.get("/ui/briefs", response_class=HTMLResponse)
    def page_briefs(request: Request, session: Session = Depends(db_session)):
        briefs = session.execute(select(Brief).order_by(Brief.created_at.desc())).scalars().all()
        return templates.TemplateResponse(
            request,
            "briefs.html.j2",
            {"briefs": briefs, "supervisor_id": settings.ui_supervisor_id, "actor_token": settings.actor_token},
        )

    @app.post("/ui/briefs/{brief_id}/approve", response_class=HTMLResponse)
    async def page_brief_approve(brief_id: str, request: Request, session: Session = Depends(db_session)):
        form = await request.form()
        actor = actor_from_form(form, settings.ui_supervisor_id)
        user = session.execute(select(User).where(User.login == actor)).scalars().first()
        if user is None:
            raise HTTPException(status_code=400, detail={"code": "invalid_approver"})
        result = workflow.approve_brief(session, uuid.UUID(brief_id), user)
        brief = session.get(Brief, uuid.UUID(brief_id))
        return templates.TemplateResponse(request, "brief_approved.html.j2", {"result": result, "brief": brief, "actor_id": user.login})

    @app.get("/ui/briefs/{brief_id}", response_class=HTMLResponse)
    def page_brief_detail(brief_id: str, request: Request, session: Session = Depends(db_session)):
        brief = session.get(Brief, uuid.UUID(brief_id))
        if brief is None:
            raise HTTPException(status_code=404, detail={"code": "brief_not_found"})
        rows = session.execute(select(BriefItem).where(BriefItem.brief_id == brief.id)).scalars().all()
        items = [session.get(Item, row.item_id) for row in rows]
        return templates.TemplateResponse(
            request,
            "brief_detail.html.j2",
            {
                "brief": brief,
                "items": [i for i in items if i],
                "supervisor_id": settings.ui_supervisor_id,
                "actor_token": settings.actor_token,
            },
        )

    return app


def _source_json(source: SourceSite) -> dict:
    return {
        "id": str(source.id),
        "name": source.name,
        "base_url": source.base_url,
        "crawl_paths": source.crawl_paths,
        "active": source.active,
        "created_by": source.created_by,
        "created_at": source.created_at.isoformat(),
    }


def _item_json(item: Item) -> dict:
    return {
        "id": str(item.id),
        "source_id": str(item.source_id),
        "url": item.url,
        "title": item.title,
        "summary": item.summary,
        "origin_url": item.origin_url,
        "tags": item.tags,
        "status": item.status,
        "reviewer_id": item.reviewer_id,
        "approver_id": item.approver_id,
        "expires_at": item.expires_at.isoformat() if item.expires_at else None,
    }


def _brief_json(brief: Brief) -> dict:
    return {
        "id": str(brief.id),
        "title": brief.title,
        "week_start": brief.week_start.isoformat(),
        "status": brief.status,
        "approved_by": brief.approved_by,
        "approved_at": brief.approved_at.isoformat() if brief.approved_at else None,
    }


app = None


def get_app() -> FastAPI:
    global app
    if app is None:
        app = create_app()
    return app


def build() -> FastAPI:
    """Uvicorn factory entry point used by the container command."""
    return get_app()