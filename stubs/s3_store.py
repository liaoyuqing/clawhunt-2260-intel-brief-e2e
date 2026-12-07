"""A small S3-compatible object store for the single-command local run.

The orchestrated stack runs a real MinIO service (see docker-compose.yml), so
the export path there talks to a production-grade server. This module is the
fallback for the path in README section 5, where no container runtime is
available and the suite starts its own endpoint in process; it serves the
handful of path-style S3 calls the application makes: bucket creation, object
put, head and get. Payloads live in a temporary directory, so a restart of the
process keeps nothing and a restart starts clean.

Requests are authenticated the way the real service authenticates them: every
call but the health probe must carry a SigV4 signature that this module
recomputes from the configured access key and secret key, and a caller with the
wrong secret, the wrong key or no signature at all gets 403. It is still a test
double - it keeps no object metadata beyond size and checksum, has one bucket
per name rather than a real tenant model, and does not implement ACLs or
multipart uploads.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import tempfile
import threading
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

BUCKET_ROOT = Path(os.environ.get("S3_STUB_ROOT") or tempfile.mkdtemp(prefix="s3stub-"))
ACCESS_KEY = os.environ.get("S3_ACCESS_KEY", "")
SECRET_KEY = os.environ.get("S3_SECRET_KEY", "")
_LOCK = threading.Lock()
_ALGORITHM = "AWS4-HMAC-SHA256"
_CREDENTIAL = re.compile(r"Credential=([^/,\s]+)/(\d{8})/([^/]+)/([^/]+)/aws4_request")
_SIGNATURE = re.compile(r"Signature=([0-9a-f]{64})")
_SIGNED_HEADERS = re.compile(r"SignedHeaders=([^,\s]+)")


def _hmac(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


def _verify(request: Request, body: bytes) -> tuple[bool, str]:
    """Recompute the request signature; a mismatch is a refusal, not a warning."""
    header = request.headers.get("authorization", "")
    credential = _CREDENTIAL.search(header)
    signature = _SIGNATURE.search(header)
    signed = _SIGNED_HEADERS.search(header)
    if not (header.startswith(_ALGORITHM) and credential and signature and signed):
        return False, "AccessDenied", "the object store stub only accepts SigV4 signed requests"
    access_key, day, region, service = credential.groups()
    if not ACCESS_KEY or not SECRET_KEY:
        return False, "AccessDenied", "the object store stub has no key pair configured"
    if not secrets.compare_digest(access_key, ACCESS_KEY):
        return False, "InvalidAccessKeyId", "the request names an unknown access key"
    names = signed.group(1).split(";")
    canonical_headers = "".join(name + ":" + request.headers.get(name, "").strip() + "\n" for name in names)
    payload_hash = request.headers.get("x-amz-content-sha256", "") or hashlib.sha256(body).hexdigest()
    canonical_request = "\n".join([
        request.method,
        request.scope["raw_path"].decode("utf-8") or "/",
        request.scope.get("query_string", b"").decode("utf-8"),
        canonical_headers,
        ";".join(names),
        payload_hash,
    ])
    string_to_sign = "\n".join([
        _ALGORITHM,
        request.headers.get("x-amz-date", ""),
        day + "/" + region + "/" + service + "/aws4_request",
        hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
    ])
    key = _hmac(("AWS4" + SECRET_KEY).encode("utf-8"), day)
    for part in (region, service, "aws4_request"):
        key = _hmac(key, part)
    expected = hmac.new(key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    if not secrets.compare_digest(expected, signature.group(1)):
        return False, "SignatureDoesNotMatch", "the request signature does not match the configured secret"
    if len(payload_hash) == 64 and payload_hash != hashlib.sha256(body).hexdigest():
        return False, "XAmzContentSHA256Mismatch", "the declared payload hash does not match the body"
    return True, "", ""


def _denied(kind: str, message: str) -> Response:
    return JSONResponse(status_code=403, content={"__type": kind, "message": message})


def _bucket(name: str) -> Path:
    return BUCKET_ROOT / name


def _object_key(bucket: str, key: str) -> Path:
    return _bucket(bucket) / key

def create_app() -> FastAPI:
    app = FastAPI(title="local-s3-compatible-store")

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "root": str(BUCKET_ROOT)}

    @app.put("/{bucket}")
    async def create_bucket(bucket: str, request: Request) -> Response:
        ok, kind, message = _verify(request, await request.body())
        if not ok:
            return _denied(kind, message)
        with _LOCK:
            _bucket(bucket).mkdir(parents=True, exist_ok=True)
        return Response(status_code=200)

    @app.head("/{bucket}")
    def head_bucket(bucket: str, request: Request) -> Response:
        ok, kind, message = _verify(request, b"")
        if not ok:
            return _denied(kind, message)
        if _bucket(bucket).is_dir():
            return Response(status_code=200)
        return Response(status_code=404)

    @app.delete("/{bucket}")
    def delete_bucket(bucket: str, request: Request) -> Response:
        ok, kind, message = _verify(request, b"")
        if not ok:
            return _denied(kind, message)
        return Response(status_code=204)

    @app.put("/{bucket}/{key:path}")
    async def put_object(bucket: str, key: str, request: Request) -> Response:
        payload = await request.body()
        ok, kind, message = _verify(request, payload)
        if not ok:
            return _denied(kind, message)
        target = _object_key(bucket, key)
        with _LOCK:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        return Response(
            status_code=200,
            headers={"ETag": '"' + digest + '"', "x-amz-meta-sha256": digest},
        )

    @app.head("/{bucket}/{key:path}")
    def head_object(bucket: str, key: str, request: Request) -> Response:
        ok, kind, message = _verify(request, b"")
        if not ok:
            return _denied(kind, message)
        target = _object_key(bucket, key)
        if not target.is_file():
            return Response(status_code=404)
        payload = target.read_bytes()
        return Response(
            status_code=200,
            headers={"Content-Length": str(len(payload)), "ETag": '"' + hashlib.sha256(payload).hexdigest() + '"'},
        )

    @app.get("/{bucket}/{key:path}")
    def get_object(bucket: str, key: str, request: Request) -> Response:
        ok, kind, message = _verify(request, b"")
        if not ok:
            return _denied(kind, message)
        target = _object_key(bucket, key)
        if not target.is_file():
            return JSONResponse(
                status_code=404,
                content={"__type": "NoSuchKey", "message": "the object does not exist"},
            )
        return Response(content=target.read_bytes(), media_type="application/octet-stream")

    @app.delete("/{bucket}/{key:path}")
    def delete_object(bucket: str, key: str, request: Request) -> Response:
        ok, kind, message = _verify(request, b"")
        if not ok:
            return _denied(kind, message)
        target = _object_key(bucket, key)
        if target.is_file():
            target.unlink()
        return Response(status_code=204)

    return app