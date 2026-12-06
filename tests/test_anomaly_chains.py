"""AC2: the four failure chains assert status code, log line and item state."""

from __future__ import annotations

from app.net import metadata_address
from tests.helpers import STAFF, SUPERVISOR


def test_robots_disallowed_path_is_never_fetched(api, stub_stack):
    source = api.create_source(
        "Fictional wire with a closed section",
        stub_stack["site"],
        ["/internal/handbook", "/news/regional-logistics-hub"],
    )

    probe = api.test_crawl(source["id"])
    assert probe["allowed"] is False
    assert probe["status"] == "blocked_robots"
    assert probe["http_status"] is None

    report = api.crawl()
    blocked = [row for row in api.attempts() if row["status"] == "blocked_robots"]
    assert len(blocked) == 1
    assert blocked[0]["reason"] == "disallowed_by_robots"
    assert blocked[0]["http_status"] is None
    assert blocked[0]["url"].endswith("/internal/handbook")

    logged = [row for row in api.log_events("robots_disallowed") if row["detail"]["path"] == "/internal/handbook"]
    assert logged, "robots_disallowed must be logged"
    assert logged[-1]["detail"]["policy"] == "robots.txt"
    assert logged[-1]["subject_type"] == "source"
    assert logged[-1]["subject_id"] == source["id"]

    queued = api.items()
    assert len(queued) == 1
    assert queued[0]["url"].endswith("/news/regional-logistics-hub")
    assert not any(row["url"].endswith("/internal/handbook") for row in queued)
    assert report["report"][0]["queued"] == 1


def test_redirect_into_internal_address_is_blocked_and_logged(api, stub_stack):
    source = api.create_source("Fictional redirect trap", stub_stack["site"], ["/redirect-internal"])
    api.crawl()

    attempts = api.attempts()
    assert len(attempts) == 2, attempts
    hops = sorted(attempts, key=lambda row: row["detail"]["hop"])
    assert [row["detail"]["hop"] for row in hops] == [0, 1]
    answered, refused = hops

    # The hop that answered kept its own redirect code and moved the chain on.
    assert answered["status"] == "redirect"
    assert answered["http_status"] == 302
    assert answered["url"].endswith("/redirect-internal")

    # The refused hop was never requested, so it carries no response at all.
    assert refused["status"] == "blocked_ssrf"
    assert refused["http_status"] is None
    assert "address" in refused["reason"] or refused["reason"] == "blocked_host_not_allowed"
    assert refused["url"] == f"http://{metadata_address()}/latest/meta-data/iam/security-credentials/"
    assert metadata_address() not in str(api.items())
    assert api.items() == []

    security_log = api.log_events("ssrf_blocked")
    assert security_log, "ssrf_blocked must be logged"
    entry = security_log[-1]
    assert entry["detail"]["policy"] == "outbound-allowlist"
    assert entry["detail"]["blocked_url"].startswith(f"http://{metadata_address()}")
    assert entry["detail"]["attempt_id"] == refused["id"]
    assert entry["subject_id"] == source["id"]

    audit = api.audit("ssrf_blocked")
    assert audit and audit[-1]["detail"]["reason"] == refused["reason"]


def test_page_without_origin_link_is_discarded(api, stub_stack):
    source = api.create_source("Fictional aggregator", stub_stack["site"], ["/news/no-origin-page"])
    api.crawl()

    attempts = api.attempts()
    assert len(attempts) == 1
    assert attempts[0]["status"] == "discarded_no_origin"
    assert attempts[0]["reason"] == "no_origin_url"
    assert attempts[0]["http_status"] == 200
    assert api.items() == []

    logged = api.log_events("item_discarded")
    assert logged and logged[-1]["detail"]["reason"] == "no_origin_url"
    assert logged[-1]["detail"]["url"].endswith("/news/no-origin-page")

    audit = api.audit("item_discarded")
    assert audit and audit[-1]["subject_id"] == source["id"]


def test_supervisor_cannot_approve_an_item_they_reviewed(api, stub_stack):
    api.create_source("Fictional wire for four eyes", stub_stack["site"], ["/news/cross-border-payments"])
    api.crawl()
    item = api.items("pending_review")[0]

    reviewed = api.review(item["id"], note="reviewed by the supervisor", actor=SUPERVISOR)
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["reviewer_id"] == SUPERVISOR

    denied = api.approve_item(item["id"], actor=SUPERVISOR)
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "self_approval_forbidden"

    still = api.get(f"/api/v1/items/{item['id']}").json()
    assert still["status"] == "reviewed"
    assert still["approver_id"] == ""

    logged = api.log_events("approval_denied_self")
    assert logged, "the refusal must be written to the audit log"
    assert logged[-1]["status_code"] == 403
    assert logged[-1]["actor_id"] == SUPERVISOR
    assert logged[-1]["subject_id"] == item["id"]

    audit = api.audit("approval_denied_self")
    assert audit and audit[-1]["detail"]["http_status"] == 403

    other = api.approve_item(item["id"], actor="supervisor.zhou")
    assert other.status_code == 403

    staff_attempt = api.approve_item(item["id"], actor=STAFF)
    assert staff_attempt.status_code == 403
    assert staff_attempt.json()["detail"]["code"] == "role_forbidden"