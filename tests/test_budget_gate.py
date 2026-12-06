"""Checks on the two budget gates themselves.

A gate that cannot fail is not a gate, so these cases drive the judging code
with recordings made by hand instead of trusting the happy path.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location(
        "e2e_stages_under_test", REPO / "scripts" / "e2e_stages.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def stages(tmp_path):
    module = _load()
    module.EVIDENCE = tmp_path
    return module


def test_the_suite_gate_refuses_a_run_over_its_budget(stages, tmp_path):
    (tmp_path / "stages.jsonl").write_text(
        '{"stage": "suite", "elapsed_seconds": 901, "exit_code": 0}\n', encoding="utf-8"
    )
    assert stages.stage_budget(900) == 1


def test_the_suite_gate_accepts_a_run_within_its_budget(stages, tmp_path):
    (tmp_path / "stages.jsonl").write_text(
        '{"stage": "suite", "elapsed_seconds": 42.5, "exit_code": 0}\n', encoding="utf-8"
    )
    assert stages.stage_budget(900) == 0


def test_an_unrecorded_suite_is_not_a_pass(stages):
    assert stages.stage_budget(900) == 2


def test_the_whole_orchestration_gate_covers_start_up_and_build(stages, tmp_path):
    (tmp_path / "stack-duration.txt").write_text(
        "stack elapsed seconds: 1200\n", encoding="utf-8"
    )
    assert stages.stage_stack_budget(900) == 1


def test_the_whole_orchestration_gate_accepts_a_run_within_its_budget(stages, tmp_path):
    (tmp_path / "stack-duration.txt").write_text(
        "stack elapsed seconds: 122\n", encoding="utf-8"
    )
    assert stages.stage_stack_budget(900) == 0


def test_an_unrecorded_orchestration_is_not_a_pass(stages):
    assert stages.stage_stack_budget(900) == 2


def test_the_gate_names_both_stages(stages):
    parser = stages.build_parser()
    for stage in ("schema", "suite", "budget", "stack-budget"):
        args = parser.parse_args([stage, "--limit", "900"])
        assert args.stage == stage
