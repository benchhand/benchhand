# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The presence lint of CelHost.check (spec 002, FR-031), in the narrow form that spec 013's selection-currency fact
needs: `presence.LINTED_FIELDS`. A typed read of the absent optional fact gives false, so an unguarded negated read
would pass; the lint refuses each read no has() of its own path decides."""

from __future__ import annotations

import pytest
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost, CheckIssue
from benchhand_core.cel.findings import PRESENCE_UNGUARDED
from benchhand_core.cel.host import PRESENCE_MESSAGE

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
        (f"has({P}) && [record.selection].all(record, !record.current)", "record.current"),
    ],
)
def test_a_read_no_has_of_its_own_path_decides_is_refused(host: CelHost, expression: str, read: str) -> None:
    """Each is refused at the read's first identifier: `read` is the first occurrence of its text, with a leading
    `!` skipped."""
    column = expression.index(read) + 1 + read.startswith("!")

    result = host.check(ScopeSlot.gate_requirement, expression)

    assert result.issues == (CheckIssue(PRESENCE_UNGUARDED, 1, column, PRESENCE_MESSAGE),)
    assert result.program is None


def test_each_unguarded_read_is_refused_at_its_line_and_column(host: CelHost) -> None:
    result = host.check(ScopeSlot.gate_requirement, f"record.use_case.present\n  && !{P}\n  || {P}")

    assert [(issue.code, issue.line, issue.column) for issue in result.issues] == [
        (PRESENCE_UNGUARDED, 2, 7),
        (PRESENCE_UNGUARDED, 3, 6),
    ]
