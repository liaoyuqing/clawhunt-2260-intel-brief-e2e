"""A small S3-compatible object store for the test stack.

The suite needs a real object store on the network, not a Python dictionary, so
that the export path exercises the same client library a deployment would use.
Official object store images are not reachable from every build network, so this
module serves the handful of path-style S3 calls the application makes: bucket
creation, object put, head and get. Payloads live in a temporary directory, so a
restart of the process keeps nothing and a container restart starts clean.

It is a test double: it does not verify signatures and it keeps no metadata
beyond size and checksum. It does check the access key, though, so an
unauthenticated caller on the same network gets a refusal instead of the
bucket: no key configured means no service, the same rule the application
follows for its own request identity.
"""
from __future__ import annotations

import hashlib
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
_LOCK = threading.Lock()
_CREDENTIAL = re.compile(r"Credential=([^/,\s]+)/")


def _caller_key(request: Request) -> str:
    header = request.headers.get("authorization", "")
    match = _CREDENTIAL.search(header)
    if match:
        return match.group(1)
    return request.headers.get("x-amz-access-key", "")


def _authorised(request: Request) -> bool:
    if not ACCESS_KEY:
        return False
    return secrets.compare_digest(_caller_key(request), ACCESS_KEY)


def _denied() -> Response:
    return JSONResponse(
        status_code=403,
        content={"__type": "AccessDenied", "message": "the object store stub requires its configured access key"},
    )


def _bucket(name: str) -> Path:
    return BUCKET_ROOT / name


def _object_key(bucket: str, key: str) -> Path:
    return _bucket(bucket) / key


def create_app() -> FastAPI:
    app = FastAPI(title="s3-store-stub")

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "root": str(BUCKET_ROOT)}

    @app.put("/{bucket}")
    def create_bucket(bucket: str, request: Request) -> Response:
        if not _authorised(request):
            return _denied()
        with _LOCK:
            _bucket(bucket).mkdir(parents=True, exist_ok=True)
        return Response(status_code=200)

    @app.head("/{bucket}")
    def head_bucket(bucket: str, request: Request) -> Response:
        if not _authorised(request):
            return _denied()
        if _bucket(bucket).is_dir():
            return Response(status_code=200)
        return Response(status_code=404)

    @app.delete("/{bucket}")
    def delete_bucket(bucket: str, request: Request) -> Response:
        if not _authorised(request):
            return _denied()
        return Response(status_code=204)

    @app.put("/{bucket}/{key:path}")
    async def put_object(bucket: str, key: str, request: Request) -> Response:
        if not _authorised(request):
            return _denied()
        payload = await request.body()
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
        if not _authorised(request):
            return _denied()
        target = _object_key(bucket, key)
        if not target.is_file():
            return Response(status_code=404)
        payload = target.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        return Response(
            status_code=200,
            headers={
                "Content-Length": str(len(payload)),
                "ETag": '"' + digest + '"',
                "Content-Type": "application/octet-stream",
            },
        )

    @app.get("/{bucket}/{key:path}")
    def get_object(bucket: str, key: str, request: Request) -> Response:
        if not _authorised(request):
            return _denied()
        target = _object_key(bucket, key)
        if not target.is_file():
            return JSONResponse(
                status_code=404,
                content={"__type": "NoSuchKey", "message": "the key does not exist"},
            )
        return Response(status_code=200, content=target.read_bytes(), media_type="application/octet-stream")

    @app.delete("/{bucket}/{key:path}")
    def delete_object(bucket: str, key: str, request: Request) -> Response:
        if not _authorised(request):
            return _denied()
        target = _object_key(bucket, key)
        with _LOCK:
            if target.is_file():
                target.unlink()
        return Response(status_code=204)

    return app
