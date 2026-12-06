"""Turn a fetched page into a reviewable item, or discard it with a reason."""

from __future__ import annotations

import datetime as dt
import html
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import constants as c
from ..logging_setup import event
from ..models import AuditLog, FetchAttempt, Item, SourceSite
from .crawler import Crawler
from .stubs import StubClients

TITLE_RE = re.compile(r"<title>(.*?)</title>", re.IGNORECASE | re.DOTALL)
ORIGIN_RES = (
    re.compile(r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"', re.IGNORECASE),
    re.compile(r'<meta[^>]+name="origin"[^>]+content="([^"]+)"', re.IGNORECASE),
    re.compile(r'<a[^>]+class="origin-link"[^>]+href="([^"]+)"', re.IGNORECASE),
)
BODY_RE = re.compile(r"<article[^>]*>(.*?)</article>", re.IGNORECASE | re.DOTALL)
TAG_RE = re.compile(r"<[^>]+>")
EXPIRY_DAYS = 14


def parse_page(markup: str) -> dict:
    title_match = TITLE_RE.search(markup)
    title = html.unescape(title_match.group(1)).strip() if title_match else ""
    origin = ""
    for pattern in ORIGIN_RES:
        match = pattern.search(markup)
        if match:
            origin = html.unescape(match.group(1)).strip()
            break
    body_match = BODY_RE.search(markup)
    body_html = body_match.group(1) if body_match else markup
    body = TAG_RE.sub(" ", body_html)
    body = re.sub(r"\s+", " ", html.unescape(body)).strip()
    return {"title": title, "origin_url": origin, "body": body}


class Pipeline:
    def __init__(self, crawler: Crawler, clients: StubClients, clock) -> None:
        self.crawler = crawler
        self.clients = clients
        self.clock = clock

    def run_source(self, session: Session, source: SourceSite, actor_id: str) -> dict:
        outcomes = []
        for path in source.crawl_paths:
            outcomes.append(self.run_path(session, source, path, actor_id))
        queued = [o for o in outcomes if o["status"] == c.ITEM_PENDING_REVIEW]
        return {
            "source_id": str(source.id),
            "paths": len(source.crawl_paths),
            "queued": len(queued),
            "attempts": outcomes,
        }

    def run_path(self, session: Session, source: SourceSite, path: str, actor_id: str) -> dict:
        url = source.base_url.rstrip("/") + path
        shown = self.crawler.display_url(url)
        allowed, policy = self.crawler.robots_allows(source.base_url, path)
        if not allowed:
            attempt = self._attempt(session, source, shown, c.ATTEMPT_BLOCKED_ROBOTS, None, "disallowed_by_robots", actor_id)
            event(
                c.AUDIT_ROBOTS_DISALLOWED,
                actor_id=actor_id,
                subject_type="source",
                subject_id=str(source.id),
                detail={"url": shown, "path": path, "policy": "robots.txt", "attempt_id": str(attempt.id)},
            )
            self._audit(
                session,
                c.AUDIT_ROBOTS_DISALLOWED,
                actor_id,
                "source",
                str(source.id),
                {"url": shown, "path": path, "policy": "robots.txt", "attempt_id": str(attempt.id)},
            )
            session.commit()
            return {"path": path, "url": shown, "status": c.ATTEMPT_BLOCKED_ROBOTS, "http_status": None}

        result = self.crawler.fetch(url)
        rows = self._record_hops(session, source, result, actor_id)
        attempt = rows[-1]
        if not result.ok:
            blocked_shown = self.crawler.display_url(result.blocked_url) if result.blocked_url else ""
            if result.status == c.ATTEMPT_BLOCKED_SSRF:
                event(
                    c.AUDIT_SSRF_BLOCKED,
                    actor_id=actor_id,
                    subject_type="source",
                    subject_id=str(source.id),
                    detail={
                        "blocked_url": blocked_shown,
                        "reason": result.reason,
                        "policy": "outbound-allowlist",
                        "hops": [self.crawler.display_url(h) for h in result.hops],
                        "attempt_id": str(attempt.id),
                    },
                )
                self._audit(
                    session,
                    c.AUDIT_SSRF_BLOCKED,
                    actor_id,
                    "source",
                    str(source.id),
                    {
                        "blocked_url": blocked_shown,
                        "reason": result.reason,
                        "policy": "outbound-allowlist",
                        "attempt_id": str(attempt.id),
                    },
                )
                session.commit()
            return {
                "path": path,
                "url": shown,
                "status": result.status,
                "http_status": result.http_status,
                "reason": result.reason,
                "blocked_url": blocked_shown,
                "attempt_id": str(attempt.id),
            }

        parsed = parse_page(result.body)
        if not parsed["origin_url"]:
            attempt.status = c.ATTEMPT_DISCARDED_NO_ORIGIN
            attempt.reason = "no_origin_url"
            session.add(attempt)
            event(
                c.AUDIT_ITEM_DISCARDED,
                actor_id=actor_id,
                subject_type="source",
                subject_id=str(source.id),
                detail={"url": shown, "reason": "no_origin_url", "attempt_id": str(attempt.id)},
            )
            self._audit(
                session,
                c.AUDIT_ITEM_DISCARDED,
                actor_id,
                "source",
                str(source.id),
                {"url": shown, "reason": "no_origin_url", "attempt_id": str(attempt.id)},
            )
            session.commit()
            return {"path": path, "url": shown, "status": c.ATTEMPT_DISCARDED_NO_ORIGIN, "http_status": result.http_status}

        item = Item(
            source_id=source.id,
            url=shown,
            title=parsed["title"] or "untitled",
            origin_url=parsed["origin_url"],
            status=c.ITEM_PENDING_REVIEW,
            created_by=actor_id,
            expires_at=self.clock.now() + dt.timedelta(days=EXPIRY_DAYS),
        )
        session.add(item)
        session.flush()
        summary = self.clients.summarise(item.title, parsed["body"][:2000], str(item.id))
        item.summary = summary.get("summary", "")
        item.tags = summary.get("tags", [])
        item.cost_cents = int(summary.get("cost_cents", 0))
        attempt.detail = {**(attempt.detail or {}), "item_id": str(item.id)}
        session.add(attempt)
        self._audit(session, c.AUDIT_ITEM_QUEUED, actor_id, "item", str(item.id), {"url": shown, "source_id": str(source.id)})
        session.commit()
        return {
            "path": path,
            "url": shown,
            "status": c.ITEM_PENDING_REVIEW,
            "http_status": result.http_status,
            "item_id": str(item.id),
            "attempt_id": str(attempt.id),
        }

    def _record_hops(self, session, source, result, actor_id) -> list[FetchAttempt]:
        """One attempt row per hop: the chain is evidence, not just its verdict.

        A hop that answered with a redirect keeps that redirect code and moves
        the chain on; the hop that carries the verdict keeps the verdict; a hop
        refused before it was requested keeps no status at all, because nothing
        was ever sent to it.
        """
        hops = result.hops or [result.final_url]
        statuses = list(result.statuses)
        shown = [self.crawler.display_url(hop) for hop in hops]
        rows: list[FetchAttempt] = []
        for index, hop in enumerate(hops):
            last = index == len(hops) - 1
            if last:
                status = result.status
                http_status = result.http_status
                reason = result.reason
            else:
                status = c.ATTEMPT_REDIRECT
                http_status = statuses[index] if index < len(statuses) else None
                reason = "redirect"
            rows.append(
                self._attempt(
                    session,
                    source,
                    self.crawler.display_url(hop),
                    status,
                    http_status,
                    reason,
                    actor_id,
                    detail={"hop": index, "hops": shown},
                )
            )
        return rows

    def _attempt(self, session, source, url, status, http_status, reason, actor_id, detail=None) -> FetchAttempt:
        attempt = FetchAttempt(
            source_id=source.id,
            url=url,
            status=status,
            http_status=http_status,
            reason=reason,
            target=url,
            detail=detail or {},
            created_by=actor_id,
        )
        session.add(attempt)
        session.commit()
        return attempt

    def _audit(self, session, event_type, actor_id, subject_type, subject_id, detail) -> None:
        session.add(
            AuditLog(
                event_type=event_type,
                actor_id=actor_id,
                subject_type=subject_type,
                subject_id=subject_id,
                detail=detail,
                created_by=actor_id,
            )
        )


def expire_items(session: Session, now: dt.datetime, actor_id: str = "system") -> dict:
    """Items past their expiry leave the published set and every unpublished draft."""
    stale = session.execute(
        select(Item).where(Item.status != c.ITEM_EXPIRED_OFFLINE).where(Item.expires_at.is_not(None)).where(Item.expires_at < now)
    ).scalars().all()
    expired_ids = []
    for item in stale:
        item.status = c.ITEM_EXPIRED_OFFLINE
        item.deleted_at = now
        expired_ids.append(str(item.id))
        event(
            c.AUDIT_ITEM_EXPIRED,
            actor_id=actor_id,
            subject_type="item",
            subject_id=str(item.id),
            detail={"expires_at": item.expires_at.isoformat(), "status": c.ITEM_EXPIRED_OFFLINE},
        )
        session.add(
            AuditLog(
                event_type=c.AUDIT_ITEM_EXPIRED,
                actor_id=actor_id,
                subject_type="item",
                subject_id=str(item.id),
                detail={"expires_at": item.expires_at.isoformat(), "status": c.ITEM_EXPIRED_OFFLINE},
                created_by=actor_id,
            )
        )
    removed = remove_from_unpublished_drafts(session, expired_ids, actor_id)
    session.commit()
    return {"expired": expired_ids, "removed_from_drafts": removed}


def remove_from_unpublished_drafts(session: Session, item_ids: list[str], actor_id: str) -> list[str]:
    from ..models import Brief, BriefItem

    if not item_ids:
        return []
    briefs = session.execute(
        select(Brief).where(Brief.status.in_([c.BRIEF_DRAFT, c.BRIEF_PENDING_APPROVAL]))
    ).scalars().all()
    touched = []
    for brief in briefs:
        rows = session.execute(select(BriefItem).where(BriefItem.brief_id == brief.id)).scalars().all()
        for row in rows:
            if str(row.item_id) in item_ids and row.deleted_at is None:
                row.deleted_at = brief.updated_at
                touched.append(f"{brief.id}:{row.item_id}")
                session.add(
                    AuditLog(
                        event_type="brief_item_removed_expired",
                        actor_id=actor_id,
                        subject_type="brief",
                        subject_id=str(brief.id),
                        detail={"item_id": str(row.item_id)},
                        created_by=actor_id,
                    )
                )
    return touched