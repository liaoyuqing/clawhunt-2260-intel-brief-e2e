"""Run every stub in one process (used when the stack runs without the orchestrator)."""

from __future__ import annotations

import os
import sys
import threading
import time

import uvicorn
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.net import base_url, loopback  # noqa: E402
from stubs import crm, model_gateway, notifier, source_site  # noqa: E402

SERVICES = (
    ("site", 8081, lambda: source_site.build(os.environ.get("STUB_SELF_URL", base_url(8081)))),
    ("model", 8082, lambda: model_gateway.app),
    ("crm", 8083, lambda: crm.app),
    ("notifier", 8084, lambda: notifier.app),
)


def serve(name: str, port: int, factory) -> None:
    uvicorn.run(factory(), host=loopback(), port=port, log_level="warning")


def main() -> None:
    threads = []
    for name, port, factory in SERVICES:
        thread = threading.Thread(target=serve, args=(name, port, factory), daemon=True, name=f"stub-{name}")
        thread.start()
        threads.append(thread)
    print("stubs ready: site=8081 model=8082 crm=8083 notifier=8084", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print("stubs stopping", flush=True)


if __name__ == "__main__":
    main()
