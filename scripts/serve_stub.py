"""Start one stub service; the bind address comes from the environment.

Usage: python scripts/serve_stub.py <module> <port>
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.net import wildcard  # noqa: E402

MODULES = {
    "source_site": "stubs.source_site:create_app",
    "model_gateway": "stubs.model_gateway:build",
    "crm": "stubs.crm:build",
    "notifier": "stubs.notifier:build",
    "s3_store": "stubs.s3_store:create_app",
}


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit("usage: serve_stub.py <module> <port>")
    module, port = sys.argv[1], int(sys.argv[2])
    target = MODULES[module]
    host = os.environ.get("BIND_ADDRESS") or wildcard()
    uvicorn.run(target, factory=True, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
