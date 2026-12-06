"""Object storage smoke test: the export really lands in the S3-compatible store.

Skipped unless the stack provides an endpoint, so a local run without a bucket
still completes. In the orchestrated run the endpoint is the stack object store and
this case is the proof that the S3 branch is exercised, not just the local
directory backend.
"""

from __future__ import annotations

import os

import pytest


def _endpoint() -> str:
    return os.environ.get("E2E_S3_ENDPOINT", "").strip()


@pytest.mark.skipif(not _endpoint(), reason="no object store endpoint configured")
def test_export_is_written_to_the_object_store(api, stub_stack):
    from app.services.storage import S3Storage

    storage = S3Storage(
        _endpoint(),
        os.environ.get("E2E_S3_BUCKET", "intel-brief"),
        os.environ.get("E2E_S3_ACCESS_KEY", ""),
        os.environ.get("E2E_S3_SECRET_KEY", ""),
    )
    key = "checks/object-store-probe.txt"
    payload = "object store probe from the end to end suite".encode("utf-8")
    written = storage.put(key, payload)
    assert written["size"] == len(payload)
    assert len(written["checksum"]) == 64
    assert storage.exists(key) is True
    assert storage.read(key) == payload


@pytest.mark.skipif(not _endpoint(), reason="no object store endpoint configured")
def test_the_object_store_refuses_a_caller_without_its_access_key():
    """The stub is not an open bucket: a caller on the same network gets a refusal."""
    import httpx

    base = _endpoint().rstrip("/")
    anonymous = httpx.request("PUT", base + "/intel-brief/checks/anonymous.txt", content=b"nope", timeout=10)
    assert anonymous.status_code == 403
    assert anonymous.json()["__type"] == "AccessDenied"
    wrong = httpx.request(
        "PUT",
        base + "/intel-brief/checks/anonymous.txt",
        content=b"nope",
        headers={"x-amz-access-key": "not-the-key"},
        timeout=10,
    )
    assert wrong.status_code == 403


@pytest.mark.skipif(not _endpoint(), reason="no object store endpoint configured")
def test_published_exports_come_back_from_the_object_store(api, stub_stack):
    """The export listing is read through the same backend the app writes to."""
    source = api.create_source("Fictional wire for the stored brief", stub_stack["site"], ["/news/cross-border-payments"])
    api.crawl()
    item = api.items("pending_review")[0]
    api.review_and_approve(item["id"])
    brief = api.weekly_brief()
    assert api.approve_brief(brief["brief_id"]).status_code == 200
    exported = api.export_brief(brief["brief_id"])
    assert exported["status"] == "published"
    for name, meta in exported["exports"].items():
        assert meta["size"] > 0, name
        assert meta["uri"].startswith("s3://"), name
