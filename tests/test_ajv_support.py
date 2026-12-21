# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shared Ajv helper passes its cases on stdin (bhn-lxec)."""

from __future__ import annotations

import json
import shutil

import pytest
from ajv_support import ajv_calls, ajv_verdicts, run_ajv
from contracts_gen.sources import REPO_ROOT, TYPESCRIPT_OUT

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
needs_ajv = pytest.mark.skipif(
    shutil.which("node") is None or not (REPO_ROOT / "ui/shared/node_modules/ajv").is_dir(),
    reason="needs node and `pnpm install` in ui/",
)
# Linux fails an exec with E2BIG when one argv string is over 128 KiB (MAX_ARG_STRLEN).
MAX_ARG_STRLEN = 128 * 1024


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
