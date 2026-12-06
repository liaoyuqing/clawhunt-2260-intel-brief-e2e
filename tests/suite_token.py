"""The suite token is generated per run, never shipped.

A token that lives in the repository is a published password: anyone can copy it
and claim any role the header pair allows. So the suite mints one per process
unless the surrounding environment already provided one (the orchestrated run
passes a value that was generated on the runner or on the operator's machine).
"""

from __future__ import annotations

import os
import secrets

SUITE_TOKEN = os.environ.get("E2E_ACTOR_TOKEN") or secrets.token_hex(24)

# Exported so a child process (the uvicorn server the page cases drive) sees the
# same value as the in-process app.
os.environ.setdefault("E2E_ACTOR_TOKEN", SUITE_TOKEN)
