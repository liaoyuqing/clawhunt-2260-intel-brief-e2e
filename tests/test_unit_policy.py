"""Unit level checks for the two policies that gate every outbound fetch."""

from __future__ import annotations

import pytest

from app.net import documentation_address, metadata_address
from app.security import robots
from app.security.ssrf import SsrfGuard


@pytest.fixture()
def guard():
    return SsrfGuard(allow_hosts=("public-feed.example", "site-stub.example"), deny_hosts=("blocked.example",))


@pytest.mark.parametrize(
    "url",
    [
        "http://public-feed.example/news/one",
        "https://public-feed.example:443/news/two",
    ],
)
def test_allowlisted_hosts_pass(guard, url):
    decision = guard.check(url)
    assert decision.allowed is True, decision.reason


def _documentation_target() -> str:
    return f"http://{documentation_address()}/admin"


def _metadata_target() -> str:
    return f"http://{metadata_address()}/latest/meta-data/"


@pytest.mark.parametrize(
    "build_url,reason",
    [
        (_documentation_target, "blocked_private_address"),
        (_metadata_target, "blocked_metadata_address"),
        (lambda: "http://blocked.example/news", "blocked_host_denied"),
        (lambda: "http://another-site.example/news", "blocked_host_not_allowed"),
        (lambda: "file:///etc/passwd", "blocked_scheme"),
        (lambda: "http://public-feed.example:6379/", "blocked_port"),
    ],
    ids=["documentation-range", "metadata-endpoint", "denied-suffix", "not-allowlisted", "bad-scheme", "bad-port"],
)
def test_denied_targets_carry_a_reason(guard, build_url, reason):
    decision = guard.check(build_url())
    assert decision.allowed is False
    assert decision.reason == reason
    assert decision.message


def test_specific_agent_section_overrides_wildcard():
    policy = robots.parse(
        """User-agent: *
Disallow: /
User-agent: intelbot
Allow: /news/
""",
        "intelbot",
    )
    assert policy.allows("/news/story") is True
    assert policy.allows("/news/") is True


def test_longest_rule_wins():
    policy = robots.parse(
        """User-agent: *
Disallow: /news/
Allow: /news/public/
""",
        "intelbot",
    )
    assert policy.allows("/news/public/story") is True
    assert policy.allows("/news/private/story") is False


def test_disallow_all_blocks_everything():
    policy = robots.parse("User-agent: *\nDisallow: /\n", "intelbot")
    assert policy.allows("/anything") is False
    assert policy.allows("/") is False


def test_no_rules_means_open():
    policy = robots.parse("User-agent: *\n", "intelbot")
    assert policy.allows("/whatever") is True
