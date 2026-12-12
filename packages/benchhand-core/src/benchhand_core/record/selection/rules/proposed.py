# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A proposed candidate part (spec 013 FR-011; IR-066): a part the candidate introduces that no part record holds
yet. It is judged on its own declared evidence, its route, its material profile and its declared functions, and is
never reported as a missing part record. A part the candidate doesn't propose and the record doesn't hold is."""

from __future__ import annotations

from benchhand_contracts.models.record import manufacturing_selection_schema

from benchhand_core.record.selection.rules.context import PartView
from benchhand_core.record.selection.rules.results import CANDIDATE_PART, Judged, Outcome, constraint_result


def part_results(view: PartView) -> list[Judged]:
    """The `part` constraint: nothing for a part the record holds, not applicable for a proposed part, and
    unknown for a part with no record that the candidate doesn't propose, or one that is both."""
    pn = view.cpart.pn
    proposed: manufacturing_selection_schema.ProposedPart | None = view.cpart.proposed
    if proposed is None:
        if view.part is not None:
            return []
        return [
            constraint_result(CANDIDATE_PART, Outcome.unknown, f"{pn} has no design/parts/{pn}/part.yaml")
        ]
    if view.part is not None:
        reason = f"{pn} is proposed by the candidate, but design/parts/{pn}/part.yaml already declares it"
        return [constraint_result(CANDIDATE_PART, Outcome.unknown, reason)]
    reason = f"{pn} is proposed by the candidate, with no part record: judged on its own declared evidence"
    return [constraint_result(CANDIDATE_PART, Outcome.not_applicable, reason)]
