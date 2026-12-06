"""AC1 tail: after the deadline, expired items leave the line and unpublished drafts."""

from __future__ import annotations

from tests.helpers import STAFF


def test_expired_item_goes_offline_and_leaves_the_draft(api, stub_stack):
    api.create_source("Fictional expiring wire", stub_stack["site"], ["/news/regional-logistics-hub"])
    api.crawl()
    item = api.items("pending_review")[0]
    api.review_and_approve(item["id"])

    brief = api.weekly_brief()
    assert brief["items"] == 1
    detail = api.brief_detail(brief["brief_id"])
    assert len(detail["items"]) == 1

    api.set_clock("2026-12-07T01:00:00+00:00")
    api.advance(days=20)
    maintenance = api.maintenance()
    assert maintenance["expired"] == 1
    assert maintenance["removed_from_drafts"] >= 1

    expired = api.get(f"/api/v1/items/{item['id']}").json()
    assert expired["status"] == "expired_offline"

    after = api.brief_detail(brief["brief_id"])
    assert after["items"] == []

    approved = api.approve_brief(brief["brief_id"])
    assert approved.status_code == 409
    assert approved.json()["detail"]["code"] == "brief_is_empty"

    audit = api.audit("item_expired_offline")
    assert audit and audit[-1]["subject_id"] == item["id"]
    events = api.log_events()
    assert any(row.get("event") == "item_expired_offline" for row in events)


def test_published_brief_keeps_its_snapshot_after_expiry(api, stub_stack):
    api.create_source("Fictional snapshot wire", stub_stack["site"], ["/news/precision-parts-cluster"])
    api.crawl()
    item = api.items("pending_review")[0]
    api.review_and_approve(item["id"])
    brief = api.weekly_brief()
    assert api.approve_brief(brief["brief_id"]).status_code == 200
    exported = api.export_brief(brief["brief_id"])
    assert exported["items"] == 1

    api.advance(days=30)
    maintenance = api.maintenance()
    assert maintenance["expired"] == 1

    published = api.get(f"/api/v1/briefs/{brief['brief_id']}/exports/staff.md")
    assert published.status_code == 200
    assert item["title"] in published.text
