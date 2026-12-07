"""Object storage smoke test: the export really lands in the object store.

The orchestrated stack points E2E_S3_ENDPOINT at the MinIO service; a local run
without that variable starts the in-process fallback from conftest, so the same
three cases run on both paths. The skip is decided by a session fixture rather
than at collection time because the endpoint is known only once the stack is up.
"""

from __future__ import annotations

import os

import pytest


@pytest.fixture(scope="session")
def object_store(stub_stack) -> str:
    """The endpoint of this run's object store, or an empty string when unconfigured."""
    return os.environ.get("E2E_S3_ENDPOINT", "").strip()


def test_export_is_written_to_the_object_store(api, stub_stack, object_store):
    if not object_store:
        pytest.skip("no object store endpoint configured")
    from app.services.storage import S3Storage

    storage = S3Storage(
        object_store,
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


def test_the_object_store_refuses_an_unsigned_or_wrongly_signed_caller(object_store):
    """An unsigned or wrongly signed call is a refusal, not a write.

    The assertion is written against the S3 error code rather than against one
    server's JSON shape: MinIO answers with the S3 error document and the
    in-process fallback answers with the same code, so the case holds on both.
    """
    if not object_store:
        pytest.skip("no object store endpoint configured")
    import httpx

    base = object_store.rstrip("/")
    url = base + "/intel-brief/checks/anonymous.txt"
    anonymous = httpx.request("PUT", url, content=b"nope", timeout=10)
    assert anonymous.status_code == 403
    assert "AccessDenied" in anonymous.text
    forged_key = httpx.request(
        "PUT",
        url,
        content=b"nope",
        headers={"x-amz-access-key": "not-the-key"},
        timeout=10,
    )
    assert forged_key.status_code == 403

    # A request signed with the wrong secret has to fail on the signature itself,
    # which is exactly the check a static access key cannot make.
    from app.services.storage import S3Storage

    with pytest.raises(Exception) as refused:
        liar = S3Storage(
            object_store,
            os.environ.get("E2E_S3_BUCKET", "intel-brief"),
            os.environ.get("E2E_S3_ACCESS_KEY", ""),
            "wrong-secret-for-the-signature-check",
        )
        liar.put("checks/signed-with-the-wrong-secret.txt", b"nope")
    assert "403" in str(refused.value) or "Signature" in str(refused.value)


def test_published_exports_come_back_from_the_object_store(api, stub_stack, object_store):
    """The export listing is read through the same backend the app writes to."""
    if not object_store:
        pytest.skip("no object store endpoint configured")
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
