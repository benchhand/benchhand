# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The convergence study of a load case and its two checks, ``fea.strength`` and ``fea.stiffness`` (design-v8.7 §6
Static analysis: Convergence, Strength eligibility, Results; §2 Requirements; M3.17, bead bhn-ni4ib.18).

The solver provider solves one mesh size at a time (``solver/solve``, M3.16) and judges nothing. This module is the
core's judgement of the levels a load case was solved at:

- *Levels.* The first size is the part's bounding-box diagonal over 20, each next the last over 1.5, at most five
  (:func:`level_sizes`). The zone keeps its size in millimetres at every level.
- *Convergence.* A load case converges when the largest displacement and the largest von Mises stress outside the
  zone each change by less than 3 % of the later value between the last two levels (:func:`change`), and the last
  level's mesh, by its sha256, is one no earlier level was solved on: two solves of one mesh, at whatever nominal
  size, show no refinement. A level with no node outside the zone has no stress there, which is not a measured
  zero: it compares with another such level, so two refined levels that are both empty can still converge on their
  displacement, but never with a level that has a stress. The finest level's values are the reported ones. Five
  levels without that is ``fea.not_converged``.
- *Strength eligibility [C-06].* A converged stress is strength evidence only when the region outside the zone is
  not empty, keeps at least 10 % of the nodes on each of the two levels compared and at least 1,000 on the finest,
  and its peak lies farther than one coarse element (the first level's size) beyond the zone's edge
  (:func:`eligibility`). The peak's distance is the provider's ``peakClearanceMm``, a lower bound, so a stress
  without it is never eligible. These are the reference's kept-region and boundary-peak rules
  (``reference/skills/cad-analysis/tests/test_fea_stress.py``). The safety factor is the whole part's, so the zone,
  whose stress is never read, must also be shown not to govern: on the finest level every held and loaded feature's
  band, the nodes outside the zone within twice its distance of the feature's faces, must hold a node, and its
  largest stress must be at most ``BAND_SHARE``, 80 %, of the peak (:func:`zone_governs`). A stress that rises into
  a zone, as at the built-in end of a beam, and a solve with no bands, are ``zone_may_govern``. The bands can't see a
  notch wholly inside a zone, so each zone also has a separate assessment: the nominal stress of the part's sections
  through it, which the solver works out from the forces of the solve itself and the sections' areas and second
  moments (``SolverZoneSection``). A nominal stress leaves out a notch's concentration, so it is taken times the
  load case's ``kt``, or ``DEFAULT_KT``, 3, and must be below the peak (:func:`zone_section`): else
  ``zone_section_over``. A zone whose sections the solver couldn't judge, and a solve with no sections, are
  ``zone_section_unassessed``.
- *Results* (:func:`results`). Only a converged report sets ``measured``: ``fea.stiffness`` passes with its
  ``displacement`` in mm, and ``fea.strength``, when the stress is eligible and the material states
  ``strength_mpa``, has the ``safety_factor``, the strength over the stress, and fails below 1. Every other report,
  and a case that never reached a solve, gives both checks ``unknown`` with its code and no ``measured``. A
  requirement's own limit judges each value (§2), so a pass here says only that the part holds the load.

Each value's message, and the report, carries the model's label [C-31]. The report a check result holds is the
``solver/analysis`` report itself, with the values per level."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from benchhand_contracts.models.common.quantity_schema import Units
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMeasured,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.solver.analysis_schema import AnalysisCode, AnalysisReport

from benchhand_core.checks.expected import load_case_subject

__all__ = [
    "BAND_SHARE",
    "CRITERION_PCT",
    "DEFAULT_EXCLUDE_MM",
    "DEFAULT_KT",
    "LABEL",
    "MAX_LEVELS",
    "STIFFNESS",
    "STRENGTH",
    "Band",
    "Level",
    "Study",
    "ZoneSection",
    "change",
    "eligibility",
    "level_sizes",
    "results",
    "unknown_results",
    "zone_governs",
    "zone_section",
]

STRENGTH: Final = "fea.strength"
STIFFNESS: Final = "fea.stiffness"
LABEL: Final = "homogeneous solid model; infill and orientation not modelled"
MAX_LEVELS: Final = 5
FIRST_DIVISOR: Final = 20.0
REFINE: Final = 1.5
CRITERION_PCT: Final = 3.0
DEFAULT_EXCLUDE_MM: Final = 5.0
KEPT_SHARE: Final = 0.1
KEPT_NODES: Final = 1000
BAND_SHARE: Final = 0.8
"""The most a feature's band may carry, as a share of the peak, for the zone round it to be shown not to govern: a
stress that falls by over a fifth from the zone's edge to the peak is not rising into the zone."""
DEFAULT_KT: Final = 3.0
"""The stress concentration factor a zone's nominal section stress is taken times when the load case declares none:
a hole's in a wide plate, and above a shoulder fillet's or a shallow groove's of a reasonable radius (Peterson). A
sharper notch than that needs a declared ``kt``."""
OVER: Final = "zone_section_over"
UNASSESSED: Final = "zone_section_unassessed"
NOT_CONVERGED: Final = "fea.not_converged"
INELIGIBLE: Final = "fea.strength_ineligible"
MATERIAL_MISSING: Final = "fea.material_missing"


def level_sizes(diagonal_mm: float) -> list[float]:
    """The target element size of each level, coarsest first: the diagonal over 20, then each over 1.5."""
    first = diagonal_mm / FIRST_DIVISOR
    return [first / REFINE**index for index in range(MAX_LEVELS)]


@dataclass(frozen=True)
class Band:
    """The band just outside the zone round one held or loaded feature: its nodes outside the zone within twice the
    zone's distance of the feature's faces, and the largest stress among them, None when it has none."""

    feature: str
    nodes: int
    max_von_mises_mpa: float | None

    def as_json(self) -> dict[str, object]:
        value: dict[str, object] = {"feature": self.feature, "nodes": self.nodes}
        if self.max_von_mises_mpa is not None:
            value["max_von_mises_mpa"] = self.max_von_mises_mpa
        return value


@dataclass(frozen=True)
class ZoneSection:
    """The solver's assessment of the sections through the zone round one held or loaded feature: the pieces of
    cuts it judged, their largest nominal von Mises stress and the piece that gave it, or why it judged none."""

    feature: str
    cuts: int
    nominal_mpa: float | None
    cut: dict[str, Any] | None = None
    unassessed: str | None = None

    def as_json(self) -> dict[str, object]:
        value: dict[str, object] = {"feature": self.feature, "cuts": self.cuts}
        if self.nominal_mpa is not None:
            value["nominal_mpa"] = self.nominal_mpa
        if self.cut is not None:
            value["cut"] = self.cut
        if self.unassessed is not None:
            value["unassessed"] = self.unassessed
        return value


@dataclass(frozen=True)
class Level:
    """One level's solve: its size, the nodes, the largest displacement, the largest stress outside the zone (None
    when no node lies outside it), the nodes outside the zone, the peak's clearance from the zone's faces, the
    sha256 of the mesh it was solved on, None when it isn't known, so the level refines nothing, the band of each
    held and loaded feature, None when the solve gave none, and the assessment of the sections through each one's
    zone, None when the solve gave none."""

    size_mm: float
    nodes: int
    max_displacement_mm: float
    max_von_mises_mpa: float | None
    nodes_outside_zone: int
    peak_clearance_mm: float | None = None
    mesh_sha256: str | None = None
    bands: tuple[Band, ...] | None = None
    sections: tuple[ZoneSection, ...] | None = None

    def as_json(self, number: int) -> dict[str, object]:
        return {
            "level": number,
            "size_mm": self.size_mm,
            "nodes": self.nodes,
            "max_displacement_mm": self.max_displacement_mm,
            "max_von_mises_mpa": self.max_von_mises_mpa or 0.0,
            "nodes_outside_zone": self.nodes_outside_zone,
        }


def _pct(before: float, after: float) -> float:
    """The change from ``before`` to ``after`` in percent of ``after``; from a value to zero, 100."""
    if after == before:
        return 0.0
    base = abs(after) if after != 0 else abs(before)
    return abs(after - before) / base * 100.0


def _stress_pct(before: float | None, after: float | None) -> float:
    """The stress's change: none between two levels with no stress outside the zone, and 100 % when only one of
    them has one, a measured zero included, so a region that empties or fills between levels never converges."""
    if before is None and after is None:
        return 0.0
    if before is None or after is None:
        return 100.0
    return _pct(before, after)


def change(before: Level, after: Level) -> dict[str, float]:
    """How much each tracked value changed from ``before`` to ``after``, in percent of the later one
    (:func:`_stress_pct`)."""
    return {
        "displacement_pct": _pct(before.max_displacement_mm, after.max_displacement_mm),
        "stress_pct": _stress_pct(before.max_von_mises_mpa, after.max_von_mises_mpa),
    }


def _refined(levels: Sequence[Level]) -> bool:
    """Whether the last level was solved on a mesh of known sha256 that no earlier level was solved on."""
    last = levels[-1].mesh_sha256
    return last is not None and all(each.mesh_sha256 != last for each in levels[:-1])


def _converged(levels: Sequence[Level]) -> bool:
    if len(levels) < 2 or not _refined(levels):
        return False
    found = change(levels[-2], levels[-1])
    return found["displacement_pct"] < CRITERION_PCT and found["stress_pct"] < CRITERION_PCT


def _share(level: Level) -> float:
    return level.nodes_outside_zone / level.nodes if level.nodes else 0.0


def zone_governs(bands: Sequence[Band] | None, features: Sequence[str], peak: float) -> bool:
    """Whether the zone may govern the part's strength: unless ``bands`` holds a band of each of ``features``, of
    those features alone, each with a node and a stress at most ``BAND_SHARE`` of ``peak``."""
    if not bands or {each.feature for each in bands} != set(features):
        return True
    return any(
        each.nodes <= 0 or each.max_von_mises_mpa is None or each.max_von_mises_mpa > BAND_SHARE * peak
        for each in bands
    )


def zone_section(
    sections: Sequence[ZoneSection] | None, features: Sequence[str], peak: float, kt: float | None
) -> str | None:
    """Why the zones' sections don't show that no zone governs, or None when they do: ``zone_section_unassessed``
    unless ``sections`` holds one of each of ``features``, of those alone, each with a nominal stress, and a factor
    ``kt`` is known; ``zone_section_over`` when a nominal stress times ``kt`` isn't below ``peak``."""
    if not sections or kt is None or {each.feature for each in sections} != set(features):
        return UNASSESSED
    if any(each.nominal_mpa is None or each.unassessed is not None for each in sections):
        return UNASSESSED
    if any(each.nominal_mpa is not None and each.nominal_mpa * kt >= peak for each in sections):
        return OVER
    return None


def eligibility(
    levels: Sequence[Level], exclude_mm: float, features: Sequence[str], kt: float = DEFAULT_KT
) -> dict[str, object]:
    """Whether the finest level's stress is strength evidence [C-06], with the share of its nodes outside the zone
    and the bands of the held and loaded ``features``: ``region_empty`` when none lies outside it, ``region_small``
    below 10 % on either of the last two levels or below 1,000 nodes on the finest, ``peak_at_zone_edge`` when the
    peak's clearance, a lower bound, is within one coarse element of the zone's edge or unknown, and
    ``zone_may_govern`` when the bands don't show that no zone governs (:func:`zone_governs`), and a zone's
    ``zone_section_over`` or ``zone_section_unassessed`` when its sections times ``kt`` don't (:func:`zone_section`)."""
    finest = levels[-1]
    value: dict[str, object] = {"eligible": False, "kept_fraction": _share(finest)}
    if finest.bands:
        value["bands"] = [each.as_json() for each in finest.bands]
    if finest.sections:
        value["kt"] = kt
        value["sections"] = [each.as_json() for each in finest.sections]
    if finest.nodes_outside_zone == 0 or finest.max_von_mises_mpa is None:
        return {**value, "reason": "region_empty"}
    compared = levels[-2:]
    if any(_share(each) < KEPT_SHARE for each in compared) or finest.nodes_outside_zone < KEPT_NODES:
        return {**value, "reason": "region_small"}
    edge = exclude_mm + levels[0].size_mm
    if finest.peak_clearance_mm is None or finest.peak_clearance_mm <= edge:
        return {**value, "reason": "peak_at_zone_edge"}
    if zone_governs(finest.bands, features, finest.max_von_mises_mpa):
        return {**value, "reason": "zone_may_govern"}
    reason = zone_section(finest.sections, features, finest.max_von_mises_mpa, kt)
    if reason is not None:
        return {**value, "reason": reason}
    return {**value, "eligible": True}


@dataclass
class Study:
    """The levels of one load case as they are solved: its part, its id, its zone, the strength the safety factor
    is judged against, or None when the material states none, and the stress concentration factor its zones'
    nominal section stresses are taken times."""

    part: str
    load_case: str
    exclude_mm: float
    features: Sequence[str]
    strength_mpa: float | None
    levels: list[Level]
    kt: float = DEFAULT_KT

    def done(self) -> bool:
        """Whether the study can stop: converged, or the levels ran out."""
        return _converged(self.levels) or len(self.levels) >= MAX_LEVELS

    def _base(self) -> dict[str, object]:
        value: dict[str, object] = {
            "part": self.part,
            "load_case": self.load_case,
            "label": LABEL,
            "levels": [each.as_json(number) for number, each in enumerate(self.levels, 1)],
            "zone": {"exclude_mm": self.exclude_mm, "features": list(self.features)},
        }
        if len(self.levels) >= 2:
            value["convergence"] = change(self.levels[-2], self.levels[-1])
        return value

    def failed(self, code: str) -> AnalysisReport:
        """The report of a study a mesh, a run, a bound or a load check stopped, with ``code``."""
        return AnalysisReport.model_validate({**self._base(), "status": "failed", "code": code})

    def report(self, loads: Sequence[dict[str, object]], reaction_n: Sequence[float]) -> AnalysisReport:
        """The report once :meth:`done`: converged, with the finest level's values, the loads and the reaction, or
        ``fea.not_converged`` with the values per level and neither value."""
        if not _converged(self.levels):
            return AnalysisReport.model_validate(
                {**self._base(), "status": "not_converged", "code": NOT_CONVERGED}
            )
        finest = self.levels[-1]
        eligible = eligibility(self.levels, self.exclude_mm, self.features, self.kt)
        value = {
            **self._base(),
            "status": "converged",
            "loads": list(loads),
            "reaction_n": list(reaction_n),
            "eligibility": eligible,
            "displacement_mm": finest.max_displacement_mm,
        }
        stress = finest.max_von_mises_mpa
        if eligible["eligible"] and self.strength_mpa is not None and stress:
            value["safety_factor"] = self.strength_mpa / stress
        return AnalysisReport.model_validate(value)


def _result(
    check: str, subject: str, status: CheckResultStatus, message: str, **fields: object
) -> CheckResult:
    """A result of ``check`` on ``subject``; ``fields`` may give its ``code``, the reason, its ``measured`` and its analysis
    ``report``, which it holds as JSON."""
    report = fields.get("report")
    return CheckResult.model_validate(
        {
            "milestone": CheckResultMilestone.build,
            "check": check,
            "subject": subject,
            "status": status,
            "reason": getattr(fields.get("code"), "value", fields.get("code")),
            "measured": fields.get("measured"),
            "message": message,
            "report": report.model_dump(mode="json", exclude_none=True)
            if isinstance(report, AnalysisReport)
            else None,
        }
    )


def unknown_results(
    pn: str, case: str, code: str | AnalysisCode, why: str, report: AnalysisReport | None = None
) -> list[CheckResult]:
    """Both checks of the case ``unknown`` with ``code``, a report's or one before any solve, saying ``why``, and no
    ``measured``."""
    subject = load_case_subject(pn, case)
    message = f"{subject} has no measured value: {why}"[:4000]
    unknown = CheckResultStatus.unknown
    return [
        _result(check, subject, unknown, message, code=code, report=report) for check in (STRENGTH, STIFFNESS)
    ]


def _levels_text(report: AnalysisReport) -> str:
    return "; ".join(
        f"level {each.level} at {each.size_mm:.4g} mm: {each.max_displacement_mm:.4g} mm, "
        f"{each.max_von_mises_mpa:.4g} MPa"
        for each in report.levels
    )


def results(report: AnalysisReport, strength_mpa: float | None) -> list[CheckResult]:
    """``fea.strength`` and ``fea.stiffness`` of the case ``report`` is of. Only a converged report sets
    ``measured``; any other gives both ``unknown`` with its code and its values per level."""
    pn, case = report.part, report.load_case
    if report.status.value != "converged" or report.displacement_mm is None:
        why = f"the solve is {report.status.value} ({_levels_text(report) or 'no level ran'})"
        return unknown_results(pn, case, report.code or NOT_CONVERGED, why, report)
    subject = load_case_subject(pn, case)
    stiffness = _result(
        STIFFNESS,
        subject,
        CheckResultStatus.pass_,
        f"{subject}: largest displacement {report.displacement_mm:.4g} mm, converged over "
        f"{len(report.levels)} levels ({LABEL})",
        measured=CheckResultMeasured(quantity="displacement", value=report.displacement_mm, unit=Units.mm),
        report=report,
    )
    return [_strength(report, subject, strength_mpa), stiffness]


def _strength(report: AnalysisReport, subject: str, strength_mpa: float | None) -> CheckResult:
    finest = report.levels[-1]
    unknown = CheckResultStatus.unknown
    if strength_mpa is None:
        message = f"{subject}: the material states no strength_mpa, so no safety factor is judged"
        return _result(STRENGTH, subject, unknown, message, code=MATERIAL_MISSING, report=report)
    why = _ineligible(report)
    if report.safety_factor is None or why is not None:
        message = (
            f"{subject}: the converged stress of {finest.max_von_mises_mpa:.4g} MPa outside the "
            f"{report.zone.exclude_mm:g} mm zone isn't strength evidence for the whole part ({why or 'unknown'}), "
            f"so no safety factor is credited{_bands_text(report)}{_sections_text(report)}"
        )
        return _result(STRENGTH, subject, unknown, message, code=INELIGIBLE, report=report)
    factor = report.safety_factor
    status = CheckResultStatus.fail if factor < 1 else CheckResultStatus.pass_
    message = (
        f"{subject}: safety factor {factor:.4g}, {strength_mpa:g} MPa over the largest von Mises stress "
        f"{finest.max_von_mises_mpa:.4g} MPa outside the {report.zone.exclude_mm:g} mm zone, which no zone "
        f"governs{_bands_text(report)}{_sections_text(report)} ({LABEL})"
    )
    measured = CheckResultMeasured(quantity="safety_factor", value=factor, unit=Units.dimensionless)
    return _result(STRENGTH, subject, status, message, measured=measured, report=report)


def _ineligible(report: AnalysisReport) -> str | None:
    """Why the report's stress isn't whole-part strength evidence, or None when it is. The bands are judged again from
    the report itself, so a report that claims eligibility without the bands that show it, such as one a part cache
    kept from before they were read, gets no credit."""
    eligible = report.eligibility
    if eligible is None:
        return "unknown"
    if not eligible.eligible:
        return eligible.reason.value if eligible.reason is not None else "unknown"
    peak = report.levels[-1].max_von_mises_mpa
    bands = [Band(each.feature, each.nodes, each.max_von_mises_mpa) for each in eligible.bands or ()]
    if zone_governs(bands, report.zone.features, peak):
        return "zone_may_govern"
    return zone_section(_report_sections(report), report.zone.features, peak, eligible.kt)


def _report_sections(report: AnalysisReport) -> list[ZoneSection]:
    eligible = report.eligibility
    return [
        ZoneSection(
            each.feature,
            each.cuts,
            each.nominal_mpa,
            each.cut.model_dump(mode="json") if each.cut is not None else None,
            each.unassessed,
        )
        for each in (eligible.sections if eligible is not None else None) or ()
    ]


def _sections_text(report: AnalysisReport) -> str:
    """Each zone's nominal section stress times the factor beside the peak it must be below, and the piece of a cut
    that gave it, or why a zone's sections weren't judged; nothing when the report has none."""
    eligible = report.eligibility
    sections = _report_sections(report)
    if eligible is None or not sections:
        return ""
    kt, peak = eligible.kt or DEFAULT_KT, report.levels[-1].max_von_mises_mpa
    shown = "; ".join(_section_text(each, kt) for each in sections)
    return f"; the nominal stress of the sections through each zone, times kt {kt:g}, against the peak {peak:.4g} MPa: {shown}"


def _section_text(section: ZoneSection, kt: float) -> str:
    if section.nominal_mpa is None or section.cut is None:
        return f"{section.feature} not judged ({section.unassessed or 'no section'})"
    cut = section.cut
    return (
        f"{section.feature} {section.nominal_mpa:.4g} MPa, {section.nominal_mpa * kt:.4g} MPa times kt, at the cut "
        f"across {cut['axis']} at {cut['at_mm']:.4g} mm of {cut['area_mm2']:.4g} mm²"
    )


def _bands_text(report: AnalysisReport) -> str:
    """The bands' stresses beside the share of the peak each may carry, or nothing when the report has none."""
    bands = report.eligibility.bands if report.eligibility is not None else None
    if not bands:
        return ""
    shown = ", ".join(
        f"{each.feature} {each.max_von_mises_mpa:.4g} MPa"
        if each.max_von_mises_mpa is not None
        else f"{each.feature} no node"
        for each in bands
    )
    limit = BAND_SHARE * report.levels[-1].max_von_mises_mpa
    return f"; just outside each zone: {shown}, against {BAND_SHARE:.0%} of the peak, {limit:.4g} MPa"
