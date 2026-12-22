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
  on both ends needs the component inside both.
- A ``fit`` interface that names the pair and states no region on either end can't say where its overlap lies, so a
  component outside every region that does exist is *unlocalized*, with ``interference.fit_unlocalized``.
- Every other component is *unintended*.

The pair is ``fail`` when any component is unintended, else ``unknown`` when any is unlocalized, else ``pass``:
no overlap, or only intended components, which the message names by interface. A ``fail`` is never turned into an
unknown by another component (C-09).

An interface end names an occurrence by its instance path or by its part number, which stands for every occurrence
of the part. A bare id inside a placed subassembly (``ring`` for ``arm-l/ring``) names none, so an overlap it would
explain is not intended: nothing passes on a guess.

No check in v1 measures a fit or a clearance. A pair's interface that declares ``fit`` or ``clearance_mm`` is listed
in the result's report and message as "declared, not assessed", whatever the status, and no requirement is credited
by it (C-20)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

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
from pydantic import BaseModel

__all__ = [
    "CHECK",
    "FIT_UNLOCALIZED",
    "REGION_TOLERANCE_MM",
    "Placed",
    "declared_not_assessed",
    "interference_result",
    "subject_of",
]

CHECK: Final = "no_interference"
FIT_UNLOCALIZED: Final = "interference.fit_unlocalized"
REGION_TOLERANCE_MM: Final = 1e-6
"""How far a component's box may lie outside a region and still be inside it: the rounding of the kernel's bounds."""

_INTENDED: Final = "intended"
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


def subject_of(pair: Pair) -> str:
    """The subject of a pair's result: the two instance paths joined by ``+``, which no path holds."""
    return f"{pair.a}+{pair.b}"


def _names(end: ProjectInterfaceEnd, path: str, placed: Placed) -> bool:
    return end.occ in (path, placed.pn)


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


def _inside(box: Any, region: ProjectRegion, placement: Sequence[float]) -> bool:
    """Whether the world ``box`` lies inside ``region``, a box in the frame of the occurrence ``placement`` places."""
    for x in (box.min[0], box.max[0]):
        for y in (box.min[1], box.max[1]):
            for z in (box.min[2], box.max[2]):
                corner = _local((x, y, z), placement)
                if corner is None:
                    return False
                for value, low, high in zip(corner, region.min, region.max, strict=True):
                    if not low - REGION_TOLERANCE_MM <= value <= high + REGION_TOLERANCE_MM:
                        return False
    return True


def _verdict(
    component: Component, fits: Sequence[_Reading], pair: Pair, placed: Mapping[str, Placed]
) -> tuple[str, str | None]:
    """How one component reads against the pair's ``fit`` readings: intended, with the interface that explains it,
    unlocalized when a reading states no region, or unintended."""
    unlocalized = False
    for reading in fits:
        regions = [
            (end.region, placed[path].placement)
            for end, path in zip(reading.ends, (pair.a, pair.b), strict=True)
            if end.region is not None
        ]
        if not regions:
            unlocalized = True
        elif all(_inside(component.bbox, region, placement) for region, placement in regions):
            return _INTENDED, reading.interface
    return (_UNLOCALIZED if unlocalized else _UNINTENDED), None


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
    return CheckResultStatus.unknown if _UNLOCALIZED in kinds else CheckResultStatus.pass_


def _message(pair: Pair, status: CheckResultStatus, verdicts: Sequence[tuple[str, str | None]]) -> str:
    count = len(verdicts)
    if status is CheckResultStatus.fail:
        loose = sum(kind == _UNINTENDED for kind, _ in verdicts)
        return f"{pair.a} and {pair.b} overlap in {loose} of {count} component(s) outside every declared fit region."
    if status is CheckResultStatus.unknown:
        return (
            f"{pair.a} and {pair.b} overlap, and a fit interface that names them states no region, so the overlap "
            "can't be told from a collision."
        )
    if not count:
        return f"{pair.a} and {pair.b} don't overlap."
    cited = ", ".join(sorted({ident for _, ident in verdicts if ident}))
    return f"{pair.a} and {pair.b} overlap only inside the region of {cited}."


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
    fits = [each for each in readings if interfaces[each.interface].kind is ProjectInterfaceKind.fit]
    verdicts = [_verdict(component, fits, pair, placed) for component in pair.components]
    status = _outcome(verdicts)
    named = {each.interface for each in readings}
    declared = declared_not_assessed({ident: interfaces[ident] for ident in named})
    report = {
        "overlap_mm3": pair.overlap_mm3,
        "components": [
            {
                "volume_mm3": component.volume_mm3,
                "bbox": component.bbox.model_dump(mode="json"),
                "verdict": kind,
                "interface": ident,
            }
            for component, (kind, ident) in zip(pair.components, verdicts, strict=True)
        ],
        "declared_not_assessed": declared,
    }
    code = FIT_UNLOCALIZED if status is CheckResultStatus.unknown else None
    return _record(pair, status, code, _message(pair, status, verdicts) + _note(declared), report)
