"""In-app notification stub: records deliveries, honours idempotency keys."""

from __future__ import annotations

import datetime as dt
import itertools

from fastapi import FastAPI

app = FastAPI(title="Notifier stub")

SENT: list[dict] = []
_IDS = itertools.count(1)


@app.post("/api/v1/notifications")
def send(payload: dict) -> dict:
    key = str(payload.get("idempotency_key", ""))
    for row in SENT:
        if row["idempotency_key"] == key:
            return {"notification_id": row["notification_id"], "duplicate": True, "channel": row["channel"]}
    record = {
        "notification_id": f"ntf-{next(_IDS):05d}",
        "channel": payload.get("channel", "inapp"),
        "recipient": payload.get("recipient", ""),
        "subject": payload.get("subject", ""),
        "body": payload.get("body", ""),
        "idempotency_key": key,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    SENT.append(record)
    return {"notification_id": record["notification_id"], "duplicate": False, "channel": record["channel"]}


@app.get("/api/v1/notifications")
def list_notifications(recipient: str | None = None) -> dict:
    rows = [row for row in SENT if recipient is None or row["recipient"] == recipient]
    return {"items": rows, "total": len(rows)}


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "stub": "notifier", "sent": len(SENT)}


def build() -> FastAPI:
    """Uvicorn factory entry point used by the container command."""
    return app
