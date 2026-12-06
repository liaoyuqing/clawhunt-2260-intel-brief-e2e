"""Robots check, SSRF check and redirect chasing with per-hop validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from .. import constants as c
from ..security import robots as robots_mod
from ..security.ssrf import SsrfGuard
from .stubs import StubClients

MAX_REDIRECTS = 3


@dataclass
class FetchResult:
    ok: bool
    status: str
    http_status: int | None = None
    reason: str = ""
    body: str = ""
    final_url: str = ""
    blocked_url: str = ""
    robots_raw: str = ""
    hops: list[str] = field(default_factory=list)
    statuses: list[int | None] = field(default_factory=list)


class Crawler:
    """Fetches through the stub site; never trusts a redirect target blindly."""

    def __init__(self, guard: SsrfGuard, clients: StubClients, user_agent: str = "intelbot") -> None:
        self.guard = guard
        self.clients = clients
        self.user_agent = user_agent

    @staticmethod
    def display_url(url: str) -> str:
        """Host-only rendering for logs and rows: no port and no authority details."""
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.hostname or ''}{parts.path or '/'}"

    def robots_for(self, base_url: str) -> robots_mod.RobotsPolicy:
        target = urljoin(base_url.rstrip("/") + "/", "robots.txt")
        decision = self.guard.check(target)
        if not decision.allowed:
            return robots_mod.allow_all()
        response = self.clients.fetch_raw(target)
        if response.status_code != 200:
            return robots_mod.allow_all()
        return robots_mod.parse(response.text, self.user_agent)

    def robots_allows(self, base_url: str, path: str) -> tuple[bool, robots_mod.RobotsPolicy]:
        policy = self.robots_for(base_url)
        return policy.allows(path), policy

    def fetch(self, url: str) -> FetchResult:
        """Follow redirects, validating every hop before it is requested.

        The returned `hops` and `statuses` lists keep the whole chain so a
        caller can record one attempt row per hop; the last hop carries the
        verdict, and a hop that was refused before it was requested carries no
        status at all.
        """
        decision = self.guard.check(url)
        if not decision.allowed:
            return FetchResult(
                ok=False,
                status=c.ATTEMPT_BLOCKED_SSRF,
                reason=decision.reason,
                blocked_url=url,
                hops=[url],
                statuses=[],
            )
        hops = [url]
        statuses: list[int | None] = []
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            response = self.clients.fetch_raw(current)
            statuses.append(response.status_code)
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("location", "")
                if not location:
                    return FetchResult(
                        False,
                        c.ATTEMPT_ERROR,
                        response.status_code,
                        "redirect_without_location",
                        hops=hops,
                        statuses=statuses,
                    )
                target = urljoin(current, location)
                hop_decision = self.guard.check(target)
                hops.append(target)
                if not hop_decision.allowed:
                    # The refused hop is in the chain but was never requested, so
                    # its row keeps http_status empty: no response came back.
                    return FetchResult(
                        ok=False,
                        status=c.ATTEMPT_BLOCKED_SSRF,
                        http_status=None,
                        reason=hop_decision.reason,
                        blocked_url=target,
                        hops=hops,
                        statuses=statuses,
                    )
                current = target
                continue
            if response.status_code >= 400:
                return FetchResult(
                    False,
                    c.ATTEMPT_ERROR,
                    response.status_code,
                    "http_error",
                    hops=hops,
                    statuses=statuses,
                    final_url=current,
                )
            return FetchResult(
                True, c.ATTEMPT_OK, response.status_code, "", response.text, current, hops=hops, statuses=statuses
            )
        return FetchResult(
            False, c.ATTEMPT_ERROR, None, "too_many_redirects", hops=hops, statuses=statuses, final_url=current
        )
