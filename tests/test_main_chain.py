"""AC1: the happy path runs from source creation to both export variants."""

from __future__ import annotations

import datetime as dt

from tests.helpers import MANAGER, STAFF, SUPERVISOR


def test_main_chain_creates_source_crawls_reviews_approves_and_exports(api, stub_stack):
    # 1) new source through the API
    source = api.create_source("Fictional industry wire", stub_stack["site"], ["/news/regional-logistics-hub", "/news/cross-border-payments"])
    assert source["id"]
    assert source["crawl_paths"] == ["/news/regional-logistics-hub", "/news/cross-border-payments"]

    # 2) test crawl before scheduling
    probe = api.test_crawl(source["id"])
    assert probe["allowed"] is True
    assert probe["http_status"] == 200
    assert probe["bytes"] > 0

    # 3) scheduled crawl puts items into the review queue
    report = api.crawl()
    assert report["sources"] == 1
    assert report["report"][0]["queued"] == 2
    pending = api.items("pending_review")
    assert len(pending) == 2
    assert all(row["origin_url"].startswith("https://") for row in pending)
    assert all(row["summary"] for row in pending)

    # 4) staff reviews each item, supervisor approves
    for row in pending:
        approved = api.review_and_approve(row["id"])
        assert approved["status"] == "approved"
        assert approved["approver_id"] == SUPERVISOR

    # 5) reminder for the account manager
    reminder = api.reminders()
    assert reminder["managers"] >= 2
    assert all(entry["items"] == 2 for entry in reminder["results"])
    assert all(entry["channel_ref"].startswith("ntf-") for entry in reminder["results"])
    second_run = api.reminders()
    assert all(entry["duplicate"] for entry in second_run["results"])

    # 6) weekly draft on Monday, approved by the supervisor
    clock = api.set_clock("2026-12-07T01:00:00+00:00")  # a Monday
    brief = api.weekly_brief()
    assert brief["status"] == "draft"
    assert brief["items"] == 2
    detail = api.brief_detail(brief["brief_id"])
    assert detail["status"] == "draft"
    assert len(detail["items"]) == 2
    approved = api.approve_brief(brief["brief_id"])
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert api.brief_detail(brief["brief_id"])["status"] == "approved"

    # 7) export both variants
    exported = api.export_brief(brief["brief_id"])
    assert exported["status"] == "published"
    assert set(exported["exports"]) == {"staff.md", "staff.html", "public.md", "public.html"}
    for name, meta in exported["exports"].items():
        assert meta["size"] > 0, name
        assert len(meta["checksum"]) == 64, name
    listing = api.get(f"/api/v1/briefs/{brief['brief_id']}/exports").json()
    assert listing["total"] == 4

    staff_md = api.get(f"/api/v1/briefs/{brief['brief_id']}/exports/staff.md")
    public_md = api.get(f"/api/v1/briefs/{brief['brief_id']}/exports/public.md")
    assert staff_md.status_code == 200 and public_md.status_code == 200
    assert "员工版" in staff_md.text and "对外版" in public_md.text
    assert "核对人" in staff_md.text
    assert "核对人" not in public_md.text
    assert public_md.text.count("https://") >= 2
    staff_html = api.get(f"/api/v1/briefs/{brief['brief_id']}/exports/staff.html")
    public_html = api.get(f"/api/v1/briefs/{brief['brief_id']}/exports/public.html")
    assert "员工版" in staff_html.text and "对外版" in public_html.text
    assert "核对人" not in public_html.text

    exported_event = api.audit("brief_exported")
    assert exported_event and exported_event[-1]["detail"]["variants"] == ["staff", "public"]


def test_export_requires_approval(api, stub_stack):
    source = api.create_source("Fictional wire two", stub_stack["site"], ["/news/cross-border-payments"])
    api.crawl()
    item = api.items("pending_review")[0]
    api.review_and_approve(item["id"])
    brief = api.weekly_brief()
    response = api.post(f"/api/v1/briefs/{brief['brief_id']}/export", actor=STAFF)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "brief_not_approved"


def test_a_source_with_no_fetchable_path_yields_no_items(api, stub_stack):
    """A source that brings nothing back must not look like a queued item."""
    source = api.create_source("Fictional wire with nothing allowed", stub_stack["site"], ["/internal/handbook"])
    assert source["id"]
    report = api.crawl()
    assert report["sources"] == 1
    assert report["report"][0]["queued"] == 0
    assert api.items("pending_review") == []


def test_more_than_two_items_all_reach_the_draft(api, stub_stack):
    """The draft is not capped at the two paths the main chain walks."""
    api.create_source(
        "Fictional wire with three allowed paths",
        stub_stack["site"],
        ["/news/regional-logistics-hub", "/news/cross-border-payments", "/news/precision-parts-cluster"],
    )
    report = api.crawl()
    assert report["report"][0]["queued"] == 3
    pending = api.items("pending_review")
    assert len(pending) == 3
    for row in pending:
        api.review_and_approve(row["id"])
    brief = api.weekly_brief()
    assert brief["items"] == 3
    assert len(api.brief_detail(brief["brief_id"])["items"]) == 3


def test_reminder_is_grouped_per_manager(api, stub_stack):
    source = api.create_source("Fictional wire three", stub_stack["site"], ["/news/precision-parts-cluster"])
    api.crawl()
    item = api.items("pending_review")[0]
    api.review_and_approve(item["id"])
    first = api.reminders()
    managers = [entry for entry in first["results"]]
    assert len(managers) == 2
    assert {entry["items"] for entry in managers} == {1}
    assert api.audit("reminder_sent")
