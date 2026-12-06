"""Stage runner used by CI and by anyone reproducing the run locally.

It performs the same steps the workflow performs, in the same order, and writes
one machine readable record per stage so the duration of the suite itself can be
separated from the duration of starting the stack.

Stages:
  schema        apply the alembic migration to the test database
  suite         run pytest with the HTML and JUnit reporters
  budget        refuse a run whose suite time exceeded the configured budget
  stack-budget  refuse a run whose whole orchestration exceeded its budget

Two budgets are enforced. The suite itself must stay under nine hundred seconds
(`budget --limit 900`). The orchestrated run, measured from the first workflow
step to the last, must stay under fifteen minutes (`stack-budget --limit 900`),
which covers image build, stack start, migration, suite and teardown. Reading the
wall clock from outside the containers keeps the number independent of whichever
stage happens to be slow.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# The evidence directory can be mounted from outside the checkout, which is what
# the orchestrated run does so the run report survives the container.
EVIDENCE = Path(os.environ.get("E2E_EVIDENCE_DIR") or (REPO / "evidence"))


def _record(name: str, started_at: float, exit_code: int, extra: dict | None = None) -> dict:
    record = {
        "stage": name,
        "elapsed_seconds": round(time.time() - started_at, 2),
        "exit_code": exit_code,
    }
    record.update(extra or {})
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    with (EVIDENCE / "stages.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def stage_schema() -> int:
    # The schema stage owns its database: a repeatable run must not inherit a
    # version table left behind by another project that shares the server.
    url = os.environ.get("E2E_SCHEMA_DATABASE_URL") or os.environ.get("E2E_DATABASE_URL")
    if not url:
        raise SystemExit("E2E_SCHEMA_DATABASE_URL is required for the schema stage")
    env = dict(os.environ)
    env["DATABASE_URL"] = url
    started = time.time()
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=str(REPO), env=env
    )
    _record("schema", started, result.returncode)
    return result.returncode


def stage_suite() -> int:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "screenshots").mkdir(parents=True, exist_ok=True)
    started = time.time()
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests",
            "-q",
            "-p",
            "no:cacheprovider",
            f"--html={EVIDENCE / 'report.html'}",
            "--self-contained-html",
            f"--junitxml={EVIDENCE / 'junit.xml'}",
        ],
        cwd=str(REPO),
    )
    record = _record("suite", started, result.returncode)
    (EVIDENCE / "duration.txt").write_text(
        f"suite elapsed seconds: {record['elapsed_seconds']}\n", encoding="utf-8"
    )
    return result.returncode


def stage_budget(limit: int) -> int:
    records = []
    path = EVIDENCE / "stages.jsonl"
    if path.exists():
        # utf-8-sig tolerates a reader or editor that prepended a byte order mark.
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line:
                records.append(json.loads(line))
    suite = [row for row in records if row["stage"] == "suite"]
    if not suite:
        print("no suite record found")
        return 2
    elapsed = suite[-1]["elapsed_seconds"]
    ok = elapsed <= limit
    print(f"suite elapsed seconds: {elapsed} (budget {limit}) -> {'ok' if ok else 'over budget'}")
    return 0 if ok else 1


def stage_stack_budget(limit: int) -> int:
    """Judge the whole orchestration, not just the suite.

    The workflow writes the wall clock it measured into stack-duration.txt so this
    stage can gate on image build plus stack start plus suite plus teardown as one
    number. A missing file is a failure, not a pass: an unrecorded run is not a
    measured run.
    """
    path = EVIDENCE / "stack-duration.txt"
    if not path.exists():
        print("no stack duration record found")
        return 2
    match = re.search(r"(\d+)", path.read_text(encoding="utf-8-sig"))
    if not match:
        print("stack duration record is not readable")
        return 2
    elapsed = int(match.group(1))
    ok = elapsed <= limit
    print(f"stack elapsed seconds: {elapsed} (budget {limit}) -> {'ok' if ok else 'over budget'}")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="stage runner for the end to end test stack")
    parser.add_argument(
        "stage", choices=["schema", "suite", "budget", "stack-budget"]
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=int(os.environ.get("E2E_SUITE_BUDGET_SECONDS", "900")),
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.stage == "schema":
        return stage_schema()
    if args.stage == "suite":
        return stage_suite()
    if args.stage == "stack-budget":
        return stage_stack_budget(args.limit)
    return stage_budget(args.limit)


if __name__ == "__main__":
    raise SystemExit(main())
