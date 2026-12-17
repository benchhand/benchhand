# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The presence lint of CelHost.check (spec 002, FR-031). A typed read of an absent optional fact gives its zero,
so an unguarded negated read would pass; the lint refuses each read of an optional or nullable field that no has()
of its own path decides, and each has() of a required scalar.

The first cases read spec 013's selection-currency fact on the shipped flow scopes. The shared case file,
``tests/fixtures/cel/presence/cases.yaml``, covers every kind of field on a generated test scope, and runs through
``CelHost.check`` and, where a case has an activation, ``CelHost.eval`` (FR-035)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost, CheckIssue, Evaluation
from benchhand_core.cel.findings import (
    PRESENCE_DYNAMIC_RECEIVER,
    PRESENCE_HAS_ON_REQUIRED,
    PRESENCE_UNGUARDED,
)
from benchhand_core.cel.host import DYNAMIC_RECEIVER_MESSAGE, HAS_ON_REQUIRED_MESSAGE, PRESENCE_MESSAGE

from .conftest import PRESENCE_DIR, generated_host

P = "record.selection.current"


@pytest.fixture(scope="module")
def host() -> CelHost:
    return CelHost({ScopeSlot.gate_requirement: "flow.gate", ScopeSlot.edge_guard: "flow.edge"})


@pytest.mark.parametrize("slot", [ScopeSlot.gate_requirement, ScopeSlot.edge_guard])
@pytest.mark.parametrize(
    "expression",
    [
        f"has({P}) && {P}",
        f"has({P}) && !{P}",
        f"has({P}) && record.use_case.present && !{P}",
        f"!has({P}) || {P}",
        f"has({P}) ? !{P} : false",
        f"!has({P}) ? false : !{P}",
        f"!(!has({P}) || !{P})",
        f"has({P}) && [1].all(x, !{P})",
        "[record.selection].all(s, has(s.current) && !s.current)",
        "record.selection.?current.orValue(true)",
        "record.selection.decision.present",
    ],
)
def test_a_read_its_own_has_decides_checks(host: CelHost, slot: ScopeSlot, expression: str) -> None:
    result = host.check(slot, expression)

    assert (result.issues, result.output_type) == ((), "bool")
    assert result.program is not None


@pytest.mark.parametrize(
    ("expression", "read"),
    [
        (f"!{P}", P),
        (f"{P} && has({P})", P),
        (f"has({P}) || !{P}", f"!{P}"),
        (f"!has({P}) ? !{P} : false", f"!{P}"),
        (f"(has({P}) && record.use_case.present) || !{P}", f"!{P}"),
        (f"has(record.selection.decision) && !{P}", f"!{P}"),
        ("[record.selection].all(s, !s.current)", "s.current"),
    ],
)
def test_a_read_no_has_of_its_own_path_decides_is_refused(host: CelHost, expression: str, read: str) -> None:
    """Each is refused at the read's first identifier: `read` is the first occurrence of its text, with a leading
    `!` skipped."""
    column = expression.index(read) + 1 + read.startswith("!")

    result = host.check(ScopeSlot.gate_requirement, expression)

    assert result.issues == (CheckIssue(PRESENCE_UNGUARDED, 1, column, PRESENCE_MESSAGE),)
    assert result.program is None


def test_a_comprehension_variable_shadows_the_guard_on_its_path(host: CelHost) -> None:
    expression = f"has({P}) && [record].all(record, !{P})"

    result = host.check(ScopeSlot.gate_requirement, expression)

    assert [(i.code, i.line, i.column) for i in result.issues] == [
        (PRESENCE_UNGUARDED, 1, expression.rindex(P) + 1)
    ]


def test_each_unguarded_read_is_refused_at_its_line_and_column(host: CelHost) -> None:
    result = host.check(ScopeSlot.gate_requirement, f"record.use_case.present\n  && !{P}\n  || {P}")

    assert [(issue.code, issue.line, issue.column) for issue in result.issues] == [
        (PRESENCE_UNGUARDED, 2, 7),
        (PRESENCE_UNGUARDED, 3, 6),
    ]


def _cases() -> list[Any]:
    document = yaml.safe_load((PRESENCE_DIR / "cases.yaml").read_text(encoding="utf-8"))
    return [
        pytest.param(document["scope"], ScopeSlot(document["slot"]), case, id=case["name"])
        for case in document["cases"]
    ]


_MESSAGES = {
    PRESENCE_UNGUARDED: PRESENCE_MESSAGE,
    PRESENCE_HAS_ON_REQUIRED: HAS_ON_REQUIRED_MESSAGE,
    PRESENCE_DYNAMIC_RECEIVER: DYNAMIC_RECEIVER_MESSAGE,
}


@pytest.mark.parametrize(("scope", "slot", "case"), _cases())
def test_a_shared_case_gives_its_verdict_on_check_and_eval(
    generated_profiles: Path, scope: str, slot: ScopeSlot, case: dict[str, Any]
) -> None:
    host = generated_host(generated_profiles, {slot: scope})
    expected = tuple(
        CheckIssue(code, line, column, _MESSAGES[code]) for code, line, column in case.get("refused", [])
    )

    result = host.check(slot, case["expression"])

    assert result.issues == expected
    assert (result.program is None) is bool(expected)
    if "activation" in case:
        assert result.program is not None
        program = host.program(scope, result.program)
        assert host.eval(program, case["activation"]) == Evaluation(case["value"], None)
