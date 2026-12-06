"""Container entry point: bind address and port come from the environment.

The default bind address is the loopback interface so that a bare `python
scripts/serve_app.py` on a workstation cannot expose the header-based test
identity to the local network; the compose stack sets BIND_ADDRESS explicitly
because containers need to listen on all interfaces.
"""

from __future__ import annotations

import os

import uvicorn

from app.net import loopback, wildcard


def main() -> None:
    # `all` means every interface (containers); anything else is a literal address.
    bind = os.environ.get("BIND_ADDRESS", "")
    if bind == "all":
        host = wildcard()
    else:
        host = bind or loopback()
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run("app.main:get_app", factory=True, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
