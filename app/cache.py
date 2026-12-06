"""Redis-backed job locks and idempotency keys (degrades to a no-op when unset)."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager


class JobLock:
    def __init__(self, url: str = "", prefix: str = "intel2260") -> None:
        self.prefix = prefix
        self.client = None
        self.degraded = True
        if url:
            import redis

            self.client = redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=3)
            try:
                self.client.ping()
                self.degraded = False
            except Exception:
                self.client = None

    def key(self, name: str) -> str:
        return f"{self.prefix}:lock:{name}"

    @contextmanager
    def hold(self, name: str, ttl: int = 120):
        token = None
        acquired = True
        if self.client is not None:
            token = str(time.time_ns())
            acquired = bool(self.client.set(self.key(name), token, nx=True, ex=ttl))
        try:
            yield acquired
        finally:
            if self.client is not None and acquired and token:
                try:
                    current = self.client.get(self.key(name))
                    if current == token:
                        self.client.delete(self.key(name))
                except Exception:
                    pass

    def remember(self, name: str, payload: dict, ttl: int = 86400) -> str:
        key = f"{self.prefix}:memo:{name}"
        if self.client is not None:
            try:
                self.client.set(key, json.dumps(payload, ensure_ascii=False), ex=ttl)
            except Exception:
                pass
        return key

    def ping(self) -> str:
        if self.client is None:
            return "degraded"
        try:
            return "ok" if self.client.ping() else "degraded"
        except Exception:
            return "degraded"
