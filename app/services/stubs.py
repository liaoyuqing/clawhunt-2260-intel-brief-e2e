"""Thin clients for the stub services that stand in for external systems."""

from __future__ import annotations

import httpx

ALIAS_ENV = "STUB_HOST_ALIASES"

# A stub served by a short lived test server may close an idle keep-alive
# connection before the next request; one clean retry is enough and keeps the
# transport honest about what actually happened.
RETRYABLE = (httpx.ReadError, httpx.RemoteProtocolError, httpx.ConnectError)


def parse_aliases(raw: str) -> dict[str, tuple[str, int]]:
    """Map logical host names to local sockets for environments without DNS.

    Format is comma separated "host=address:port" entries. A container stack
    resolves these names through its own network, so the list stays empty there.
    """
    aliases: dict[str, tuple[str, int]] = {}
    for chunk in (raw or "").split(","):
        chunk = chunk.strip()
        if not chunk or "=" not in chunk:
            continue
        name, target = chunk.split("=", 1)
        if ":" not in target:
            continue
        host, port = target.rsplit(":", 1)
        aliases[name.strip().lower()] = (host.strip(), int(port))
    return aliases


class AliasedTransport(httpx.HTTPTransport):
    """Rewrites only the socket target; the policy layer still sees the host name."""

    def __init__(self, aliases: dict[str, tuple[str, int]], **kwargs) -> None:
        super().__init__(**kwargs)
        self.aliases = aliases

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        target = self.aliases.get((request.url.host or "").lower())
        if target is not None and (request.url.host, request.url.port) != target:
            url = request.url.copy_with(host=target[0], port=target[1])
            request = httpx.Request(
                request.method,
                url,
                headers=request.headers,
                content=request.read(),
                extensions=request.extensions,
            )
        return super().handle_request(request)


class StubClients:
    """One httpx client per stub; every URL comes from settings."""

    def __init__(
        self,
        source_site: str,
        model_gateway: str,
        crm: str,
        notifier: str,
        timeout: float = 5.0,
        aliases: dict[str, tuple[str, int]] | None = None,
    ) -> None:
        self.source_site = source_site.rstrip("/")
        self.model_gateway = model_gateway.rstrip("/")
        self.crm = crm.rstrip("/")
        self.notifier = notifier.rstrip("/")
        transport = AliasedTransport(aliases or {}, retries=1)
        self.http = httpx.Client(timeout=timeout, transport=transport)

    def close(self) -> None:
        self.http.close()

    def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        last_error: Exception | None = None
        for _ in range(2):
            try:
                return self.http.request(method, url, **kwargs)
            except RETRYABLE as error:  # pragma: no cover - transport level hiccup
                last_error = error
        raise last_error  # type: ignore[misc]

    def fetch_raw(self, url: str) -> httpx.Response:
        return self._send("GET", url, follow_redirects=False, headers={"User-Agent": "intelbot/1.0"})

    def summarise(self, title: str, body: str, item_id: str) -> dict:
        response = self._send(
            "POST",
            f"{self.model_gateway}/v1/summarise",
            json={"title": title, "body": body, "item_id": item_id},
        )
        response.raise_for_status()
        return response.json()

    def crm_members(self) -> dict:
        response = self._send("GET", f"{self.crm}/api/v1/members", params={"page_size": 50})
        response.raise_for_status()
        return response.json()

    def notify(self, channel: str, recipient: str, subject: str, body: str, idempotency_key: str) -> dict:
        response = self._send(
            "POST",
            f"{self.notifier}/api/v1/notifications",
            json={
                "channel": channel,
                "recipient": recipient,
                "subject": subject,
                "body": body,
                "idempotency_key": idempotency_key,
            },
        )
        response.raise_for_status()
        return response.json()

    def notifications(self, recipient: str) -> list[dict]:
        response = self._send("GET", f"{self.notifier}/api/v1/notifications", params={"recipient": recipient})
        response.raise_for_status()
        return response.json().get("items", [])
