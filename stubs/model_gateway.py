"""Deterministic model gateway: same input yields the same fictional summary."""

from __future__ import annotations

import hashlib

from fastapi import FastAPI

app = FastAPI(title="Model gateway stub")

CALLS: list[dict] = []


@app.post("/v1/summarise")
def summarise(payload: dict) -> dict:
    title = str(payload.get("title", ""))
    body = str(payload.get("body", ""))
    digest = hashlib.sha256((title + body).encode("utf-8")).hexdigest()
    CALLS.append({"title": title, "digest": digest})
    keywords = ["logistics", "settlement", "metrology", "capacity", "customs", "calibration"]
    tags = [word for word in keywords if word in body.lower()][:3] or ["general"]
    summary = f"{title}。{body[:120].strip()}。" if body else f"{title}。"
    return {
        "summary": summary,
        "tags": tags,
        "model": "stub-summariser-v1",
        "cost_cents": 3,
        "digest": digest[:16],
        "deterministic": True,
    }


@app.get("/v1/calls")
def calls() -> dict:
    return {"total": len(CALLS), "items": CALLS[-20:]}


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "stub": "model_gateway"}


def build() -> FastAPI:
    """Uvicorn factory entry point used by the container command."""
    return app
