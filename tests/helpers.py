"""Thin assertions-friendly wrapper over the HTTP surface."""

from __future__ import annotations

import os
from typing import Any

STAFF = "staff.lin"
SUPERVISOR = "supervisor.zhou"
MANAGER = "manager.wu"
MANAGER_ALT = "manager.he"


SUITE_TOKEN = os.environ.get("E2E_ACTOR_TOKEN", "suite-scoped-token")


class Api:
    def __init__(self, client) -> None:
        self.client = client

    # ---------- plumbing ----------
    def _headers(self, actor: str | None) -> dict:
        return {"X-Actor": actor, "X-Actor-Token": SUITE_TOKEN} if actor else {}

    def get(self, path: str, actor: str | None = None, **kwargs):
        return self.client.get(path, headers=self._headers(actor), **kwargs)

    def post(self, path: str, actor: str | None = None, json: Any = None, **kwargs):
        return self.client.post(path, headers=self._headers(actor), json=json, **kwargs)

    # ---------- setup ----------
    def seed(self) -> dict:
        response = self.post("/api/v1/admin/seed")
        assert response.status_code == 201, response.text
        return response.json()

    def create_source(self, name: str, base_url: str, paths: list[str], actor: str = STAFF) -> dict:
        response = self.post(
            "/api/v1/sources",
            actor=actor,
            json={"name": name, "base_url": base_url, "crawl_paths": paths},
        )
        assert response.status_code == 201, response.text
        return response.json()

    # ---------- pipeline ----------
    def test_crawl(self, source_id: str, actor: str = STAFF) -> dict:
        response = self.post(f"/api/v1/sources/{source_id}/test-crawl", actor=actor)
        assert response.status_code == 200, response.text
        return response.json()

    def crawl(self, actor: str = STAFF) -> dict:
        response = self.post("/api/v1/jobs/crawl", actor=actor)
        assert response.status_code == 200, response.text
        return response.json()

    def items(self, status: str | None = None) -> list[dict]:
        params = {"params": {"status": status}} if status else {}
        response = self.get("/api/v1/items", **params)
        assert response.status_code == 200, response.text
        return response.json()["items"]

    def review(self, item_id: str, decision: str = "approve", note: str = "checked", actor: str = STAFF):
        return self.post(f"/api/v1/items/{item_id}/review", actor=actor, json={"decision": decision, "note": note})

    def approve_item(self, item_id: str, actor: str = SUPERVISOR):
        return self.post(f"/api/v1/items/{item_id}/approve", actor=actor)

    def review_and_approve(self, item_id: str) -> dict:
        reviewed = self.review(item_id)
        assert reviewed.status_code == 200, reviewed.text
        approved = self.approve_item(item_id)
        assert approved.status_code == 200, approved.text
        return approved.json()

    # ---------- jobs ----------
    def reminders(self) -> dict:
        response = self.post("/api/v1/jobs/reminders")
        assert response.status_code == 200, response.text
        return response.json()

    def weekly_brief(self) -> dict:
        response = self.post("/api/v1/jobs/weekly-brief")
        assert response.status_code == 200, response.text
        return response.json()

    def maintenance(self) -> dict:
        response = self.post("/api/v1/jobs/maintenance")
        assert response.status_code == 200, response.text
        return response.json()

    # ---------- time ----------
    def advance(self, **kwargs) -> dict:
        response = self.post("/api/v1/admin/clock", json=kwargs)
        assert response.status_code == 200, response.text
        return response.json()

    def set_clock(self, when: str) -> dict:
        response = self.post("/api/v1/admin/clock", json={"now": when})
        assert response.status_code == 200, response.text
        return response.json()

    # ---------- briefs ----------
    def approve_brief(self, brief_id: str, actor: str = SUPERVISOR):
        return self.post(f"/api/v1/briefs/{brief_id}/approve", actor=actor)

    def export_brief(self, brief_id: str, actor: str = STAFF) -> dict:
        response = self.post(f"/api/v1/briefs/{brief_id}/export", actor=actor)
        assert response.status_code == 200, response.text
        return response.json()

    def brief_detail(self, brief_id: str) -> dict:
        response = self.get(f"/api/v1/briefs/{brief_id}")
        assert response.status_code == 200, response.text
        return response.json()

    # ---------- evidence ----------
    def audit(self, event: str | None = None) -> list[dict]:
        params = {"params": {"event": event}} if event else {}
        response = self.get("/api/v1/audit", **params)
        assert response.status_code == 200, response.text
        return response.json()["items"]

    def attempts(self) -> list[dict]:
        response = self.get("/api/v1/attempts")
        assert response.status_code == 200, response.text
        return response.json()["items"]

    def log_events(self, name: str | None = None) -> list[dict]:
        params = {"params": {"name": name}} if name else {}
        response = self.get("/api/v1/logs/events", **params)
        assert response.status_code == 200, response.text
        return response.json()["items"]
