"""Container entry point: bind address and port come from the environment."""

from __future__ import annotations

import os

import uvicorn

from app.net import wildcard


def main() -> None:
    host = os.environ.get("BIND_ADDRESS") or wildcard()
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run("app.main:get_app", factory=True, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
