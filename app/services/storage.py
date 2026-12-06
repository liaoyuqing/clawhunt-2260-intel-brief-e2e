"""Export storage: filesystem backend, S3-compatible object store."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path


class LocalStorage:
    def __init__(self, root: str) -> None:
        self.root = Path(root or "var/exports")
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, key: str, payload: bytes) -> dict:
        target = self.root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        return {"uri": f"local://{key}", "path": str(target), "size": len(payload), "checksum": hashlib.sha256(payload).hexdigest()}

    def exists(self, key: str) -> bool:
        return (self.root / key).exists()

    def read(self, key: str) -> bytes:
        return (self.root / key).read_bytes()


class S3Storage:
    """An S3-compatible store; credentials arrive through the environment only."""

    def __init__(self, endpoint: str, bucket: str, access_key: str, secret_key: str) -> None:
        import boto3
        from botocore.config import Config

        self.bucket = bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name="us-east-1",
            # A private endpoint addresses buckets by path, not by a hostname
            # prefix, so the bucket name never has to resolve in DNS.
            config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 3}),
        )
        try:
            self.client.head_bucket(Bucket=bucket)
        except Exception:
            self.client.create_bucket(Bucket=bucket)

    def put(self, key: str, payload: bytes) -> dict:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=payload, ContentType="text/markdown")
        return {
            "uri": f"s3://{self.bucket}/{key}",
            "path": key,
            "size": len(payload),
            "checksum": hashlib.sha256(payload).hexdigest(),
        }

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False

    def read(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()


def build_storage(settings):
    if settings.storage_backend == "s3":
        return S3Storage(settings.s3_endpoint, settings.s3_bucket, settings.s3_access_key, settings.s3_secret_key)
    return LocalStorage(settings.storage_dir or os.path.join(os.getcwd(), "var", "exports"))
