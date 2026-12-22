# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Benchmarks of the CEL host: the check of an expression against a packaged scope and the evaluation of a
checked program on an activation. The host and the program are built outside the measured call."""

from __future__ import annotations

import pytest
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost, Evaluation, Program
from pytest_codspeed import BenchmarkFixture

VOID = "flow.void_scope"
RIGOR = "rule_list.rigor"
SLOTS = {ScopeSlot.void_scope: VOID, ScopeSlot.rigor: RIGOR}

GUARD = "has(stage.built_on) && stage.built_on == voided.version"
REQUIREMENTS = "[policy.rigor] + record.requirements.map(r, r.id)"


@pytest.fixture(scope="module")
def host() -> CelHost:
    """A host that has made one check, so the packaged scope and descriptors it reads on the first check are loaded
    before any benchmark measures a call."""
    warmed = CelHost(SLOTS)
    assert warmed.check(ScopeSlot.void_scope, GUARD).program is not None
    return warmed


def program_of(host: CelHost, slot: ScopeSlot, expression: str) -> Program:
    result = host.check(slot, expression)
    assert result.program is not None, result.issues
    return host.program(result.program.scope, result.program)


def void_activation() -> dict[str, object]:
    return {
        "stage": {"id": "parts", "index": 5, "built_on": "v3"},
        "voided": {"stage": {"id": "layout", "index": 4}, "version": "v3"},
    }


def rigor_activation() -> dict[str, object]:
    return {
        "policy": {"rigor": "standard"},
        "record": {
            "use_case": {"present": True},
            "requirements": [{"id": f"REQ-{n:03d}", "binds_visibility": False} for n in range(1, 41)],
            "interfaces": {"present": True},
            "selection": {"decision": {"present": True}},
            "concept": {},
            "bom": {"reconciled": True},
            "made_parts": [{"pn": "LMP-0001", "manufacturing_outputs": {"complete": True}}],
            "frozen": {"present": False},
            "flow": {"profile": []},
            "profile": {"findings": []},
        },
    }


def test_check_a_guard_expression(host: CelHost, bench_arch: str, benchmark: BenchmarkFixture) -> None:
    result = benchmark(host.check, ScopeSlot.void_scope, GUARD)
    assert result.program is not None


def test_evaluate_a_guard(host: CelHost, bench_arch: str, benchmark: BenchmarkFixture) -> None:
    program = program_of(host, ScopeSlot.void_scope, GUARD)
    evaluation = benchmark(host.eval, program, void_activation())
    assert evaluation == Evaluation(True, None)


def test_evaluate_a_list_over_40_requirements(
    host: CelHost, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    program = program_of(host, ScopeSlot.rigor, REQUIREMENTS)
    evaluation = benchmark(host.eval, program, rigor_activation())
    assert evaluation.value is not None
