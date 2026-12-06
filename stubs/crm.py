"""CRM stub backed by a fixed fictional member roster (ten companies)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI

ROSTER_PATH = Path(__file__).resolve().parent / "data" / "members.json"
app = FastAPI(title="CRM stub")


def _roster() -> list[dict]:
    return json.loads(ROSTER_PATH.read_text(encoding="utf-8"))


@app.get("/api/v1/members")
def members(page: int = 1, page_size: int = 50) -> dict:
    rows = _roster()
    start = max(page - 1, 0) * page_size
    return {"items": rows[start : start + page_size], "total": len(rows), "page": page, "page_size": page_size}


@app.get("/api/v1/members/{member_id}")
def member(member_id: str) -> dict:
    for row in _roster():
        if row["id"] == member_id:
            return row
    return {"error": "not_found", "id": member_id}


@app.get("/api/v1/account-managers")
def account_managers() -> dict:
    rows = [
        {"login": "manager.wu", "display_name": "Wu Account Manager", "members": ["M-1001", "M-1002", "M-1003"]},
        {"login": "manager.he", "display_name": "He Account Manager", "members": ["M-1004", "M-1005"]},
    ]
    return {"items": rows, "total": len(rows)}


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "stub": "crm", "members": len(_roster())}


def build() -> FastAPI:
    """Uvicorn factory entry point used by the container command."""
    return app
