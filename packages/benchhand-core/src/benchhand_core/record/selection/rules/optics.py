# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The see-through constraint (spec 013 FR-012; contract `record/part`, transparency). The assessment does not
judge transparency: 0.3.0 has no transmission or haze threshold and no route is ruled out for it, so a part declared
transparent gets a result that says the constraint is not assessed and the user verifies it. That result is an
unknown, never a pass, and it is not mandatory, so it neither eliminates the candidate nor holds it back. A part
that names an optical function and states no transparency may or may not be see-through: that is a mandatory
unknown, as before."""

from __future__ import annotations

from benchhand_contracts.models.record import part_schema

from benchhand_core.record.selection.rules.context import PartView
from benchhand_core.record.selection.rules.results import SEE_THROUGH, Judged, Outcome, constraint_result

OPTICAL = "optical"
VERIFY = (
    "see-through is not assessed: the user verifies transparency. Check the supplier's light transmission and "
    "haze data, or pick a clear grade such as PMMA or PC"
)


def _function_names(*lists: object) -> set[str]:
    names: set[str] = set()
    for functions in lists:
        entries = functions.root if isinstance(functions, part_schema.Functions) else functions
        if isinstance(entries, list):
            names |= {entry.function.value for entry in entries}
    return names


def _declared(view: PartView) -> tuple[part_schema.Transparency | None, set[str]]:
    """The transparency and the function names the part declares: its record's, or its proposal's."""
    part, proposed = view.part, view.cpart.proposed
    if part is not None:
        intent = part.intent
        components = [c.functions for c in (intent.components or [])] if intent is not None else []
        return part.transparency, _function_names(intent.functions if intent else None, *components)
    if proposed is not None:
        return proposed.transparency, _function_names(proposed.functions)
    return None, set()


def _need(view: PartView) -> tuple[Outcome | None, str]:
    """None when the part is not see-through, else unknown when it may be, else pass (it must be)."""
    transparency, functions = _declared(view)
    if transparency is part_schema.Transparency.transparent:
        return Outcome.pass_, "is declared transparent"
    if transparency is None and OPTICAL in functions:
        return (
            Outcome.unknown,
            "names an optical function but states no transparency, so whether it must be see-through is unknown",
        )
    return None, ""


def see_through(view: PartView) -> list[Judged]:
    """The `see_through` constraint of the candidate part: nothing for a part that is not see-through, a
    non-mandatory unknown that hands the verdict to the user for one declared transparent, and a mandatory unknown
    for one that only names an optical function."""
    need, why = _need(view)
    pn = view.cpart.pn
    if need is None:
        return []
    if need is Outcome.unknown:
        return [constraint_result(SEE_THROUGH, Outcome.unknown, f"{pn} {why}")]
    return [constraint_result(SEE_THROUGH, Outcome.unknown, f"{pn} {why}; {VERIFY}", mandatory=False)]
