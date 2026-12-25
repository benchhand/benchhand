# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The infill suggestion of an FDM part (design-v8.8 M6.5c, bead bhn-bn3w.9.17).

For each made FDM part with a converged load case that a requirement's limit judges, the lowest of 15, 25, 40, 60 and
100 % whose scaled safety factor still meets the limit. The scaled factor is ``fea.strength``'s converged solid figure
times (infill / 100) to the power 1.5, a Gibson-Ashby scaling that is not validated for FDM, so every suggestion is
labelled so.

- *Converged.* A case counts only when its ``fea.strength`` result holds a ``measured`` safety factor, which only a
  converged, strength-eligible report sets (:mod:`benchhand_core.checks.fea`). A case with none, whatever the reason,
  gives no suggestion: it is left out, never read as zero.
- *Judged.* A case counts only when a requirement of ``quantity = "safety_factor"`` with a ``limit.min`` in a ratio
  unit names its ``fea.strength`` pair in ``verified_by``. Of several, the largest minimum judges.
- *Part.* The part's infill is the highest of its cases' lowest, so it meets every limit; when any case has none, no
  infill meets the limit.

The suggestion reads results and gives a document. It is never a check result, never ``measured`` and never credit:
no check reads it and nothing here touches ``checks.json``."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Final

from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.process.fdm_schema import (
    FdmInfillCase,
    FdmInfillOutcome,
    FdmInfillPct,
    FdmInfillSuggestion,
)
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.project.requirements_schema import ProjectRequirement, RequirementsFile
from benchhand_contracts.quantity import unit_entry

from benchhand_core.checks.expected import load_case_subject, made_parts

__all__ = [
    "EXPONENT",
    "INFILL_CHECK",
    "LABEL",
    "NONE_MEETS",
    "STEPS",
    "lowest",
    "scaled",
    "suggestions",
]

STEPS: Final = (15, 25, 40, 60, 100)
"""The infills offered, in percent, lowest first."""
EXPONENT: Final = 1.5
LABEL: Final = "suggestion; unvalidated scaling"
NONE_MEETS: Final = "no infill meets the limit"
INFILL_CHECK: Final = "fdm.infill_suggestion"
"""What a ``verified_by`` pair would name to cite the suggestion: it is no check, so the ``references`` check fails it."""
_STRENGTH: Final = "fea.strength"
_QUANTITY: Final = "safety_factor"
_FDM: Final = "fdm"


def scaled(solid: float, pct: int) -> float:
    """The safety factor at ``pct`` % infill, from the solid's: ``solid`` times (``pct`` / 100) to the power 1.5."""
    return solid * (pct / 100) ** EXPONENT


def lowest(solid: float, limit_min: float) -> int | None:
    """The lowest of :data:`STEPS` whose scaled safety factor is at least ``limit_min``, None when none is."""
    return next((pct for pct in STEPS if scaled(solid, pct) >= limit_min), None)


def _solid(results: Sequence[CheckResult], subject: str) -> float | None:
    """The converged solid safety factor of the case ``subject``: ``fea.strength``'s measured value there, None
    when the result has none, or it isn't a positive finite safety factor."""
    for each in results:
        if each.check != _STRENGTH or each.subject != subject:
            continue
        measured = each.measured
        if measured is None or measured.quantity != _QUANTITY:
            return None
        return measured.value if math.isfinite(measured.value) and measured.value > 0 else None
    return None


def _minimum(requirement: ProjectRequirement) -> float | None:
    """The minimum safety factor ``requirement`` asks as a ratio (``dimensionless``), None unless it is of
    ``safety_factor`` with a ``min`` in a ratio unit; a limit in percent is converted first."""
    limit = requirement.limit
    if requirement.quantity != _QUANTITY or limit is None or limit.min is None:
        return None
    entry = unit_entry(limit.unit.value)
    if entry is None or entry.dimension != "ratio" or not math.isfinite(limit.min):
        return None
    minimum = limit.min * entry.factor + entry.offset
    return minimum if math.isfinite(minimum) else None


def _judge(requirements: RequirementsFile | None, subject: str) -> tuple[str, float] | None:
    """The requirement that judges the case ``subject`` and its minimum: of those that verify ``fea.strength`` on it,
    the largest minimum, the lowest id among equals."""
    if requirements is None:
        return None
    found: list[tuple[str, float]] = []
    for req_id, requirement in sorted(requirements.root.items()):
        named = any(
            pair.check == _STRENGTH and pair.subject == subject for pair in requirement.verified_by or []
        )
        limit = _minimum(requirement) if named else None
        if limit is not None:
            found.append((req_id, limit))
    return max(found, key=lambda each: each[1], default=None)


def _cases(
    pn: str, part: PartFile, results: Sequence[CheckResult], requirements: RequirementsFile | None
) -> list[FdmInfillCase]:
    cases = []
    for case in part.load_case or []:
        subject = load_case_subject(pn, case.id)
        solid = _solid(results, subject)
        judge = _judge(requirements, subject)
        if solid is None or judge is None:
            continue
        pct = lowest(solid, judge[1])
        cases.append(
            FdmInfillCase(
                load_case=case.id,
                requirement=judge[0],
                solid_safety_factor=solid,
                limit_min=judge[1],
                infill_pct=None if pct is None else FdmInfillPct(pct),
            )
        )
    return cases


def _suggestion(pn: str, cases: Sequence[FdmInfillCase]) -> FdmInfillSuggestion:
    found = [each.infill_pct for each in cases]
    if any(each is None for each in found):
        outcome, pct = FdmInfillOutcome.no_infill_meets_the_limit, None
        message = f"{pn}: {NONE_MEETS} ({LABEL})"
    else:
        pct = max((each for each in found if each is not None), key=lambda each: each.value)
        outcome = FdmInfillOutcome.suggested
        message = f"{pn}: {pct.value} % infill meets the limit of every converged load case ({LABEL})"
    return FdmInfillSuggestion(
        label=LABEL, outcome=outcome, infill_pct=pct, message=message, cases=list(cases)
    )


def suggestions(
    parts: Mapping[str, PartFile],
    requirements: RequirementsFile | None,
    results: Mapping[str, Sequence[CheckResult]],
) -> dict[str, FdmInfillSuggestion]:
    """The suggestion of each made FDM part of ``parts`` with a converged load case that a requirement judges, by
    part number. ``results`` are the build's FEA results by part number; a part with none, or none converged, has
    no entry."""
    found: dict[str, FdmInfillSuggestion] = {}
    for pn, part in made_parts(parts):
        if part.process != _FDM:
            continue
        cases = _cases(pn, part, results.get(pn, ()), requirements)
        if cases:
            found[pn] = _suggestion(pn, cases)
    return found
