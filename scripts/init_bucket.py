"""Create the export bucket on the local MinIO instance.

Earlier revisions used the upstream mc image for this step. That image is no
longer published where it used to be, so the bucket is created here with the
same boto3 client the application uses. Retrying keeps the one-shot container
independent of any healthcheck support in the MinIO image itself.
"""

from __future__ import annotations

import os
import sys
import time

import boto3
from botocore.exceptions import BotoCoreError, ClientError


def build_client():
    return boto3.client(
        "s3",
        endpoint_url=os.environ.get("S3_ENDPOINT_URL") or os.environ.get("S3_ENDPOINT", ""),
        aws_access_key_id=os.environ.get("S3_ACCESS_KEY", ""),
        aws_secret_access_key=os.environ.get("S3_SECRET_KEY", ""),
        region_name="us-east-1",
    )


def main() -> int:
    endpoint = os.environ.get("S3_ENDPOINT_URL") or os.environ.get("S3_ENDPOINT") or ""
    if not endpoint:
        print("S3_ENDPOINT_URL is not set", file=sys.stderr)
        return 2
    bucket = os.environ.get("S3_BUCKET", "intel-brief")
    attempts = int(os.environ.get("S3_READY_ATTEMPTS", "20"))
    delay = float(os.environ.get("S3_READY_DELAY_SECONDS", "3"))
    last_error = ""
    for attempt in range(1, attempts + 1):
        try:
            client = build_client()
            try:
                client.head_bucket(Bucket=bucket)
                print(f"bucket {bucket} already present")
            except ClientError:
                client.create_bucket(Bucket=bucket)
                print(f"bucket {bucket} created")
            return 0
        except (BotoCoreError, ClientError, OSError) as exc:
            last_error = str(exc)
            print(f"attempt {attempt}/{attempts} not ready: {last_error}", flush=True)
            time.sleep(delay)
    print(f"gave up waiting for the object store: {last_error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
