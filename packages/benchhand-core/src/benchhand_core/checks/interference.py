# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``no_interference`` result of one scene pair, from the kernel's overlap components and the project's
interfaces (design-v8.7 §2 Interference and declared fits, §14 M3.3b; C-20).

The kernel gives a pair's overlap as its disjoint components, each with a volume and a world box. This module judges
each one against the ``fit`` interfaces that name the pair:

- A component is *intended* when a ``fit`` interface names the pair and the component's box lies inside that
  interface's ``region``, which is a box in the frame of the occurrence it is stated on. The box is taken into that
  frame by the occurrence's world placement, and a component's box is the larger of the two readings, so a rotated
  occurrence only ever fails a component that fits, never passes one that doesn't. An interface that states a region
  on both ends needs the component inside both. Inside means inside by more than ``REGION_TOLERANCE_MM``, the
  rounding of the kernel's bounds: a box that reaches a region's face within it is on the *boundary*, with
  ``interference.fit_boundary``, never intended.
- Once any ``fit`` interface of the pair states a region, a regionless one explains nothing: a component outside
  every region is *unintended*, however many regionless fits name the pair.
- When the pair's ``fit`` interfaces state no region at all, nothing says where their overlap lies. Each such
  interface may account for one component, the largest first, which is *unlocalized*, with
  ``interference.fit_unlocalized``. A component past that count is no fit's and is *unintended*: a fit is one
  overlap of the two features it names, and the interfaces name no position that could explain another.
- A ``fit`` that states no region and states limits on both sides, a press fit, is read by its mating surfaces instead
  (bead bhn-5ecrd, the lead's D18): the kernel reads each component against the two features its ends name
  (``benchhand_kernel.fit_surface``), and the fit explains every component the kernel locates on both mating faces
  as trimmed, each point of it lying out from the bore along its radius with nothing between, and no face of it from
  the shaft's occurrence but the shaft's feature's, with a
  depth within :func:`max_penetration_mm`. Those are *intended*, however many. A component it doesn't explain is
  *unintended* unless another fit explains it: such a fit has no one-component allowance, so a shoulder that collides
  beside its ribs fails. When the kernel gives no reading of the fit, as a provider before protocol 2.31.0 doesn't,
  nothing is credited by its surfaces and it keeps the allowance above. When the kernel says it couldn't resolve the
  fit, what the fit explains is uncertain, so it is credited nothing, not even the allowance (D18), and its
  ``press_fits`` row gives the kernel's ``reason`` (bead bhn-4umo9). A reply that
  gives one id two different readings is ``unknown`` with ``interference.reply_inconsistent``: no reading is chosen.
  A fit whose ends name the pair both ways round says no hole, so it is read as one without limits. A fit whose
  limits on a side run from a lower deviation past the upper states no interval: it is read as one without limits,
  and a result that isn't ``pass`` gives ``interference.fit_limits_unordered`` and names it. A region, where stated,
  keeps its meaning, and a fit with one is never read by its surfaces. A press fit whose hole feature is a
  ``ribbed_bore`` (bead bhn-gaqnh) is read by its rib set; the request gives the kernel the hole diameters its limits
  give (:func:`hole_diameter_mm`), which the ribs' tip diameter must lie within, else it is unresolved. Its
  ``press_fits`` row gives its rib count, its tip and seat diameters and how many ribs have a component it explains,
  and the message names a fit some of whose ribs have none.
- Every other component is *unintended*.

The pair is ``fail`` when any component is unintended, else ``unknown`` when any is on a boundary or unlocalized,
else ``pass``: no overlap, or only intended components, which the message names by interface. A ``fail`` is never
turned into an unknown by another component (C-09).

The verdict reads only the components. Before it, the reply is checked: an ``overlap_mm3`` that isn't the sum of
its components' volumes (a positive total with no component among them) or a component box whose minimum exceeds
its maximum is ``unknown`` with ``interference.reply_inconsistent``. Absent component evidence is never clearance.

An interface end names an occurrence by its authored occurrence id, which is the last segment of each instance path
the scene tree expands it to, or by its part number. Either stands for every occurrence it covers: ``ring`` names
``arm-l/ring`` and ``arm-r/ring``. An expanded path, an id the ``references`` save check refuses, names none, so an
overlap it would explain is not intended: nothing passes on a guess.

No check in v1 measures a fit or a clearance. A pair's interface that declares ``fit`` or ``clearance_mm`` is listed
in the result's report and message as "declared, not assessed", whatever the status, and no requirement is credited
by it (C-20)."""

from __future__ import annotations

import itertools
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from benchhand_contracts import fit_region
from benchhand_contracts.fit_region import REGION_TOLERANCE_MM
from benchhand_contracts.models.model.inspect_schema import Component, Pair
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.interfaces_schema import (
    ProjectFit,
    ProjectFitEnd,
    ProjectInterface,
    ProjectInterfaceEnd,
    ProjectInterfaceKind,
    ProjectRegion,
)
from benchhand_contracts.models.provider.protocol_schema import KernelInterferenceInput
from benchhand_contracts.models.provider.protocol_schema import Pair as ReplyPair
from pydantic import BaseModel

from benchhand_core.kernel.scene import Instance

__all__ = [
    "CHECK",
    "FIT_BOUNDARY",
    "FIT_UNLOCALIZED",
    "MAX_PAIRS",
    "NOT_RUN",
    "REGION_TOLERANCE_MM",
    "REPLY_INCONSISTENT",
    "TIMEOUT",
    "VOLUME_REL_TOLERANCE",
    "Placed",
    "declared_not_assessed",
    "hole_diameter_mm",
    "interference_input",
    "interference_result",
    "interference_results",
    "max_penetration_mm",
    "not_run",
    "scene_pairs",
    "subject_of",
    "surface_fits",
    "timed_out",
]

CHECK: Final = "no_interference"
FIT_BOUNDARY: Final = "interference.fit_boundary"
FIT_UNLOCALIZED: Final = "interference.fit_unlocalized"
FIT_LIMITS_UNORDERED: Final = "interference.fit_limits_unordered"
REPLY_INCONSISTENT: Final = "interference.reply_inconsistent"
NOT_RUN: Final = "interference.not_run"
TIMEOUT: Final = "interference.timeout"
MAX_PAIRS: Final = next(
    int(each.max_length)
    for each in KernelInterferenceInput.model_fields["pairs"].metadata
    if getattr(each, "max_length", None) is not None
)
"""The most ``pairs`` an ``interference`` request holds, as the generated contract bounds them."""
VOLUME_REL_TOLERANCE: Final = 1e-9
"""How far a reply's ``overlap_mm3`` may differ, relative to the larger, from the sum of its components' volumes:
the rounding of a sum taken in another order. A total of zero matches only no volume at all."""
NO_REASON: Final = "the kernel couldn't resolve its mating surfaces and gave no reason"
"""A ``press_fits`` row's reason when the kernel says it couldn't resolve the fit and doesn't say why."""
NOT_READ: Final = "the kernel gave no reading of it"
"""A ``press_fits`` row's reason when the kernel's reply doesn't list the fit, as a provider before protocol 2.31.0."""

_INTENDED: Final = "intended"
_BOUNDARY: Final = "boundary"
_UNLOCALIZED: Final = "unlocalized"
_UNINTENDED: Final = "unintended"


@dataclass(frozen=True)
class Placed:
    """An occurrence the kernel placed: its part number and its world placement, a 4 by 4 row-major matrix in mm."""

    pn: str
    placement: Sequence[float]


@dataclass(frozen=True)
class _Reading:
    """One way an interface's ends read as the pair: the end that stands for ``a`` and the one for ``b``."""

    interface: str
    ends: tuple[ProjectInterfaceEnd, ProjectInterfaceEnd]


@dataclass(frozen=True)
class _Fit:
    """A ``fit`` reading of the pair and the regions its ends state, each with the placement of its occurrence, and
    for a press fit read by its surfaces, the most depth it explains and the instance path of its hole."""

    interface: str
    regions: tuple[tuple[ProjectRegion, Sequence[float]], ...]
    depth_mm: float | None = None
    hole: str | None = None
    unordered: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Measured:
    """What the kernel read of a pair's press fits: the ids of those it resolved and of those it says it couldn't,
    each component's readings by id, as ``(located, depth_mm)``, and why the readings can't be judged, None when
    they can."""

    resolved: frozenset[str] = frozenset()
    readings: tuple[Mapping[str, tuple[bool, float | None]], ...] = ()
    unresolved: frozenset[str] = frozenset()
    problem: str | None = None
    reasons: Mapping[str, str] = field(default_factory=dict)
    """The kernel's reason for each fit it couldn't resolve, by id, where it gives one."""
    ribbed: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    """A resolved ``ribbed_bore`` fit's rib count and diameters, by id (bead bhn-gaqnh)."""
    ribs: tuple[Mapping[str, tuple[int, ...]], ...] = ()
    """Each component's ribs, by the ``ribbed_bore`` fit id it was located on."""

    def credited_ribs(self, ident: str, verdicts: Sequence[tuple[str, str | None]]) -> int:
        """How many of fit ``ident``'s ribs have a component it explains, by the kernel's reading of each."""
        held: set[int] = set()
        for index, (kind, by) in enumerate(verdicts):
            if kind == _INTENDED and by == ident and index < len(self.ribs):
                held |= set(self.ribs[index].get(ident, ()))
        return len(held)

    def reason(self, ident: str) -> str | None:
        """Why the press fit ``ident`` wasn't resolved, None when it was: the kernel's reason, or that the kernel
        gave none, or gave no reading of it at all, as a provider before protocol 2.31.0 doesn't."""
        if ident in self.resolved:
            return None
        if ident in self.unresolved:
            return self.reasons.get(ident, NO_REASON)
        return self.problem or NOT_READ

    def explains(self, index: int, fit: _Fit) -> bool:
        """Whether the kernel located component ``index`` on ``fit``'s surfaces within its depth. A ``ribbed_bore``
        fit's component must name at least one rib, each within the rib count the kernel gives for it, and a bore's
        must name none: a reading whose ribs contradict its fit explains nothing."""
        if fit.depth_mm is None or fit.interface not in self.resolved or index >= len(self.readings):
            return False
        located, depth = self.readings[index].get(fit.interface, (False, None))
        if not located or depth is None or depth > fit.depth_mm:
            return False
        ribs = self.ribs[index].get(fit.interface, ()) if index < len(self.ribs) else ()
        ribbed = self.ribbed.get(fit.interface)
        if ribbed is None:
            return not ribs
        count = ribbed.get("ribs")
        return bool(ribs) and isinstance(count, int) and all(0 <= rib < count for rib in ribs)


def unordered_sides(fit: ProjectFit | None) -> tuple[str, ...]:
    """The sides of a fit, ``a`` or ``b``, whose limits are no interval: a lower deviation past the upper. The schema
    can't order two fields, so the loader refuses such a file (``interface.limits_unordered``); a fit built another
    way is held to it here."""
    if fit is None or fit.limits is None:
        return ()
    sides = (("a", fit.limits.a), ("b", fit.limits.b))
    return tuple(name for name, side in sides if side is not None and not side.lower_mm <= side.upper_mm)


def max_penetration_mm(fit: ProjectFit | None) -> float | None:
    """The most a press fit's overlap may reach past its bore's radius, from the limits it states for both sides: half
    the largest shaft less the smallest hole. ISO 286 sizes and their limits are diameters, so that difference is the
    diametral interference, and a component's penetration, which the kernel reads along the bore's radius, is held to
    half of it, the radial convention. None for a fit without limits on both sides, or whose largest shaft isn't
    larger than its smallest hole, or whose limits on either side aren't ordered (:func:`unordered_sides`): its
    surfaces explain no overlap."""
    if (
        fit is None
        or fit.limits is None
        or fit.limits.a is None
        or fit.limits.b is None
        or unordered_sides(fit)
    ):
        return None
    hole, shaft = (
        (fit.limits.a, fit.limits.b) if fit.hole is ProjectFitEnd.a else (fit.limits.b, fit.limits.a)
    )
    diametral = (shaft.size_mm + shaft.upper_mm) - (hole.size_mm + hole.lower_mm)
    return diametral / 2 if math.isfinite(diametral) and diametral > 0 else None


def hole_diameter_mm(fit: ProjectFit | None) -> dict[str, float] | None:
    """The smallest and the largest hole a press fit's limits give, as ``KernelDiameterRange`` JSON: the hole's size
    plus its lower and its upper deviation. A ``ribbed_bore``'s measured tip diameter must lie within them (bead
    bhn-gaqnh). None when :func:`max_penetration_mm` gives the fit no depth, or the range has no positive minimum."""
    if max_penetration_mm(fit) is None:
        return None
    assert fit is not None and fit.limits is not None  # a press fit has limits on both sides
    hole = fit.limits.a if fit.hole is ProjectFitEnd.a else fit.limits.b
    assert hole is not None
    low, high = hole.size_mm + hole.lower_mm, hole.size_mm + hole.upper_mm
    return {"min": low, "max": high} if math.isfinite(low) and math.isfinite(high) and low > 0 else None


def subject_of(pair: Pair) -> str:
    """The subject of a pair's result: the two instance paths joined by ``+``, which no path holds."""
    return f"{pair.a}+{pair.b}"


def _occurrence_of(path: str) -> str:
    """The authored occurrence id an instance path expands: its last segment (``kernel/scene.py``)."""
    return path.rsplit("/", 1)[-1]


def _names(end: ProjectInterfaceEnd, path: str, placed: Placed) -> bool:
    return end.occ in (_occurrence_of(path), placed.pn)


def _readings(
    interfaces: Mapping[str, ProjectInterface], pair: Pair, placed: Mapping[str, Placed]
) -> list[_Reading]:
    """Every reading, in interface id order, of an interface whose two ends name the pair's two occurrences."""
    found = []
    for ident in sorted(interfaces):
        interface = interfaces[ident]
        for one, other in ((interface.a, interface.b), (interface.b, interface.a)):
            if _names(one, pair.a, placed[pair.a]) and _names(other, pair.b, placed[pair.b]):
                found.append(_Reading(ident, (one, other)))
    return found


def _fits(
    readings: Sequence[_Reading],
    interfaces: Mapping[str, ProjectInterface],
    pair: Pair,
    placed: Mapping[str, Placed],
) -> list[_Fit]:
    """The ``fit`` readings among ``readings``, each with the regions its ends state, and a press fit's depth and hole
    when it states no region and its interface reads the pair one way only."""
    found = []
    ways = Counter(each.interface for each in readings)
    for reading in readings:
        interface = interfaces[reading.interface]
        if interface.kind is not ProjectInterfaceKind.fit:
            continue
        ends = list(zip(reading.ends, (pair.a, pair.b), strict=True))
        regions = tuple((end.region, placed[path].placement) for end, path in ends if end.region is not None)
        depth = None if regions or ways[reading.interface] > 1 else max_penetration_mm(interface.fit)
        if depth is None or interface.fit is None:
            found.append(_Fit(reading.interface, regions, unordered=unordered_sides(interface.fit)))
            continue
        hole_end = interface.a if interface.fit.hole is ProjectFitEnd.a else interface.b
        hole = next(path for end, path in ends if end is hole_end)
        found.append(_Fit(reading.interface, regions, depth, hole))
    return found


def _local(point: Sequence[float], placement: Sequence[float]) -> tuple[float, float, float] | None:
    """``point`` in the frame ``placement`` puts an occurrence in, or None when the placement has no inverse."""
    rows = [placement[0:3], placement[4:7], placement[8:11]]
    shifted = [point[index] - placement[3 + 4 * index] for index in range(3)]
    (a, b, c), (d, e, f), (g, h, i) = rows
    cofactors = ((e * i - f * h, c * h - b * i, b * f - c * e),
                 (f * g - d * i, a * i - c * g, c * d - a * f),
                 (d * h - e * g, b * g - a * h, a * e - b * d))  # fmt: skip
    determinant = a * cofactors[0][0] + b * cofactors[1][0] + c * cofactors[2][0]
    if abs(determinant) < 1e-12:
        return None
    x, y, z = (sum(row[column] * shifted[column] for column in range(3)) / determinant for row in cofactors)
    return x, y, z


def _containment(box: Any, region: ProjectRegion, placement: Sequence[float]) -> str:
    """Where the world ``box`` lies against ``region``, a box in the frame of the occurrence ``placement`` places, by
    the shared rule of ``benchhand_contracts.fit_region``: every corner inside it, any corner outside it (or a placement
    with no inverse), or else on its boundary."""
    found = []
    for corner in fit_region.corners(box.min, box.max):
        local = _local(corner, placement)
        if local is None:
            return fit_region.OUTSIDE
        found.append(local)
    return fit_region.containment(found, region.min, region.max)


def _located(component: Component, fits: Sequence[_Fit]) -> tuple[str, str | None]:
    """How one component reads against the fits that state a region: intended, with the interface that explains
    it; on the boundary of one, with the first such interface; or unintended."""
    edge = None
    for fit in fits:
        where = fit_region.worst(
            _containment(component.bbox, region, placement) for region, placement in fit.regions
        )
        if where == fit_region.INSIDE:
            return _INTENDED, fit.interface
        if where == fit_region.BOUNDARY and edge is None:
            edge = fit.interface
    return (_UNINTENDED, None) if edge is None else (_BOUNDARY, edge)


def _verdicts(
    components: Sequence[Component], fits: Sequence[_Fit], measured: _Measured
) -> list[tuple[str, str | None]]:
    """Each component's verdict and the interface it is read against. A press fit the kernel resolved explains each
    component it located within its depth. Fits that state a region judge the rest alone. With none, each other
    regionless fit interface may account for one component, the largest first, and no more. A press fit the kernel
    says it couldn't resolve accounts for none: what it explains is uncertain, so it is credited nothing (D18)."""
    pressed = [each for each in fits if each.depth_mm is not None]
    explained = [
        next((fit.interface for fit in pressed if measured.explains(index, fit)), None)
        for index in range(len(components))
    ]
    localized = [each for each in fits if each.regions]
    if localized:
        verdicts = [_located(component, localized) for component in components]
        return [
            (_INTENDED, ident) if ident is not None and kind != _INTENDED else (kind, by)
            for (kind, by), ident in zip(verdicts, explained, strict=True)
        ]
    verdicts: list[tuple[str, str | None]] = [
        (_UNINTENDED, None) if ident is None else (_INTENDED, ident) for ident in explained
    ]
    allowed = sorted(
        {
            each.interface
            for each in fits
            if each.depth_mm is None
            or (each.interface not in measured.resolved and each.interface not in measured.unresolved)
        }
    )
    open_ = [index for index, ident in enumerate(explained) if ident is None]
    largest = sorted(open_, key=lambda index: -components[index].volume_mm3)
    for ident, index in zip(allowed, largest, strict=False):
        verdicts[index] = (_UNLOCALIZED, ident)
    return verdicts


def _inconsistency(pair: Pair) -> str | None:
    """Why the kernel's reply for ``pair`` can't be judged, or None: a total that isn't its components' sum, or a
    component box that is inside out."""
    total = math.fsum(each.volume_mm3 for each in pair.components)
    if not math.isclose(total, pair.overlap_mm3, rel_tol=VOLUME_REL_TOLERANCE):
        return (
            f"The CAD kernel gives {pair.a} and {pair.b} an overlap of {pair.overlap_mm3:g} mm³, but "
            f"{len(pair.components)} component(s) of {total:g} mm³ together"
        )
    for index, each in enumerate(pair.components):
        if any(low > high for low, high in zip(each.bbox.min, each.bbox.max, strict=True)):
            return f"The CAD kernel gives {pair.a} and {pair.b} a component {index} whose box's minimum exceeds its maximum"
    return None


def _plain(value: Any) -> Any:
    """A declared value as JSON: a fit is a designation or, once the record types it, a model."""
    return value.model_dump(mode="json", exclude_none=True) if isinstance(value, BaseModel) else value


def declared_not_assessed(interfaces: Mapping[str, ProjectInterface]) -> list[dict[str, Any]]:
    """Each interface that declares a ``fit`` or a ``clearance_mm``, by id: no check assesses either, so each is
    "declared, not assessed" (C-20)."""
    found = []
    for ident in sorted(interfaces):
        interface = interfaces[ident]
        declared = {"fit": interface.fit, "clearance_mm": interface.clearance_mm}
        stated = {name: _plain(value) for name, value in declared.items() if value is not None}
        if stated:
            found.append({"interface": ident, "declared": stated, "status": "declared, not assessed"})
    return found


def _unordered_note(unordered: Mapping[str, Sequence[str]]) -> str:
    return "".join(
        f" {ident} states limits whose lower deviation exceeds the upper on side {' and '.join(sides)}, so its "
        "surfaces explain no overlap."
        for ident, sides in sorted(unordered.items())
    )


def _note(declared: Sequence[Mapping[str, Any]]) -> str:
    return "".join(f" {each['interface']} is declared, not assessed." for each in declared)


def _outcome(verdicts: Sequence[tuple[str, str | None]]) -> CheckResultStatus:
    kinds = {kind for kind, _ in verdicts}
    if _UNINTENDED in kinds:
        return CheckResultStatus.fail
    return CheckResultStatus.unknown if kinds & {_BOUNDARY, _UNLOCALIZED} else CheckResultStatus.pass_


def _unknown_message(pair: Pair, boundary: bool) -> str:
    if boundary:
        return (
            f"{pair.a} and {pair.b} overlap where a component's box reaches a fit region's face within "
            f"{REGION_TOLERANCE_MM:g} mm, so whether it lies inside the region can't be told. Enlarge the region."
        )
    return (
        f"{pair.a} and {pair.b} overlap, and a fit interface that names them states no region, so the overlap "
        "can't be told from a collision. Give the fit a region."
    )


def _message(
    pair: Pair, status: CheckResultStatus, verdicts: Sequence[tuple[str, str | None]], pressed: bool = False
) -> str:
    count = len(verdicts)
    if status is CheckResultStatus.fail:
        loose = sum(kind == _UNINTENDED for kind, _ in verdicts)
        return (
            f"{pair.a} and {pair.b} overlap in {loose} of {count} component(s) that no declared fit explains."
        )
    if status is CheckResultStatus.unknown:
        return _unknown_message(pair, any(kind == _BOUNDARY for kind, _ in verdicts))
    if not count:
        return f"{pair.a} and {pair.b} don't overlap."
    cited = ", ".join(sorted({ident for _, ident in verdicts if ident}))
    if pressed:
        return (
            f"{pair.a} and {pair.b} overlap only where {cited} explains it: inside a fit's region, or on a press "
            "fit's mating surfaces within its limits."
        )
    return f"{pair.a} and {pair.b} overlap only inside the region of {cited}."


def _component(component: Component) -> dict[str, Any]:
    return {"volume_mm3": component.volume_mm3, "bbox": component.bbox.model_dump(mode="json")}


def _record(
    pair: Pair, status: CheckResultStatus, code: str | None, message: str, report: dict[str, Any]
) -> CheckResult:
    """The build result of ``pair``'s ``no_interference``, with the finding ``code`` that says why it is unknown."""
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=CHECK,
        subject=subject_of(pair),
        status=status,
        reason=code,
        message=message,
        report=report,
    )


def _press_report(
    report: dict[str, Any],
    fits: Sequence[_Fit],
    pressed: Mapping[str, _Fit],
    measured: _Measured,
    verdicts: Sequence[tuple[str, str | None]],
) -> dict[str, tuple[str, ...]]:
    """Add to ``report`` the press fits read by their surfaces and the fits whose limits are unordered, and give the
    latter's sides by interface."""
    if pressed:
        report["press_fits"] = [
            _press_row(ident, fit, measured, verdicts) for ident, fit in sorted(pressed.items())
        ]
    unordered = {each.interface: each.unordered for each in fits if each.unordered}
    if unordered:
        report["limits_unordered"] = [
            {"interface": ident, "sides": list(sides)} for ident, sides in sorted(unordered.items())
        ]
    return unordered


def _press_row(
    ident: str, fit: _Fit, measured: _Measured, verdicts: Sequence[tuple[str, str | None]]
) -> dict[str, Any]:
    """The ``press_fits`` row of the press fit ``ident``: its depth, whether the kernel resolved it and, when it
    didn't, why (bead bhn-4umo9), so an unresolved fit says what to fix. A resolved ``ribbed_bore``'s row gives its
    stated ribs, its measured diameters and how many ribs have a component it explains (bead bhn-gaqnh)."""
    row: dict[str, Any] = {
        "interface": ident,
        "max_depth_mm": fit.depth_mm,
        "resolved": ident in measured.resolved,
    }
    reason = measured.reason(ident)
    if reason is not None:
        row["reason"] = reason
    ribbed = measured.ribbed.get(ident) if ident in measured.resolved else None
    if ribbed is not None:
        row["ribbed"] = {**ribbed, "ribs_credited": measured.credited_ribs(ident, verdicts)}
    return row


def _rib_note(report: Mapping[str, Any]) -> str:
    """A sentence for each ``ribbed_bore`` press fit some of whose ribs have no component it explains."""
    notes = []
    for row in report.get("press_fits", ()):
        ribbed = row.get("ribbed")
        if ribbed is not None and ribbed["ribs_credited"] < ribbed["ribs"]:
            notes.append(
                f" {row['interface']} explains a component on {ribbed['ribs_credited']} of its "
                f"{ribbed['ribs']} ribs."
            )
    return "".join(notes)


def interference_result(
    pair: Pair,
    placed: Mapping[str, Placed],
    interfaces: Mapping[str, ProjectInterface],
    measured: _Measured | None = None,
) -> CheckResult:
    """The ``no_interference`` result of ``pair``, whose two occurrences are in ``placed`` by instance path, judged
    against ``interfaces`` by id, with what the kernel ``measured`` of its press fits, None when it read none."""
    readings = _readings(interfaces, pair, placed)
    declared = declared_not_assessed({each.interface: interfaces[each.interface] for each in readings})
    report: dict[str, Any] = {"overlap_mm3": pair.overlap_mm3, "declared_not_assessed": declared}
    measured = measured or _Measured()
    problem = _inconsistency(pair) or measured.problem
    if problem is not None:
        report["components"] = [_component(component) for component in pair.components]
        message = f"{problem}, so the pair can't be judged." + _note(declared)
        return _record(pair, CheckResultStatus.unknown, REPLY_INCONSISTENT, message, report)
    fits = _fits(readings, interfaces, pair, placed)
    verdicts = _verdicts(pair.components, fits, measured)
    status = _outcome(verdicts)
    pressed = {each.interface: each for each in fits if each.depth_mm is not None}
    report["components"] = [
        {**_component(component), "verdict": kind, "interface": ident}
        for component, (kind, ident) in zip(pair.components, verdicts, strict=True)
    ]
    unordered = _press_report(report, fits, pressed, measured, verdicts)
    # A fit's unordered limits come first, as they turned what it would explain into nothing.
    passed, unknown = status is CheckResultStatus.pass_, status is CheckResultStatus.unknown
    boundary = any(kind == _BOUNDARY for kind, _ in verdicts)
    code = (
        None
        if passed
        else FIT_LIMITS_UNORDERED
        if unordered
        else (FIT_BOUNDARY if boundary else FIT_UNLOCALIZED)
        if unknown
        else None
    )
    by_surfaces = any(
        measured.explains(index, pressed[ident])
        for index, (kind, ident) in enumerate(verdicts)
        if kind == _INTENDED and ident in pressed
    )
    message = (
        _message(pair, status, verdicts, by_surfaces)
        + _unordered_note(unordered)
        + _rib_note(report)
        + _note(declared)
    )
    return _record(pair, status, code, message, report)


def scene_pairs(instances: Sequence[Instance]) -> list[tuple[str, str]]:
    """Each pair of the scene's instance paths, in scene order: the pairs one ``interference`` request asks and the
    build expects a result for. A scene with more pairs than a request holds (:data:`MAX_PAIRS`) has none listed, so
    no pair is asked and none is credited."""
    count = len(instances)
    if count * (count - 1) // 2 > MAX_PAIRS:
        return []
    return list(itertools.combinations((each.path for each in instances), 2))


def surface_fits(
    instances: Sequence[Instance],
    interfaces: Mapping[str, ProjectInterface],
    pairs: Sequence[tuple[str, str]],
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """The press fits the kernel reads each of ``pairs`` against, by pair, as ``KernelInterferenceFit`` JSON: each
    ``fit`` interface that names the pair one way round, states no region and states limits on both sides, with the
    occurrence that holds its hole and the features its ends name. A pair with none isn't listed."""
    placed = {each.path: Placed(each.pn, each.placement) for each in instances}
    found: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for one, other in pairs:
        pair = Pair.model_validate({"a": one, "b": other, "overlap_mm3": 0.0, "components": []})
        readings = _readings(interfaces, pair, placed)
        rows = []
        for fit in _fits(readings, interfaces, pair, placed):
            if fit.depth_mm is None or fit.hole is None:
                continue
            ends = next(each.ends for each in readings if each.interface == fit.interface)
            hole, shaft = ends if fit.hole == one else (ends[1], ends[0])
            row: dict[str, Any] = {
                "id": fit.interface,
                "hole": fit.hole,
                "hole_feature": hole.feature,
                "shaft_feature": shaft.feature,
            }
            diameter = hole_diameter_mm(interfaces[fit.interface].fit)
            if diameter is not None:
                row["hole_diameter_mm"] = diameter
            rows.append(row)
        if rows:
            found[(one, other)] = rows
    return found


def interference_input(
    instances: Sequence[Instance],
    geometry: Sequence[Any],
    pairs: Sequence[tuple[str, str]],
    fits: Mapping[tuple[str, str], Sequence[Mapping[str, Any]]] | None = None,
    features: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The kernel's ``interference`` request, as JSON, over the scene's ``instances`` and the ``geometry`` of the
    version, naming each of ``pairs`` so that the reply holds a row for each, an overlap of none included, with each
    pair's press ``fits`` (:func:`surface_fits`) and the ``features`` file, a ``KernelFileRef``, they're read from.
    Each pair names its two occurrences sorted, whichever way ``pairs`` does, so that the kernel, which echoes them in
    its row, gives one pair one row however the assembly orders its occurrences; a fit names its hole's occurrence,
    so no fit depends on that order. The caller validates it against the contract."""
    fits = fits or {}
    request: dict[str, Any] = {
        "operation": "interference",
        "geometry": list(geometry),
        "occurrences": [
            {"occurrence": each.path, "pn": each.pn, "placement": list(each.placement)} for each in instances
        ],
        "pairs": [
            {
                "a": min(one, other),
                "b": max(one, other),
                **({"fits": list(fits[(one, other)])} if (one, other) in fits else {}),
            }
            for one, other in pairs
        ],
    }
    if features is not None:
        request["features"] = dict(features)
    return request


def not_run(subjects: Sequence[str], why: str) -> list[CheckResult]:
    """One ``unknown`` result with ``interference.not_run`` for each of ``subjects``: the build couldn't ask the
    kernel, or its reply gave nothing to judge, as ``why`` says. A request the host stopped at its hook deadline is
    :func:`timed_out`'s ``interference.timeout`` instead."""
    return [
        _unknown(subject, NOT_RUN, f"{subject} has no interference measurement, so it isn't judged: {why}.")
        for subject in subjects
    ]


def timed_out(subjects: Sequence[str], why: str, report: dict[str, Any]) -> list[CheckResult]:
    """One ``unknown`` result with ``interference.timeout`` for each of ``subjects``, when the host stopped the
    interference request at its hook deadline: ``why`` names the operation, the deadline and the setting that raises
    it, and ``report`` holds them (bead bhn-yxku6)."""
    return [
        _unknown(
            subject, TIMEOUT, f"{subject} has no interference measurement, so it isn't judged: {why}", report
        )
        for subject in subjects
    ]


def _unknown(subject: str, code: str, message: str, report: dict[str, Any] | None = None) -> CheckResult:
    """The ``unknown`` build result of ``subject``'s ``no_interference``, with the finding ``code`` that says why."""
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=CHECK,
        subject=subject,
        status=CheckResultStatus.unknown,
        reason=code,
        message=message,
        report=report,
    )


def interference_results(
    asked: Sequence[tuple[str, str]],
    rows: Sequence[ReplyPair],
    instances: Sequence[Instance],
    interfaces: Mapping[str, ProjectInterface],
) -> list[CheckResult]:
    """One ``no_interference`` result for each pair of ``asked``, in order, judged from the kernel's ``rows`` against
    ``interfaces``. A pair the reply holds no row for, or more than one, is ``interference.not_run``: nothing is
    credited for a pair the kernel didn't measure. A row for a pair that wasn't asked is not read."""
    placed = {each.path: Placed(each.pn, each.placement) for each in instances}
    found: dict[frozenset[str], list[ReplyPair]] = {}
    for row in rows:
        found.setdefault(frozenset((row.a, row.b)), []).append(row)
    results = []
    for one, other in asked:
        measured = found.get(frozenset((one, other)), [])
        if len(measured) != 1:
            why = (
                "the CAD kernel's answer holds "
                + ("no row" if not measured else "more than one row")
                + " for it"
            )
            results.extend(not_run([f"{one}+{other}"], why))
            continue
        (row,) = measured
        components = [
            {"volume_mm3": each.volume_mm3, "bbox": each.bbox.model_dump(mode="json")}
            for each in row.components
        ]
        pair = Pair.model_validate(
            {"a": one, "b": other, "overlap_mm3": row.overlap_mm3, "components": components}
        )
        results.append(interference_result(pair, placed, interfaces, _measured(row)))
    return results


def _by_id[T](entries: Sequence[tuple[str, T]]) -> dict[str, T] | str:
    """``entries`` by id, or the first id that two entries give different values: no reading is chosen among them."""
    found: dict[str, T] = {}
    for ident, value in entries:
        if ident in found and found[ident] != value:
            return ident
        found[ident] = value
    return found


def _measured(row: ReplyPair) -> _Measured:
    """What the kernel's row says of the pair's press fits: those it resolved and those it couldn't, and each
    component's readings. An id that the row gives two different readings makes them all unjudged."""
    fits = _by_id([(each.id, each.resolved) for each in row.fits or []])
    if isinstance(fits, str):
        return _Measured(
            problem=f"The CAD kernel gives {row.a} and {row.b} two contradictory readings of {fits}"
        )
    readings, ribs = [], []
    for index, component in enumerate(row.components):
        read = _by_id([(each.id, (each.located, each.depth_mm)) for each in component.surfaces or []])
        if isinstance(read, str):
            message = f"The CAD kernel gives {row.a} and {row.b} two contradictory readings of {read} at component {index}"
            return _Measured(problem=message)
        readings.append(read)
        ribs.append(
            {each.id: tuple(rib.root for rib in each.ribs) for each in component.surfaces or [] if each.ribs}
        )
    resolved = frozenset(ident for ident, done in fits.items() if done)
    reasons = {
        each.id: each.reason for each in row.fits or [] if not each.resolved and each.reason is not None
    }
    ribbed = {
        each.id: each.ribbed.model_dump(mode="json")
        for each in row.fits or []
        if each.resolved and each.ribbed is not None
    }
    return _Measured(
        resolved,
        tuple(readings),
        frozenset(fits) - resolved,
        reasons=reasons,
        ribbed=ribbed,
        ribs=tuple(ribs),
    )
