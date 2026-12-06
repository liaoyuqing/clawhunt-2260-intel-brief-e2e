"""Redact dotted-quad addresses from generated evidence before it is committed.

The run report and the JUnit file quote log lines verbatim, and those lines name
the outbound target that was refused. Committing them would put raw addresses in
the repository, so the copies under docs/checks are sanitised here. The suite
itself still asserts on the real values.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ADDRESS = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")
MARKER = "redacted-address"


def sanitise_text(text: str) -> str:
    return ADDRESS.sub(MARKER, text)


def sanitise_file(path: Path) -> bool:
    if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".zip"}:
        return False
    original = path.read_text(encoding="utf-8", errors="replace")
    cleaned = sanitise_text(original)
    if cleaned == original:
        return False
    path.write_text(cleaned, encoding="utf-8")
    return True


def main(argv: list[str]) -> int:
    targets = [Path(item) for item in argv[1:]]
    if not targets:
        targets = [Path("docs/checks")]
    changed = 0
    for target in targets:
        files = [target] if target.is_file() else sorted(target.rglob("*"))
        for path in files:
            if path.is_file() and sanitise_file(path):
                changed += 1
                print(f"sanitised {path}")
    print(f"files changed: {changed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
