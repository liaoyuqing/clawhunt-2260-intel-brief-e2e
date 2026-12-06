"""robots.txt parsing with the RFC 9309 group selection rule.

A group whose user-agent list names us wins outright over the wildcard group;
inside the selected group the longest matching path rule decides, and on equal
length an Allow beats a Disallow.
"""

from __future__ import annotations

from dataclasses import dataclass, field

WILDCARD = "*"


@dataclass
class Rule:
    allow: bool
    path: str

    @property
    def length(self) -> int:
        return len(self.path)


@dataclass
class Group:
    agents: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    sitemaps: list[str] = field(default_factory=list)


@dataclass
class RobotsPolicy:
    rules: list[Rule] = field(default_factory=list)
    sitemaps: list[str] = field(default_factory=list)
    raw: str = ""
    source: str = "none"

    def allows(self, path: str) -> bool:
        if not path.startswith("/"):
            path = "/" + path
        winner: Rule | None = None
        for rule in self.rules:
            if not path.startswith(rule.path):
                continue
            if winner is None:
                winner = rule
                continue
            if rule.length > winner.length:
                winner = rule
            elif rule.length == winner.length and rule.allow and not winner.allow:
                winner = rule
        if winner is None:
            return True
        return winner.allow

    @property
    def disallow_all(self) -> bool:
        return any(not rule.allow and rule.path == "/" for rule in self.rules)


def parse_groups(text: str) -> list[Group]:
    groups: list[Group] = []
    current: Group | None = None
    in_rules = False
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "user-agent":
            if current is None or in_rules:
                current = Group()
                groups.append(current)
                in_rules = False
            current.agents.append(value.lower())
            continue
        if key == "sitemap":
            if current is None:
                current = Group()
                groups.append(current)
            current.sitemaps.append(value)
            continue
        if key not in ("allow", "disallow"):
            continue
        in_rules = True
        if current is None:
            continue
        if key == "disallow" and not value:
            continue
        if not value:
            continue
        current.rules.append(Rule(allow=key == "allow", path=value))
    return groups


def parse(text: str, user_agent: str = "intelbot") -> RobotsPolicy:
    agent = user_agent.lower()
    groups = parse_groups(text)
    specific = [g for g in groups if any(a != WILDCARD and (agent == a or agent.startswith(a)) for a in g.agents)]
    wildcard = [g for g in groups if WILDCARD in g.agents]
    chosen = specific or wildcard
    policy = RobotsPolicy(raw=text, source="specific" if specific else ("wildcard" if wildcard else "none"))
    for group in chosen:
        policy.rules.extend(group.rules)
        policy.sitemaps.extend(group.sitemaps)
    return policy


def allow_all() -> RobotsPolicy:
    return RobotsPolicy(source="none")
