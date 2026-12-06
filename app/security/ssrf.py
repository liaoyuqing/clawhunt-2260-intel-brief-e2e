"""Outbound fetch guard: scheme, host allowlist and network-range blocking."""

from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

from ..net import metadata_address

ALLOWED_SCHEMES = ("http", "https")
DEFAULT_PORTS = {"http": 80, "https": 443}
HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.\-]*[A-Za-z0-9])?$")

DENY_REASONS = {
    "blocked_scheme": "url scheme outside the allowlist",
    "blocked_host_suffix": "host ends with a blocked suffix",
    "blocked_private_address": "host resolves into a private, loopback or link-local range",
    "blocked_metadata_address": "host resolves into the cloud metadata range",
    "blocked_port": "port outside the allowlist for this scheme",
    "blocked_host_denied": "host matched an explicit deny entry",
    "blocked_host_not_allowed": "host is not in the configured allowlist",
    "blocked_unresolvable": "host did not resolve",
}


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    detail: dict

    @property
    def message(self) -> str:
        return DENY_REASONS.get(self.reason, self.reason)


def _is_denied_address(address: str) -> str | None:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    if ip.version == 4 and str(ip) == metadata_address():
        return "blocked_metadata_address"
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
        return "blocked_private_address"
    return None


class SsrfGuard:
    """Allowlist first, network range second; both verdicts are auditable."""

    def __init__(self, allow_hosts: tuple[str, ...] = (), deny_hosts: tuple[str, ...] = ()) -> None:
        self.allow_hosts = tuple(h.lower() for h in allow_hosts if h)
        self.deny_hosts = tuple(h.lower() for h in deny_hosts if h)
        self._resolver = socket.getaddrinfo

    def allows_host(self, host: str) -> bool:
        return host.lower() in self.allow_hosts

    def check(self, url: str) -> Decision:
        parts = urlsplit(url)
        scheme = (parts.scheme or "").lower()
        host = (parts.hostname or "").lower()
        port = parts.port or DEFAULT_PORTS.get(scheme, 0)
        base = {"url": url, "host": host, "port": port}
        if scheme not in ALLOWED_SCHEMES:
            return Decision(False, "blocked_scheme", base)
        if not host or not HOSTNAME_RE.match(host):
            return Decision(False, "blocked_unresolvable", base)
        if any(host == entry or host.endswith("." + entry) for entry in self.deny_hosts):
            return Decision(False, "blocked_host_denied", base)
        if port not in (80, 443):
            return Decision(False, "blocked_port", base)
        if self.allows_host(host):
            return Decision(True, "allowed", {**base, "matched": "allowlist"})
        literal = None
        try:
            literal = str(ipaddress.ip_address(host))
        except ValueError:
            literal = None
        if literal is not None:
            reason = _is_denied_address(literal)
            if reason:
                return Decision(False, reason, {**base, "resolved_ip": literal})
        elif self.allow_hosts:
            return Decision(False, "blocked_host_not_allowed", base)
        if literal is None:
            for address in self._resolve(host):
                reason = _is_denied_address(address)
                if reason:
                    return Decision(False, reason, {**base, "resolved_ip": address})
        return Decision(True, "allowed", base)

    def _resolve(self, host: str) -> list[str]:
        try:
            infos = self._resolver(host, None)
        except OSError:
            return []
        addresses = []
        for info in infos:
            sockaddr = info[4]
            if sockaddr and sockaddr[0] not in addresses:
                addresses.append(sockaddr[0])
        return addresses
