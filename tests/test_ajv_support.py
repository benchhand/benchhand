# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shared Ajv helper passes its cases on stdin, and every Ajv test in tests/ goes through it (bhn-lxec)."""

from __future__ import annotations

import ast
import json
import shutil
from pathlib import Path

import pytest
from ajv_support import ajv_calls, ajv_verdicts, run_ajv
from contracts_gen.sources import REPO_ROOT, TYPESCRIPT_OUT

TESTS = Path(__file__).resolve().parent
HELPER = TESTS / "ajv_support.py"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
needs_ajv = pytest.mark.skipif(
    shutil.which("node") is None or not (REPO_ROOT / "ui/shared/node_modules/ajv").is_dir(),
    reason="needs node and `pnpm install` in ui/",
)
# Linux fails an exec with E2BIG when one argv string is over 128 KiB (MAX_ARG_STRLEN).
MAX_ARG_STRLEN = 128 * 1024
SUBPROCESS_CALLS = {"run", "Popen", "check_output", "check_call", "call"}


@needs_node
def test_the_cases_reach_node_on_stdin_past_the_argv_string_limit() -> None:
    cases = ["x" * 1000] * 300
    assert len(json.dumps(cases)) > 2 * MAX_ARG_STRLEN
    assert run_ajv("console.log(JSON.stringify(cases.map((text) => text.length)));", cases) == [1000] * 300


@needs_node
def test_a_case_with_nan_infinity_or_a_lone_surrogate_reaches_node_as_it_is() -> None:
    cases = [{"n": float("nan"), "up": float("inf"), "down": float("-inf")}, "\ud800", [1.5, -0.0]]
    body = (
        "console.log(JSON.stringify([Number.isNaN(cases[0].n), String(cases[0].up), String(cases[0].down),"
        " cases[1].charCodeAt(0), cases[2][0], Object.is(cases[2][1], -0)]));"
    )
    assert run_ajv(body, cases) == [True, "Infinity", "-Infinity", 0xD800, 1.5, True]


@needs_ajv
def test_a_generated_validator_gives_its_verdict_on_cases_over_the_argv_string_limit() -> None:
    module = REPO_ROOT / TYPESCRIPT_OUT / "record/policy.validate.js"
    accepted = {"policy_version": 1, "default": "auto", "decision": "DR-001"}
    refused = {"policy_version": 1, "gates": {"nonsuch": {"mode": "auto"}}, "padding": "x" * 1000}
    instances = [accepted, refused] * 200
    assert len(json.dumps(instances)) > MAX_ARG_STRLEN
    assert ajv_verdicts(module, instances) == [True, False] * 200


@needs_ajv
def test_ajv_calls_run_each_named_validator_in_order() -> None:
    module = REPO_ROOT / TYPESCRIPT_OUT / "provider/protocol.validate.js"
    calls = [
        (module, "validateHookId", "kernel"),
        (module, "validateHookId", "kernel\n"),
        (module, "validateProgressParams", {"id": 1, "fraction": float("nan")}),
    ]
    assert ajv_calls(calls) == [True, False, False]


def _subprocess_node_calls(path: Path) -> list[int]:
    """The lines at which `path` starts `node` through subprocess."""
    lines = []
    for call in ast.walk(ast.parse(path.read_text())):
        if not (isinstance(call, ast.Call) and call.args):
            continue
        name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
        command = call.args[0]
        if name in SUBPROCESS_CALLS and isinstance(command, ast.List | ast.Tuple) and command.elts:
            first = command.elts[0]
            if isinstance(first, ast.Constant) and first.value == "node":
                lines.append(call.lineno)
    return lines


def test_no_test_but_the_helper_starts_node_with_its_own_call() -> None:
    started = {
        path.name: _subprocess_node_calls(path)
        for path in sorted(TESTS.glob("*.py"))
        if path != HELPER and _subprocess_node_calls(path)
    }
    assert started == {}


def test_the_helper_alone_starts_node_and_gives_it_no_case_in_argv() -> None:
    assert len(_subprocess_node_calls(HELPER)) == 1
    run = next(
        call
        for call in ast.walk(ast.parse(HELPER.read_text()))
        if isinstance(call, ast.Call) and any(keyword.arg == "input" for keyword in call.keywords)
    )
    assert [keyword.arg for keyword in run.keywords].count("input") == 1
