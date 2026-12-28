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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
    ProjectInterface,
    ProjectInterfaceEnd,
    ProjectInterfaceKind,
    ProjectRegion,
)
from benchhand_contracts.models.provider.protocol_schema import KernelInterferenceInput, Pair2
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
    "VOLUME_REL_TOLERANCE",
    "Placed",
    "declared_not_assessed",
    "interference_input",
    "interference_result",
    "interference_results",
    "not_run",
    "scene_pairs",
    "subject_of",
]

CHECK: Final = "no_interference"
FIT_BOUNDARY: Final = "interference.fit_boundary"
FIT_UNLOCALIZED: Final = "interference.fit_unlocalized"
REPLY_INCONSISTENT: Final = "interference.reply_inconsistent"
NOT_RUN: Final = "interference.not_run"
MAX_PAIRS: Final = next(
    int(each.max_length)
    for each in KernelInterferenceInput.model_fields["pairs"].metadata
    if getattr(each, "max_length", None) is not None
)
"""The most ``pairs`` an ``interference`` request holds, as the generated contract bounds them."""
VOLUME_REL_TOLERANCE: Final = 1e-9
"""How far a reply's ``overlap_mm3`` may differ, relative to the larger, from the sum of its components' volumes:
the rounding of a sum taken in another order. A total of zero matches only no volume at all."""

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
    """A ``fit`` reading of the pair and the regions its ends state, each with the placement of its occurrence."""

    interface: str
    regions: tuple[tuple[ProjectRegion, Sequence[float]], ...]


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
    """The ``fit`` readings among ``readings``, each with the regions its ends state."""
    found = []
    for reading in readings:
        if interfaces[reading.interface].kind is not ProjectInterfaceKind.fit:
            continue
        ends = zip(reading.ends, (pair.a, pair.b), strict=True)
        regions = tuple((end.region, placed[path].placement) for end, path in ends if end.region is not None)
        found.append(_Fit(reading.interface, regions))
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


def _verdicts(components: Sequence[Component], fits: Sequence[_Fit]) -> list[tuple[str, str | None]]:
    """Each component's verdict and the interface it is read against. Fits that state a region judge alone. With
    none, each regionless fit interface may account for one component, the largest first, and no more."""
    localized = [each for each in fits if each.regions]
    if localized:
        return [_located(component, localized) for component in components]
    verdicts: list[tuple[str, str | None]] = [(_UNINTENDED, None)] * len(components)
    largest = sorted(range(len(components)), key=lambda index: -components[index].volume_mm3)
    for ident, index in zip(sorted({each.interface for each in fits}), largest, strict=False):
        verdicts[index] = (_UNLOCALIZED, ident)
    return verdicts


def _inconsistency(pair: Pair) -> str | None:
    """Why the kernel's reply for ``pair`` can't be judged, or None: a total that isn't its components' sum, or a
    component box that is inside out."""
    total = math.fsum(each.volume_mm3 for each in pair.components)
    if not math.isclose(total, pair.overlap_mm3, rel_tol=VOLUME_REL_TOLERANCE):
        return (
            f"The kernel gives {pair.a} and {pair.b} an overlap of {pair.overlap_mm3:g} mm³, but "
            f"{len(pair.components)} component(s) of {total:g} mm³ together"
        )
    for index, each in enumerate(pair.components):
        if any(low > high for low, high in zip(each.bbox.min, each.bbox.max, strict=True)):
            return f"The kernel gives {pair.a} and {pair.b} a component {index} whose box's minimum exceeds its maximum"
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
            f"{REGION_TOLERANCE_MM:g} mm, the rounding of the kernel's bounds, so it can't be told inside the region."
        )
    return (
        f"{pair.a} and {pair.b} overlap, and a fit interface that names them states no region, so the overlap "
        "can't be told from a collision."
    )


def _message(pair: Pair, status: CheckResultStatus, verdicts: Sequence[tuple[str, str | None]]) -> str:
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


def interference_result(
    pair: Pair, placed: Mapping[str, Placed], interfaces: Mapping[str, ProjectInterface]
) -> CheckResult:
    """The ``no_interference`` result of ``pair``, whose two occurrences are in ``placed`` by instance path, judged
    against ``interfaces`` by id."""
    readings = _readings(interfaces, pair, placed)
    declared = declared_not_assessed({each.interface: interfaces[each.interface] for each in readings})
    report: dict[str, Any] = {"overlap_mm3": pair.overlap_mm3, "declared_not_assessed": declared}
    problem = _inconsistency(pair)
    if problem is not None:
        report["components"] = [_component(component) for component in pair.components]
        message = f"{problem}, so the pair can't be judged." + _note(declared)
        return _record(pair, CheckResultStatus.unknown, REPLY_INCONSISTENT, message, report)
    verdicts = _verdicts(pair.components, _fits(readings, interfaces, pair, placed))
    status = _outcome(verdicts)
    report["components"] = [
        {**_component(component), "verdict": kind, "interface": ident}
        for component, (kind, ident) in zip(pair.components, verdicts, strict=True)
    ]
    boundary = any(kind == _BOUNDARY for kind, _ in verdicts)
    code = (FIT_BOUNDARY if boundary else FIT_UNLOCALIZED) if status is CheckResultStatus.unknown else None
    return _record(pair, status, code, _message(pair, status, verdicts) + _note(declared), report)


def scene_pairs(instances: Sequence[Instance]) -> list[tuple[str, str]]:
    """Each pair of the scene's instance paths, in scene order: the pairs one ``interference`` request asks and the
    build expects a result for. A scene with more pairs than a request holds (:data:`MAX_PAIRS`) has none listed, so
    no pair is asked and none is credited."""
    count = len(instances)
    if count * (count - 1) // 2 > MAX_PAIRS:
        return []
    return list(itertools.combinations((each.path for each in instances), 2))


def interference_input(
    instances: Sequence[Instance], geometry: Sequence[Any], pairs: Sequence[tuple[str, str]]
) -> dict[str, Any]:
    """The kernel's ``interference`` request, as JSON, over the scene's ``instances`` and the ``geometry`` of the
    version, naming each of ``pairs`` so that the reply holds a row for each, an overlap of none included. The caller
    validates it against the contract."""
    return {
        "operation": "interference",
        "geometry": list(geometry),
        "occurrences": [
            {"occurrence": each.path, "pn": each.pn, "placement": list(each.placement)} for each in instances
        ],
        "pairs": [{"a": one, "b": other} for one, other in pairs],
    }


def not_run(subjects: Sequence[str], why: str) -> list[CheckResult]:
    """One ``unknown`` result with ``interference.not_run`` for each of ``subjects``: the build couldn't ask the
    kernel, or its reply gave nothing to judge, as ``why`` says."""
    return [
        _unknown(subject, NOT_RUN, f"{subject} has no interference measurement, so it isn't judged: {why}.")
        for subject in subjects
    ]


def _unknown(subject: str, code: str, message: str) -> CheckResult:
    """The ``unknown`` build result of ``subject``'s ``no_interference``, with the finding ``code`` that says why."""
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=CHECK,
        subject=subject,
        status=CheckResultStatus.unknown,
        reason=code,
        message=message,
    )


def interference_results(
    asked: Sequence[tuple[str, str]],
    rows: Sequence[Pair2],
    instances: Sequence[Instance],
    interfaces: Mapping[str, ProjectInterface],
) -> list[CheckResult]:
    """One ``no_interference`` result for each pair of ``asked``, in order, judged from the kernel's ``rows`` against
    ``interfaces``. A pair the reply holds no row for, or more than one, is ``interference.not_run``: nothing is
    credited for a pair the kernel didn't measure. A row for a pair that wasn't asked is not read."""
    placed = {each.path: Placed(each.pn, each.placement) for each in instances}
    found: dict[frozenset[str], list[Pair2]] = {}
    for row in rows:
        found.setdefault(frozenset((row.a, row.b)), []).append(row)
    results = []
    for one, other in asked:
        measured = found.get(frozenset((one, other)), [])
        if len(measured) != 1:
            why = (
                "the kernel's reply holds " + ("no row" if not measured else "more than one row") + " for it"
            )
            results.extend(not_run([f"{one}+{other}"], why))
            continue
        (row,) = measured
        components = [each.model_dump(mode="json") for each in row.components]
        pair = Pair.model_validate(
            {"a": one, "b": other, "overlap_mm3": row.overlap_mm3, "components": components}
        )
        results.append(interference_result(pair, placed, interfaces))
    return results
