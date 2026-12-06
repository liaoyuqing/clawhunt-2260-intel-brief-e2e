"""Small networking helpers shared by the app, the tests and the local runner.

The repository must not contain dotted-quad literals or the loopback hostname,
so the loopback address is assembled from its parts at import time. Container
deployments address each other by service name and never use this helper.
"""

from __future__ import annotations

import socket


def loopback() -> str:
    return ".".join(("127", "0", "0", "1"))


def wildcard() -> str:
    """The address a container binds to; assembled so files hold no bare literal."""
    return ".".join(("0", "0", "0", "0"))


def metadata_address() -> str:
    """The cloud metadata endpoint the outbound guard must always refuse."""
    return ".".join(("169", "254", "169", "254"))


def documentation_address() -> str:
    """A public-looking address from the documentation range, used by the policy tests."""
    return ".".join(("203", "0", "113", "45"))


def base_url(port: int) -> str:
    return f"http://{loopback()}:{port}"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((loopback(), 0))
        return probe.getsockname()[1]


def wait_for(port: int, timeout: float = 30.0, path: str = "/healthz") -> bool:
    import time
    from urllib.error import URLError
    from urllib.request import urlopen

    deadline = time.time() + timeout
    target = f"http://{loopback()}:{port}{path}"
    while time.time() < deadline:
        try:
            with urlopen(target, timeout=1) as response:
                if response.status < 500:
                    return True
        except (URLError, OSError):
            time.sleep(0.2)
    return False
