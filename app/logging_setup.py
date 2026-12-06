"""JSON lines logging to stdout plus an optional audit file."""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import uuid

_LOCK = threading.Lock()
_WRITTEN = {"path": None}
EVENT_LOGGER_NAME = "intel.events"

FIELDS = (
    "ts",
    "level",
    "event",
    "request_id",
    "actor_id",
    "method",
    "path",
    "status_code",
    "reason",
    "subject_type",
    "subject_id",
    "detail",
    "duration_ms",
)


class JsonLineFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)), "level": record.levelname}
        for key in FIELDS:
            if key in ("ts", "level"):
                continue
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if "event" not in payload:
            payload["event"] = record.getMessage()
        if "message" in record.__dict__ and "detail" not in payload:
            payload["detail"] = record.__dict__["message"]
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure(log_dir: str = "") -> None:
    """Idempotent configuration; a file handler is added when log_dir is set."""
    root = logging.getLogger("intel")
    root.setLevel(logging.INFO)
    if not any(isinstance(h, logging.StreamHandler) and h.stream is sys.stdout for h in root.handlers):
        stream = logging.StreamHandler(sys.stdout)
        stream.setFormatter(JsonLineFormatter())
        root.addHandler(stream)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)
        path = os.path.join(log_dir, "app.log")
        with _LOCK:
            already = _WRITTEN["path"] == path
            if not already:
                handler = logging.FileHandler(path, encoding="utf-8")
                handler.setFormatter(JsonLineFormatter())
                root.addHandler(handler)
                _WRITTEN["path"] = path
    root.propagate = False


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]


def event(event_name: str, level: int = logging.INFO, **fields) -> None:
    logging.getLogger("intel").log(level, event_name, extra={"event": event_name, **fields})


def read_events(log_dir: str) -> list[dict]:
    path = os.path.join(log_dir, "app.log")
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def find_events(log_dir: str, **criteria) -> list[dict]:
    rows = read_events(log_dir)
    result = []
    for row in rows:
        ok = True
        for key, expected in criteria.items():
            if row.get(key) != expected:
                ok = False
                break
        if ok:
            result.append(row)
    return result
