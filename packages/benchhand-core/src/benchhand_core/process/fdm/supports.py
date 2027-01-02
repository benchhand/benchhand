# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``fdm.protect_supports``: the hinted orientation keeps supports off the part's ``[hints.fdm]`` ``protect`` faces
(design-v8.8 §14 M6.5; bead bhn-bn3w.9.16).

The kernel's ``support_map`` maps the part in its hinted orientation and in each quarter turn about a coordinate axis
(:data:`QUARTER_TURNS`), past the machine's calibrated ``overhang_max_deg``, else, for a machine that holds no
calibration, 45 degrees with basis ``generic``. It resolves each protected feature to its faces. A build with no machine
for the part, such as one whose saved machine snapshot it rejected, maps nothing, and the check is ``unknown`` with
``machine.missing``: the generic limit never stands in for a calibration the version saved (bead bhn-zr467). The check
judges the hinted map:

- **fail** when a protected face needs support, naming the feature and the face, or when a ray from an overhang
  lands on it, naming the feature, its face and the overhang's;
- **unknown** with ``support.unclassified`` when the kernel can't decide a protected face, with
  ``support.feature_unknown`` when a protected feature resolves to no face, and with ``measurement.missing`` when
  no map that answers the request came back;
- **pass** only when every face of every protected feature is in none of the map's lists, which the kernel states
  is exact.

A result that isn't a pass carries, as its report's ``next_action``, the quarter turns that fit the build volume
exactly and keep every protected face clean, least support area first. It is a suggestion: nothing writes
``orientation``, which is for the agent or the user to set. A part with no ``protect`` is ``not_applicable`` with
``protect.none``, and is never mapped."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultBasis,
    CheckResultStatus,
)
from benchhand_contracts.models.process.fdm_schema import FdmMachine
from benchhand_contracts.models.project.shared_schema import ProjectRotation
from benchhand_contracts.models.provider.protocol_schema import KernelSupportMap, KernelSupportMapPart
from pydantic import ValidationError

from benchhand_core.checks.mass import MEASUREMENT_MISSING
from benchhand_core.process.fdm import measured
from benchhand_core.process.fdm.hints import orientation_of
from benchhand_core.process.fdm.inputs import Inputs
from benchhand_core.process.fdm.orientation import oriented_extent
from benchhand_core.process.outcome import MACHINE_MISSING, Step, finish, ok, unknown
from benchhand_core.process.plugin import MeasureRequest

__all__ = [
    "GENERIC_OVERHANG_DEG",
    "PROTECT_NONE",
    "PROTECT_SUPPORTS",
    "QUARTER_TURNS",
    "SUPPORTS",
    "SUPPORT_FEATURE_UNKNOWN",
    "SUPPORT_UNCLASSIFIED",
    "orientations",
    "protect_supports",
    "request",
]

PROTECT_SUPPORTS = "fdm.protect_supports"
PROTECT_NONE = "protect.none"
SUPPORT_UNCLASSIFIED = "support.unclassified"
SUPPORT_FEATURE_UNKNOWN = "support.feature_unknown"
SUPPORTS = "supports"
"""The measurement key of the part's support map."""
GENERIC_OVERHANG_DEG = 45.0
"""The steepest overhang, in degrees from vertical, that prints without support where no calibration says."""
_EPSILON_MM = 1e-6
"""Millimetres of float noise that never make a turned part too big, as ``fdm.fits_build_volume`` allows."""

AS_MODELLED = "as-modelled"
QUARTER_TURNS: tuple[str | dict[str, Any], ...] = (
    AS_MODELLED,
    *({"axis": axis, "deg": deg} for axis in ([1, 0, 0], [0, 1, 0], [0, 0, 1]) for deg in (90, 180, 270)),
)
"""The orientations offered in place of a hinted one that fails: as modelled, and each quarter turn about x, y and z.
Each is one rotation a ``[hints.fdm]`` orientation can name, and each gives an exact extent."""


def _protect(i: Inputs) -> list[str]:
    hints = i.hints
    return [str(each) for each in hints.protect] if hints is not None and hints.protect else []


def overhang_limit(machine: FdmMachine | None) -> tuple[float, CheckResultBasis]:
    """The overhang threshold and its basis: the machine's calibrated ``overhang_max_deg``, else the generic 45."""
    calibrated = machine.calibrated.overhang_max_deg if machine is not None and machine.calibrated else None
    if calibrated is not None:
        return calibrated, CheckResultBasis.calibrated
    return GENERIC_OVERHANG_DEG, CheckResultBasis.generic


def orientations(i: Inputs) -> list[str | dict[str, Any]]:
    """The orientations the map is asked for: the hinted one first, then each quarter turn that isn't it."""
    hinted = orientation_of(i.hints.orientation if i.hints is not None else None)
    return [hinted, *(each for each in QUARTER_TURNS if each != hinted)]


def request(i: Inputs) -> MeasureRequest | None:
    """The ``support_map`` request of a part with ``protect``, None for one without."""
    protect = _protect(i)
    if not protect:
        return None
    limit, _ = overhang_limit(i.machine)
    arguments = {"protect": protect, "orientations": orientations(i), "overhang_max_deg": limit}
    return MeasureRequest(SUPPORTS, "support_map", arguments)


@dataclass(frozen=True)
class _Reply:
    features: dict[str, list[int]]
    maps: list[KernelSupportMap]


def _dumped(orientation: Any) -> Any:
    return orientation if isinstance(orientation, str) else orientation.model_dump(mode="json")


def _same(asked: Any, given: Any) -> bool:
    """Whether a map's orientation is the one asked: equal as JSON numbers, so 90 and 90.0 agree."""
    if isinstance(asked, str) or isinstance(given, str):
        return asked == given
    return [float(each) for each in asked["axis"]] == [float(each) for each in given["axis"]] and float(
        asked["deg"]
    ) == float(given["deg"])


def _reply(i: Inputs, asked: Sequence[Any]) -> _Reply | Step:
    """The part's map as it answers the request: one map per orientation asked, in its order, and each protected
    feature resolved once; else the unknown that says why it doesn't."""
    pn = i.part.pn
    found = i.measured.get(SUPPORTS)
    try:
        row = KernelSupportMapPart.model_validate(found)
    except ValidationError:
        return unknown(f"{pn}'s supports weren't mapped. Build again", MEASUREMENT_MISSING)
    if row.status.value != "mapped" or row.maps is None:
        return unknown(f"{pn}'s supports couldn't be mapped: {row.reason}", SUPPORT_UNCLASSIFIED)
    given = [_dumped(each.orientation) for each in row.maps]
    if len(given) != len(asked) or not all(_same(a, g) for a, g in zip(asked, given, strict=True)):
        return unknown(
            f"{pn}'s support map is for other orientations than the ones asked for. Build again",
            MEASUREMENT_MISSING,
        )
    features: dict[str, list[int]] = {}
    for each in row.features:
        if each.id in features:
            return unknown(
                f"{pn}'s support map lists the face {each.id} twice. Build again", MEASUREMENT_MISSING
            )
        if each.faces is None or each.unresolved is not None:
            message = (
                f"the protected face {each.id} of {pn} matches no face of the model: {each.unresolved}. Check its id "
                "and witness in features.json"
            )
            return unknown(message, SUPPORT_FEATURE_UNKNOWN)
        features[each.id] = [face.root for face in each.faces]
    missing = [name for name in _protect(i) if name not in features]
    if missing:
        return unknown(
            f"{pn}'s support map doesn't cover the protected faces {', '.join(missing)}. Build again",
            MEASUREMENT_MISSING,
        )
    return _Reply(features, list(row.maps))


Finding = tuple[Step, dict[str, Any]]
"""One protected face's step, with what it found as the report gives it."""


def _face_steps(name: str, face: int, found: KernelSupportMap, basis: CheckResultBasis) -> list[Finding]:
    """What the map says of one protected face: a fail when it needs support or supports land on it, an unknown
    when the kernel can't decide it; nothing when it is clean."""
    steps: list[Finding] = []
    where = {"feature": name, "face": face}
    if any(each.face == face for each in found.overhangs):
        step = Step(
            CheckResultStatus.fail,
            f"the protected face {name} (face {face}) overhangs and needs support",
            basis,
        )
        steps.append((step, {**where, "found": "needs_support"}))
    landed = next((each for each in found.landings if each.face == face), None)
    if landed is not None:
        came = [each.root for each in landed.from_]
        message = f"supports from face {', '.join(str(each) for each in came)} land on the protected face {name} (face {face})"
        steps.append(
            (Step(CheckResultStatus.fail, message, basis), {**where, "found": "landed", "from": came})
        )
    why = next((each.reason.value for each in found.unclassified if each.face == face), None)
    if why is not None:
        step = unknown(
            f"whether the protected face {name} (face {face}) needs or gets support can't be decided: {why}. Check it "
            "in your slicer's preview",
            SUPPORT_UNCLASSIFIED,
            basis,
        )
        steps.append((step, {**where, "found": "unclassified", "reason": why}))
    return steps


def _judged(
    protect: Sequence[str], reply: _Reply, found: KernelSupportMap, basis: CheckResultBasis
) -> list[Finding]:
    """The steps of every face of every protected feature in one map; none when all are clean."""
    return [
        each
        for name in protect
        for face in reply.features.get(name, [])
        for each in _face_steps(name, face, found, basis)
    ]


def _fits(i: Inputs, orientation: Any) -> bool:
    """Whether the part, turned so, fits the build volume exactly; False when that can't be shown."""
    box = measured.bounds(i.measured)
    if i.machine is None or box is None:
        return False
    turned = orientation if isinstance(orientation, str) else ProjectRotation.model_validate(orientation)
    extent = oriented_extent(box, turned)
    if extent is None or not extent.exact:
        return False
    volume = [axis.root for axis in i.machine.build_volume_mm]
    return all(size <= limit + _EPSILON_MM for size, limit in zip(extent.mm, volume, strict=True))


def _suggested(
    i: Inputs, protect: Sequence[str], reply: _Reply, basis: CheckResultBasis
) -> list[dict[str, Any]]:
    """The quarter turns that fit and keep every protected face clean, least support area first."""
    clean = [
        {"orientation": _dumped(each.orientation), "support_area_mm2": each.support_area_mm2}
        for each in reply.maps[1:]
        if not _judged(protect, reply, each, basis) and _fits(i, _dumped(each.orientation))
    ]
    return sorted(clean, key=lambda each: each["support_area_mm2"])


def _shown(orientation: Any) -> str:
    if isinstance(orientation, str):
        return orientation
    return f"{orientation['deg']:g} deg about {orientation['axis']}"


def protect_supports(i: Inputs) -> CheckResult:
    """Judge the hinted orientation's support map against ``protect`` (see the module)."""
    pn, protect = i.part.pn, _protect(i)
    if not protect:
        step = Step(
            CheckResultStatus.not_applicable,
            f"{pn}'s [hints.fdm] protects no face, so no face is kept free of supports",
            code=PROTECT_NONE,
        )
        return finish(pn, PROTECT_SUPPORTS, [step])
    if i.machine is None:
        message = f"{pn}'s supports aren't judged: the project names no FDM machine, so the overhang limit isn't known"
        return finish(pn, PROTECT_SUPPORTS, [unknown(message, MACHINE_MISSING)])
    limit, basis = overhang_limit(i.machine)
    reply = _reply(i, orientations(i))
    if isinstance(reply, Step):
        return finish(pn, PROTECT_SUPPORTS, [reply])
    judged = _judged(protect, reply, reply.maps[0], basis)
    steps = [step for step, _ in judged]
    report: dict[str, object] = {
        "overhang_max_deg": limit,
        "faces": reply.features,
        "hinted": [found for _, found in judged],
    }
    if not steps:
        message = (
            f"no support touches the protected faces {', '.join(protect)} at the {limit:g} deg overhang limit"
        )
        return finish(pn, PROTECT_SUPPORTS, [ok(message, basis)], report)
    turns = _suggested(i, protect, reply, basis)
    report["next_action"] = {"orientations": turns, "writes": "nothing: set [hints.fdm] orientation yourself"}
    if turns:
        hint = f"{len(turns)} quarter turns keep them clean, first {_shown(turns[0]['orientation'])}"
    else:
        hint = "no quarter turn is shown to fit and keep them clean"
    return finish(pn, PROTECT_SUPPORTS, [*steps, Step(steps[0].status, hint, basis, steps[0].code)], report)
