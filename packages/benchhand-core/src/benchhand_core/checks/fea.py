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
  levels without that is ``fea.not_converged``, and so is a ladder stopped before a level whose predicted nodes
  pass :data:`NODE_BUDGET` (bead bhn-6tdl8); the report's ``stopped`` says which.
- *Strength eligibility [C-06].* A converged stress is evidence of the strength of the region it was read in, the
  part outside the zone, only when that region is not empty, keeps at least 10 % of the nodes on each of the two
  levels compared and at least 1,000 on the finest, and its peak lies farther than one coarse element (the first
  level's size) beyond the zone's edge (:func:`eligibility`). The peak's distance is the provider's
  ``peakClearanceMm``, a lower bound, so a stress without it is never eligible. These are the reference's
  kept-region and boundary-peak rules (``reference/skills/cad-analysis/tests/test_fea_stress.py``).
- *Regional strength only (bead bhn-1n1pz).* The solver reads no stress inside the zone, and a stress raiser there,
  such as a notch by a held face, can govern unseen: no band or section check over the zone bounds it. So FEA never
  credits the whole part's strength. An eligible stress gives the *regional* safety factor, the strength over the
  region's peak, which the report holds as ``regional_safety_factor``. The bands just outside each zone stay in the
  report and the message as evidence of whether the stress rises toward a zone, above ``BAND_SHARE`` of the peak, and
  gate nothing.
- *Results* (:func:`results`). Only a converged report sets ``measured``: ``fea.stiffness`` measures its
  ``displacement`` in mm and is judged by the limit of each requirement of ``displacement`` that it verifies, like
  ``motion.hold``'s drift: within each is a ``pass``, outside any a ``fail``, and no limit ``unknown`` with
  ``limit.missing`` (bead bhn-s25t2), since a converged model alone says nothing about stiffness. ``fea.strength``
  is never ``pass``. When the stress is eligible and the material states
  ``strength_mpa``, a regional safety factor below 1 is a ``fail`` with it measured, since a region that fails proves
  the part fails, but only when the stress exceeds the strength on both levels compared or at the peak by more than
  the convergence band (:func:`_exceeds`); any other is ``unknown`` with ``fea.strength_regional``, no ``measured``, and the regional figures
  and the zones in its message and its report. An ineligible stress is ``unknown`` with ``fea.strength_ineligible``.
  Every other report, and a case that never reached a solve, gives both checks ``unknown`` with its code and no
  ``measured``. A requirement's own limit judges each value (§2).

Each value's message, and the report, carries the model's label [C-31]. The report a check result holds is the
``solver/analysis`` report itself, with the values per level."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.common.quantity_schema import Units
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMeasured,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.models.solver.analysis_schema import AnalysisCode, AnalysisReport

from benchhand_core.checks.expected import load_case_subject
from benchhand_core.checks.limits import (
    RequirementLimit,
    at_least,
    judged_by,
    lies_within,
    of_requirement,
    requirement_limits,
)
from benchhand_core.checks.mass import LIMIT_MISSING

__all__ = [
    "BAND_SHARE",
    "CRITERION_PCT",
    "DEFAULT_EXCLUDE_MM",
    "LABEL",
    "MAX_LEVELS",
    "NODE_BUDGET",
    "STIFFNESS",
    "STRENGTH",
    "Band",
    "Level",
    "Study",
    "change",
    "eligibility",
    "level_sizes",
    "regional_findings",
    "results",
    "rising",
    "unknown_results",
    "withheld_fea",
]

STRENGTH: Final = "fea.strength"
STIFFNESS: Final = "fea.stiffness"
LABEL: Final = "homogeneous solid model; infill and orientation not modelled"
MAX_LEVELS: Final = 5
FIRST_DIVISOR: Final = 20.0
REFINE: Final = 1.5
CRITERION_PCT: Final = 3.0
NODE_BUDGET: Final = 150_000
"""The most nodes the ladder meshes a next level at, as predicted from the last two (bead bhn-6tdl8): the owner's
level 5 of a 25.8 MB mesh took one 548.6 s solve, as a solve's cost grows faster than its nodes. Past it the study
stops ``not_converged``, ``stopped`` ``node_budget``, rather than mesh the level."""
DEFAULT_EXCLUDE_MM: Final = 5.0
KEPT_SHARE: Final = 0.1
KEPT_NODES: Final = 1000
BAND_SHARE: Final = 0.8
"""The share of the peak above which a feature's band shows the stress rising toward that feature's zone. It labels
the region's figures and credits nothing."""
NOT_CONVERGED: Final = "fea.not_converged"
INELIGIBLE: Final = "fea.strength_ineligible"
REGIONAL: Final = "fea.strength_regional"
MATERIAL_MISSING: Final = "fea.material_missing"
DISPLACEMENT: Final = "displacement"
"""The quantity ``fea.stiffness`` measures, which a requirement's limit judges."""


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
class Level:
    """One level's solve: its size, the nodes, the largest displacement, the largest stress outside the zone (None
    when no node lies outside it), the nodes outside the zone, the peak's clearance from the zone's faces, the
    sha256 of the mesh it was solved on, None when it isn't known, so the level refines nothing, and the band of
    each held and loaded feature, None when the solve gave none."""

    size_mm: float
    nodes: int
    max_displacement_mm: float
    max_von_mises_mpa: float | None
    nodes_outside_zone: int
    peak_clearance_mm: float | None = None
    mesh_sha256: str | None = None
    bands: tuple[Band, ...] | None = None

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


def rising(bands: Sequence[Band] | None, peak: float) -> list[str]:
    """The features of ``bands`` whose band's stress is above ``BAND_SHARE`` of ``peak``: the stress rises toward
    their zones, which may carry more. It names them and credits nothing."""
    return [
        each.feature
        for each in bands or ()
        if each.max_von_mises_mpa is not None and each.max_von_mises_mpa > BAND_SHARE * peak
    ]


def eligibility(levels: Sequence[Level], exclude_mm: float) -> dict[str, object]:
    """Whether the finest level's stress is evidence of the strength of the region outside the zone [C-06], with the
    share of its nodes outside the zone and the bands the solve gave: ``region_empty`` when none lies outside it,
    ``region_small`` below 10 % on either of the last two levels or below 1,000 nodes on the finest, and
    ``peak_at_zone_edge`` when the peak's clearance, a lower bound, is within one coarse element of the zone's edge or
    unknown. It is never evidence of the whole part's strength."""
    finest = levels[-1]
    value: dict[str, object] = {"eligible": False, "kept_fraction": _share(finest)}
    if finest.bands:
        value["bands"] = [each.as_json() for each in finest.bands]
    if finest.nodes_outside_zone == 0 or finest.max_von_mises_mpa is None:
        return {**value, "reason": "region_empty"}
    compared = levels[-2:]
    if any(_share(each) < KEPT_SHARE for each in compared) or finest.nodes_outside_zone < KEPT_NODES:
        return {**value, "reason": "region_small"}
    edge = exclude_mm + levels[0].size_mm
    if finest.peak_clearance_mm is None or finest.peak_clearance_mm <= edge:
        return {**value, "reason": "peak_at_zone_edge"}
    return {**value, "eligible": True}


@dataclass
class Study:
    """The levels of one load case as they are solved: its part, its id, its zone, and the strength the safety
    factor is judged against, or None when the material states none."""

    part: str
    load_case: str
    exclude_mm: float
    features: Sequence[str]
    strength_mpa: float | None
    levels: list[Level]

    def done(self) -> bool:
        """Whether the study can stop: converged, the levels ran out, or the next level would pass the node
        budget."""
        return self.stopped() is not None

    def stopped(self) -> str | None:
        """Why the study stops at its last level, None while it goes on: ``converged``, ``levels``, or
        ``node_budget`` when the next level's predicted nodes, the last level's times its growth over the one
        before, pass :data:`NODE_BUDGET`."""
        if _converged(self.levels):
            return "converged"
        if len(self.levels) >= MAX_LEVELS:
            return "levels"
        if len(self.levels) >= 2 and self.levels[-2].nodes > 0:  # noqa: PLR2004 - the growth needs two levels
            last, before = self.levels[-1].nodes, self.levels[-2].nodes
            if last * last / before > NODE_BUDGET:
                return "node_budget"
        return None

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
        stopped = self.stopped() or "levels"
        if not _converged(self.levels):
            return AnalysisReport.model_validate(
                {**self._base(), "status": "not_converged", "code": NOT_CONVERGED, "stopped": stopped}
            )
        finest = self.levels[-1]
        eligible = eligibility(self.levels, self.exclude_mm)
        value = {
            **self._base(),
            "status": "converged",
            "stopped": stopped,
            "loads": list(loads),
            "reaction_n": list(reaction_n),
            "eligibility": eligible,
            "displacement_mm": finest.max_displacement_mm,
        }
        stress = finest.max_von_mises_mpa
        if eligible["eligible"] and self.strength_mpa is not None and stress:
            value["regional_safety_factor"] = self.strength_mpa / stress
        return AnalysisReport.model_validate(value)


def _result(
    check: str, subject: str, status: CheckResultStatus, message: str, **fields: object
) -> CheckResult:
    """A result of ``check`` on ``subject``; ``fields`` may give its ``code``, the reason, its ``measured``, the ``limit``
    it was judged by, and its analysis ``report``, which it holds as JSON."""
    report = fields.get("report")
    return CheckResult.model_validate(
        {
            "milestone": CheckResultMilestone.build,
            "check": check,
            "subject": subject,
            "status": status,
            "reason": getattr(fields.get("code"), "value", fields.get("code")),
            "measured": fields.get("measured"),
            "limit": fields.get("limit"),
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
    message = f"{subject} wasn't measured: {why}"[:4000]
    unknown = CheckResultStatus.unknown
    return [
        _result(check, subject, unknown, message, code=code, report=report) for check in (STRENGTH, STIFFNESS)
    ]


_STOPS: Final = {
    "converged": "it converged",
    "levels": "its five levels ran out",
    "node_budget": f"the next level's predicted nodes passed the budget of {NODE_BUDGET:,}",
}
"""What a report's ``stopped`` says, as a result's message names it."""


def _unsolved(report: AnalysisReport) -> str:
    """Why a report that didn't converge sets no value, where its ladder stopped and why, with its values per
    level."""
    levels = _levels_text(report) or "no mesh level ran"
    if report.status.value == "not_converged":
        stop = (
            ""
            if report.stopped is None
            else f", and it stopped at level {len(report.levels)}: {_STOPS[report.stopped.value]}"
        )
        return (
            f"the analysis didn't converge: the displacement or the stress still changed by {CRITERION_PCT:g} % or "
            f"more between the finest meshes{stop} ({levels}). A sharp inner corner often causes this; round it "
            "with a fillet"
        )
    return f"the analysis {report.status.value} ({levels})"


def _levels_text(report: AnalysisReport) -> str:
    return "; ".join(
        f"level {each.level} at {each.size_mm:.4g} mm: {each.max_displacement_mm:.4g} mm, "
        f"{each.max_von_mises_mpa:.4g} MPa"
        for each in report.levels
    )


def results(
    report: AnalysisReport, strength_mpa: float | None, requirements: RequirementsFile | None = None
) -> list[CheckResult]:
    """``fea.strength`` and ``fea.stiffness`` of the case ``report`` is of. Only a converged report sets
    ``measured``; any other gives both ``unknown`` with its code and its values per level. ``requirements`` give the
    displacement limits ``fea.stiffness`` is judged by (:func:`_stiffness`)."""
    pn, case = report.part, report.load_case
    if report.status.value != "converged" or report.displacement_mm is None:
        why = _unsolved(report)
        return unknown_results(pn, case, report.code or NOT_CONVERGED, why, report)
    subject = load_case_subject(pn, case)
    limits = requirement_limits(requirements, STIFFNESS, DISPLACEMENT, subject)
    return [_strength(report, subject, strength_mpa), _stiffness(report, report.displacement_mm, limits)]


def _stiffness(
    report: AnalysisReport, displacement: float, limits: Sequence[tuple[str, RequirementLimit | None]]
) -> CheckResult:
    """``fea.stiffness`` of a converged report, whose largest ``displacement`` is judged against the limit of every
    requirement of ``displacement`` that verifies it (bead bhn-s25t2): ``pass`` when it lies within each, ``fail``
    when it lies outside any, and ``unknown`` with ``limit.missing`` when no requirement gives a limit that can bound
    it. A converged displacement with nothing to judge it by credits nothing."""
    subject = load_case_subject(report.part, report.load_case)
    measured = CheckResultMeasured(quantity=DISPLACEMENT, value=displacement, unit=Units.mm)
    verdicts = [(req_id, lies_within(displacement, Units.mm.value, limit)) for req_id, limit in limits]
    beyond = [req_id for req_id, verdict in verdicts if verdict is False]
    unjudged = [req_id for req_id, verdict in verdicts if verdict is None]
    shown = (
        f"{subject}: the largest displacement is {displacement:.4g} mm, converged over {len(report.levels)} mesh "
        f"levels ({LABEL})"
    )
    fields: dict[str, object] = {"measured": measured, "report": report}
    if beyond:
        message = f"{shown}, outside the limit of {', '.join(beyond)}"
        limit = judged_by(DISPLACEMENT, limits, verdicts)
        return _result(STIFFNESS, subject, CheckResultStatus.fail, message, limit=limit, **fields)
    if unjudged or not verdicts:
        note = (
            f"but {', '.join(unjudged)} gives no displacement limit in a length unit to judge it by"
            if unjudged
            else "but no requirement sets a displacement limit for this load case, so stiffness isn't judged. "
            "Add a requirement with quantity displacement and a limit in mm, verified by fea.stiffness on "
            f"{subject}"
        )
        return _result(
            STIFFNESS, subject, CheckResultStatus.unknown, f"{shown}, {note}", code=LIMIT_MISSING, **fields
        )
    message = f"{shown}, within the limit of {', '.join(req for req, _ in verdicts)}"
    first = limits[0][1]
    limit = of_requirement(DISPLACEMENT, first) if first is not None else None
    return _result(STIFFNESS, subject, CheckResultStatus.pass_, message, limit=limit, **fields)


def _strength(report: AnalysisReport, subject: str, strength_mpa: float | None) -> CheckResult:
    """``fea.strength`` of a converged report: never ``pass``, since FEA reads no stress inside the zones. A regional
    safety factor below 1 fails the part when the exceedance holds beyond convergence; any other eligible stress is ``unknown`` with ``fea.strength_regional``,
    the region's figures in the message and the report, and no ``measured``."""
    finest = report.levels[-1]
    unknown = CheckResultStatus.unknown
    if strength_mpa is None:
        message = (
            f"{subject}: no safety factor is judged: the material states no strength_mpa. Add it to the material's "
            "[mechanical] table in materials.toml"
        )
        return _result(STRENGTH, subject, unknown, message, code=MATERIAL_MISSING, report=report)
    region = _region(report)
    eligible = report.eligibility
    if eligible is None or not eligible.eligible:
        why = eligible.reason.value if eligible is not None and eligible.reason is not None else "unknown"
        message = (
            f"{subject}: no safety factor is given: the stress of {finest.max_von_mises_mpa:.4g} MPa measured "
            f"{region} isn't reliable enough to judge its strength ({why}){_bands_text(report)}"
        )
        return _result(STRENGTH, subject, unknown, message, code=INELIGIBLE, report=report)
    factor = report.regional_safety_factor
    if factor is not None and factor < 1 and _exceeds(report, strength_mpa):
        message = (
            f"{subject}: regional safety factor {factor:.4g}, {strength_mpa:g} MPa over the largest von Mises "
            f"stress {finest.max_von_mises_mpa:.4g} MPa {region}, below 1, so the part is too weak there"
            f"{_bands_text(report)} ({LABEL})"
        )
        measured = CheckResultMeasured(quantity="safety_factor", value=factor, unit=Units.dimensionless)
        limit = at_least("safety_factor", 1, Units.dimensionless)
        return _result(
            STRENGTH, subject, CheckResultStatus.fail, message, measured=measured, limit=limit, report=report
        )
    figure = (
        f"regional safety factor {factor:.4g}, {strength_mpa:g} MPa over the largest von Mises stress "
        f"{finest.max_von_mises_mpa:.4g} MPa"
        if factor is not None
        else f"largest von Mises stress {finest.max_von_mises_mpa:.4g} MPa, with no safety factor"
    )
    near = (
        f", within the {CRITERION_PCT:g} % the analysis can resolve, so it neither passes nor fails"
        if factor is not None and factor < 1
        else ""
    )
    message = (
        f"{subject}: no safety factor for the whole part: the analysis measures the stress only {region}, so a "
        f"stress peak closer to them, such as at a notch by a held face, isn't seen. Away from them: "
        f"{figure}{near}{_bands_text(report)} ({LABEL})"
    )
    return _result(STRENGTH, subject, unknown, message, code=REGIONAL, report=report)


def _exceeds(report: AnalysisReport, strength_mpa: float) -> bool:
    """Whether the region's stress exceeds ``strength_mpa`` beyond what convergence resolves: on both levels
    compared, or at the peak by more than the ``CRITERION_PCT`` convergence band. Two meshes that straddle the
    limit within that band settle nothing (bead bhn-1n1pz, rev r1)."""
    compared = [each.max_von_mises_mpa for each in report.levels[-2:]]
    if len(compared) == 2 and all(each > strength_mpa for each in compared):
        return True
    return report.levels[-1].max_von_mises_mpa > strength_mpa * (1 + CRITERION_PCT / 100)


def withheld_fea(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """A copy of the ``checks.json`` row ``row`` turned ``unknown``, when it is an FEA ``pass`` an older build
    published that FEA no longer credits; else None. A ``fea.strength`` pass from before bead bhn-1n1pz gets
    ``fea.strength_regional`` and no ``measured``, as FEA never credits the whole part's strength; a ``fea.stiffness``
    pass with no ``limit``, from before bead bhn-s25t2, gets ``limit.missing``, as no displacement limit judged it.
    The read-time credit policy (:func:`~benchhand_core.checks.credit.credited_rows`) applies it."""
    return _withheld(row) if _legacy_pass(row) else None


def _legacy_pass(row: Mapping[str, Any]) -> bool:
    if row.get("status") != "pass":
        return False
    return row.get("check") == STRENGTH or (row.get("check") == STIFFNESS and row.get("limit") is None)


def _withheld(row: Mapping[str, Any]) -> dict[str, Any]:
    subject = row.get("subject")
    if row.get("check") == STIFFNESS:
        message = (
            f"{subject}: an older build marked stiffness as passed with no displacement limit to judge it by, so it "
            "counts as unknown. Add a requirement with quantity displacement and a limit in mm, verified by "
            "fea.stiffness, then build again"
        )
        return {**row, "status": "unknown", "reason": LIMIT_MISSING, "message": message}
    kept = {key: value for key, value in row.items() if key != "measured"}
    message = (
        f"{subject}: an older build marked the whole part's strength as passed, but FEA reads the stress only "
        f"{_held_region(row)}, so it counts as unknown"
    )
    return {**kept, "status": "unknown", "reason": REGIONAL, "message": message}


def regional_findings(rows: Sequence[Mapping[str, Any]]) -> list[Finding]:
    """An ``info`` finding for each ``fea.strength`` row that is ``unknown`` with ``fea.strength_regional``: FEA
    reports regional strength only, a stated limitation the shipped flow counts as met (bead bhn-1n1pz), so the
    finding gives the row's message, which names the region's figures and its zones, and no action. No rebuild
    clears it."""
    return [
        Finding(
            code=REGIONAL,
            severity=Severity.info,
            subject=str(row.get("subject")),
            message=f"the analysis judges strength only away from the held and loaded faces, a known limit that "
            f"neither passes nor blocks: "
            f"{_row_message(row)}",
        )
        for row in rows
        if row.get("check") == STRENGTH and row.get("status") == "unknown" and row.get("reason") == REGIONAL
    ]


def _row_message(row: Mapping[str, Any]) -> str:
    message = row.get("message")
    if isinstance(message, str) and message:
        return message
    return f"{row.get('subject')}: FEA reads the stress only {_held_region(row)}"


def _held_region(row: Mapping[str, Any]) -> str:
    """The region a stored row's report read the stress in, named by its zones when the report holds them."""
    report = row.get("report")
    zone = report.get("zone") if isinstance(report, Mapping) else None
    size = zone.get("exclude_mm") if isinstance(zone, Mapping) else None
    features = zone.get("features") if isinstance(zone, Mapping) else None
    if not isinstance(size, int | float) or not isinstance(features, list) or not features:
        return "away from the held and loaded faces"
    return f"farther than {size:g} mm from the held and loaded faces ({', '.join(str(each) for each in features)})"


def _region(report: AnalysisReport) -> str:
    """The region a stress was read in: outside the zones, named by their size and features."""
    features = ", ".join(report.zone.features)
    return f"farther than {report.zone.exclude_mm:g} mm from the held and loaded faces ({features})"


def _bands_text(report: AnalysisReport) -> str:
    """The bands' stresses, and the features whose band shows the stress rising toward their zone
    (:func:`rising`), or nothing when the report has no bands."""
    bands = report.eligibility.bands if report.eligibility is not None else None
    if not bands:
        return ""
    shown = ", ".join(
        f"{each.feature} {each.max_von_mises_mpa:.4g} MPa"
        if each.max_von_mises_mpa is not None
        else f"{each.feature} no node"
        for each in bands
    )
    peak = report.levels[-1].max_von_mises_mpa
    found = rising([Band(each.feature, each.nodes, each.max_von_mises_mpa) for each in bands], peak)
    toward = (
        f", above {BAND_SHARE:.0%} of the peak by {', '.join(found)}, so the stress rises toward those faces"
        if found
        else ""
    )
    return f"; just beyond that distance: {shown}{toward}"
