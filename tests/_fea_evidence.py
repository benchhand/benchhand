# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a build's ``fea.strength`` and ``fea.stiffness`` results of one load case must hold for their outcome to count
as evidence (design-v8.7 §6 Static analysis: Convergence, Strength eligibility, Results; M3.18, bead bhn-ni4ib.19).

The wheel cases of ``tests/test_release_providers.py`` judge the lamp's build with :func:`fea_faults`, which reads the
rows of its ``checks.json`` and trusts neither their status nor their report's: it recomputes the convergence from
the report's levels, here and not with the core's own function, and checks each measured value against the report.

- A report ``not_converged`` ran all five levels, and both results are ``unknown`` with ``fea.not_converged`` and no
  ``measured``.
- A report ``converged`` has at least two levels, and the largest displacement and the largest stress outside the
  zone each changed by less than 3 % of the later value between its last two. ``fea.stiffness`` measures the
  finest level's displacement in mm, and passes or fails only with the limit of a requirement that judged it; with
  none it is ``unknown`` with ``limit.missing`` (bead bhn-s25t2). ``fea.strength`` is never ``pass``: FEA reads no stress inside the exclusion
  zones, so it credits only the region outside them (bead bhn-1n1pz). When the stress is eligible, the report's
  ``regional_safety_factor`` is the material's strength over the finest level's stress, and the report holds no
  whole-part ``safety_factor``: below 1 the result is ``fail`` with that factor measured, and otherwise ``unknown``
  with ``fea.strength_regional`` and no ``measured``. An ineligible stress, or an eligible one the core withholds on
  other evidence, is ``unknown`` with ``fea.strength_ineligible`` and no ``measured``.
- Any other report, a failed solve included, is a fault.

Each row must match the published ``process/check-result`` schema and its report ``solver/analysis``, so a
converged report holds at least one load check and a three-component reaction, and an explicit ``measured: null`` is
refused, not read as an omitted one. An eligible stress must be one the report's levels substantiate: at least
1,000 nodes outside the zone on the finest level, at least 10 % of the nodes outside it on each of the last two, and
the finest's share as ``kept_fraction``. The peak's clearance from the zone's edge isn't in the report, so the core's
``peak_at_zone_edge`` is taken on trust. A judged strength's verdict is the recomputed regional factor's, ``fail``
below 1, before the stated factor is compared with it within the tolerance, so no rounding turns a failure into an
``unknown``.

Each fault is a pair: the check it is of, or ``report`` for the report both share, and its name."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, TypeGuard

from benchhand_contracts import violations

STRENGTH = "fea.strength"
STIFFNESS = "fea.stiffness"
MAX_LEVELS = 5
REFINE = 1.5
CRITERION_PCT = 3.0
KEPT_SHARE = 0.1
KEPT_NODES = 1000
CHECK_RESULT = "https://benchhand.dev/contracts/process/check-result.schema.json"
ANALYSIS = "https://benchhand.dev/contracts/solver/analysis.schema.json"
REL = 1e-9
"""The relative tolerance of a value the report states against the one recomputed from it."""

Fault = tuple[str, str]


def _number(value: object) -> TypeGuard[float]:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _close(stated: object, expected: float) -> bool:
    return _number(stated) and math.isclose(stated, expected, rel_tol=REL, abs_tol=REL)


def _pct(before: float, after: float) -> float:
    if after == before:
        return 0.0
    return abs(after - before) / (abs(after) if after else abs(before)) * 100.0


def _stress(level: Mapping[str, Any]) -> float | None:
    """The level's stress outside the zone, or None when no node lies outside it (the report writes that as 0)."""
    return float(level["max_von_mises_mpa"]) if level["nodes_outside_zone"] else None


def _changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, float]:
    """The change of each tracked value between two levels, in percent of the later one: the stress's is none
    between two levels with no node outside the zone, and 100 % when only one of them has one."""
    earlier, later = _stress(before), _stress(after)
    if earlier is None or later is None:
        stress = 0.0 if earlier is later else 100.0
    else:
        stress = _pct(earlier, later)
    displacement = _pct(float(before["max_displacement_mm"]), float(after["max_displacement_mm"]))
    return {"displacement_pct": displacement, "stress_pct": stress}


def _level_faults(report: Mapping[str, Any]) -> list[Fault]:
    levels = report.get("levels") or []
    faults: list[Fault] = []
    if [each.get("level") for each in levels] != list(range(1, len(levels) + 1)) or len(levels) > MAX_LEVELS:
        faults.append(("report", "levels_misnumbered"))
    sizes = [each.get("size_mm") for each in levels]
    if not all(_close(later, earlier / REFINE) for earlier, later in zip(sizes, sizes[1:], strict=False)):
        faults.append(("report", "levels_not_refined"))
    if len(levels) >= 2:
        stated = report.get("convergence") or {}
        recomputed = _changes(levels[-2], levels[-1])
        if not all(_close(stated.get(name), value) for name, value in recomputed.items()):
            faults.append(("report", "convergence_misreported"))
    return faults


def _row(row: Mapping[str, Any]) -> tuple[object, object, bool]:
    """The row's status, its reason, and whether it holds a ``measured``, even a null one."""
    return row.get("status"), row.get("reason"), "measured" in row


def _measured_faults(check: str, measured: object, quantity: str, unit: str, value: object) -> list[Fault]:
    if not isinstance(measured, Mapping):
        return [(check, "measured_missing")]
    if (measured.get("quantity"), measured.get("unit")) != (quantity, unit):
        return [(check, "measured_quantity_or_unit")]
    if not _number(value) or not _close(measured.get("value"), value):
        return [(check, "measured_disagrees_with_report")]
    return []


def _not_converged_faults(report: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]]) -> list[Fault]:
    faults: list[Fault] = []
    if len(report.get("levels") or []) != MAX_LEVELS:
        faults.append(("report", "levels_not_exhausted"))
    if report.get("code") != "fea.not_converged":
        faults.append(("report", "code"))
    for check, row in rows.items():
        if _row(row) != ("unknown", "fea.not_converged", False):
            faults.append((check, "not_unknown_not_converged"))
    return faults


def _stiffness_faults(report: Mapping[str, Any], row: Mapping[str, Any]) -> list[Fault]:
    finest = report["levels"][-1]
    stated = report.get("displacement_mm")
    faults: list[Fault] = []
    if not _close(stated, float(finest["max_displacement_mm"])):
        faults.append(("report", "displacement_misreported"))
    outcome = (row.get("status"), row.get("reason"))
    if outcome in {("pass", None), ("fail", None)} and row.get("limit") is None:
        faults.append((STIFFNESS, "judged_without_limit"))
    elif outcome not in {("pass", None), ("fail", None), ("unknown", "limit.missing")}:
        faults.append((STIFFNESS, "status_unexpected"))
    return faults + _measured_faults(STIFFNESS, row.get("measured"), "displacement", "mm", stated)


def _share(level: Mapping[str, Any]) -> float:
    return level["nodes_outside_zone"] / level["nodes"]


def _eligibility_substantiated(levels: list[Mapping[str, Any]], eligibility: Mapping[str, Any]) -> bool:
    """Whether the levels bear out an eligible stress: the core's node and share bounds (``checks/fea.py``
    ``eligibility``), and the finest level's share as ``kept_fraction``."""
    finest = levels[-1]
    return (
        finest["nodes_outside_zone"] >= KEPT_NODES
        and all(_share(each) >= KEPT_SHARE for each in levels[-2:])
        and _close(eligibility.get("kept_fraction"), _share(finest))
    )


def _strength_faults(report: Mapping[str, Any], row: Mapping[str, Any], strength_mpa: float) -> list[Fault]:
    """A strength withheld as ``fea.strength_ineligible`` with no ``measured`` is never false credit, whatever the
    report's eligibility says: the core may withhold it on evidence the eligibility doesn't show. A ``pass`` is always
    false credit, and so is a report with a whole-part ``safety_factor``. A judged one needs an eligible report its
    levels substantiate, whose regional safety factor is the strength over the finest level's stress, and the verdict
    that recomputed factor gives: ``fail`` with it measured below 1, else ``unknown`` with ``fea.strength_regional``
    and no ``measured``."""
    if _row(row) == ("unknown", "fea.strength_ineligible", False):
        return []
    if row.get("status") == "pass" or "safety_factor" in report:
        return [(STRENGTH, "whole_part_credited")]
    eligibility = report.get("eligibility") or {}
    factor = report.get("regional_safety_factor")
    if eligibility.get("eligible") is not True or not _number(factor):
        return [(STRENGTH, "judged_without_eligibility")]
    if not _eligibility_substantiated(report["levels"], eligibility):
        return [("report", "eligibility_unsubstantiated")]
    stress = _stress(report["levels"][-1])
    recomputed = strength_mpa / stress if stress else None
    if recomputed is None or not _close(factor, recomputed):
        return [("report", "safety_factor_misreported")]
    if recomputed >= 1:
        regional = _row(row) == ("unknown", "fea.strength_regional", False)
        return [] if regional else [(STRENGTH, "status_disagrees_with_safety_factor")]
    faults: list[Fault] = []
    if (row.get("status"), row.get("reason")) != ("fail", None):
        faults.append((STRENGTH, "status_disagrees_with_safety_factor"))
    return faults + _measured_faults(STRENGTH, row.get("measured"), "safety_factor", "dimensionless", factor)


def _converged_faults(
    report: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]], strength_mpa: float
) -> list[Fault]:
    levels = report.get("levels") or []
    if len(levels) < 2:
        return [("report", "levels_too_few")]
    faults: list[Fault] = []
    if any(value >= CRITERION_PCT for value in _changes(levels[-2], levels[-1]).values()):
        faults.append(("report", "change_not_under_criterion"))
    faults += _stiffness_faults(report, rows[STIFFNESS])
    return faults + _strength_faults(report, rows[STRENGTH], strength_mpa)


def fea_faults(rows: Mapping[str, Mapping[str, Any]], strength_mpa: float) -> list[Fault]:
    """Each fault of ``rows``, the two ``fea.*`` results of one load case by check id, with ``strength_mpa`` the
    material's strength; none when their outcome is evidence."""
    if sorted(rows) != [STIFFNESS, STRENGTH]:
        return [("report", "checks")]
    report = rows[STRENGTH].get("report") or {}
    if rows[STIFFNESS].get("report") != report:
        return [("report", "reports_differ")]
    refused = [(check, "schema") for check, row in sorted(rows.items()) if violations(CHECK_RESULT, row)]
    if violations(ANALYSIS, report):
        refused.append(("report", "schema"))
    if refused:
        return refused
    faults = _level_faults(report)
    status = report.get("status")
    if status == "not_converged":
        return faults + _not_converged_faults(report, rows)
    if status == "converged":
        return faults + _converged_faults(report, rows, strength_mpa)
    return [*faults, ("report", f"status_{status}")]
