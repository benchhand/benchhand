# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Safe Booleans: ``safe_cut``, ``safe_fuse`` and ``safe_intersect`` check their inputs and their result (spec 016,
FR-043, FR-044).

Each takes raw OCCT shapes or CadQuery or build123d ones, in any mix, and returns its result at the level of its first
argument: a raw shape for a raw shape or an object that only wraps one, a new workplane holding one object for a
CadQuery workplane, a CadQuery shape for a CadQuery shape, a build123d ``Part`` for a part or a part builder, and a
build123d shape for any other build123d shape. The arguments are never changed.

The inputs are checked in argument order, and the first that fails is reported, by its role (``source``, ``tool 1``,
``input 2``): it must be a shape (``TypeError``), not null, hold a solid, pass OCCT's B-rep check and have a positive
volume. A shape's volume is the space its solids occupy, so overlapping members of one input count once, and the
Boolean runs on that fused shape. ``safe_cut`` and ``safe_fuse`` each run one Boolean on copies of their inputs;
``safe_intersect`` runs one per input after the first, and checks each step.

The result must hold a solid, pass the B-rep check, hold no overlapping solid members, and have a volume inside the
bounds its inputs allow, widened on each side by :func:`volume_slack` of the volumes compared:

- a cut keeps between its source less the sum of its tools (never below zero) and its source;
- a fuse holds between its largest input and the sum of its inputs;
- an intersection holds between zero and its smaller input, and an intersection no larger than the slack of its
  smaller input is empty: the inputs don't overlap. The slack of the smaller input, not the larger, so a small valid
  intersection of a large solid is kept.

A refused edit raises :class:`SafeEditError`, a ``ValueError``, and accepts no result. A Boolean OCCT can't carry out
is one too, chained from the kernel's :class:`GeometryError`; any other exception passes through as it is. Too few
arguments is a plain ``ValueError``, raised before anything else.
"""

from __future__ import annotations

import importlib
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from . import _occ
from ._occ import GeometryError, volume_slack

__all__ = ["SafeEditError", "safe_cut", "safe_fuse", "safe_intersect"]

ACCEPTED = "must be a TopoDS_Shape or a CadQuery/build123d shape"
REFUSED = "no result was accepted"


class SafeEditError(ValueError):
    """A safe edit refused an input or its result, and accepted no result."""


def _mm3(volume: float) -> str:
    """A volume as a refusal states it: six significant digits, a half rounded away from zero, once the float noise
    past the twelfth digit is dropped, so 1.0156249999999998 reads 1.01563."""
    cleaned = Decimal(f"{volume:.12g}")
    if not cleaned:
        return "0"
    step = Decimal(1).scaleb(cleaned.adjusted() - 5)
    return f"{cleaned.quantize(step, rounding=ROUND_HALF_UP).normalize():f}"


@dataclass(frozen=True)
class _Input:
    """A checked input: its occupied shape and volume."""

    shape: Any
    volume: float


def _checked(edit: str, label: str, value: Any) -> _Input:
    """One input, checked, or the refusal that names it as ``<edit> <label>``."""
    name = f"{edit} {label}"
    shape = _occ.topods_shape(value)
    if shape is None:
        raise TypeError(f"{name} {ACCEPTED}, got {type(value).__name__}")
    if shape.IsNull():
        raise SafeEditError(f"{name} is a null shape")
    if not _occ.solids(shape):
        raise SafeEditError(f"{name} contains no solid")
    reason = _occ.invalid_reason(shape)
    if reason is not None:
        raise SafeEditError(f"{name} is not a valid B-rep ({reason}); repair it first")
    counted = _occ.volume(shape)
    if counted <= 0:
        raise SafeEditError(f"{name} has non-positive volume {_mm3(counted)} mm^3 (inside-out solid?)")
    occupied, volume = _occ.occupied(shape)
    return _Input(occupied, volume)


def _inputs(edit: str, values: Sequence[Any], role: str) -> list[_Input]:
    labels = ["source", *(f"{role} {index}" for index in range(1, len(values)))]
    return [_checked(edit, label, value) for label, value in zip(labels, values, strict=True)]


def _run(edit: str, operation: str, argument: Any, tools: list[Any]) -> Any:
    try:
        return _occ.boolean(operation, argument, tools)
    except GeometryError as error:
        raise SafeEditError(f"{edit}: {error}") from error


@dataclass(frozen=True)
class _Bounds:
    """What a result's volume may be, and what it is called in a refusal."""

    what: str
    lower: float
    upper: float
    compared: tuple[float, ...]


def _checked_result(edit: str, result: Any, bounds: _Bounds) -> float:
    """The result's volume, once it holds a solid, passes the B-rep check, holds no overlapping members and lies
    inside ``bounds``; else the refusal."""
    if not _occ.solids(result):
        raise SafeEditError(f"{edit} rejected an empty result: no solid remains; {REFUSED}")
    reason = _occ.invalid_reason(result)
    if reason is not None:
        raise SafeEditError(f"{edit} returned an invalid B-rep ({reason}); {REFUSED}")
    counted = _occ.volume(result)
    _, occupied = _occ.occupied(result)
    if abs(counted - occupied) > volume_slack(counted, occupied):
        raise SafeEditError(
            f"{edit} returned overlapping solid members ({_mm3(counted)} mm^3 counted, {_mm3(occupied)} occupied)"
        )
    slack = volume_slack(*bounds.compared, occupied)
    if not bounds.lower - slack <= occupied <= bounds.upper + slack:
        raise SafeEditError(
            f"{edit} rejected an impossible result: {bounds.what} volume {_mm3(occupied)} mm^3 is outside "
            f"[{_mm3(bounds.lower)}, {_mm3(bounds.upper)}] mm^3; {REFUSED}"
        )
    return occupied


def _wrapped(template: Any, result: Any) -> Any:
    """``result`` at the level of ``template``, the first argument."""
    root = type(template).__module__.partition(".")[0]
    if root == "cadquery":
        cadquery = importlib.import_module("cadquery")
        if isinstance(template, cadquery.Workplane):
            return template.newObject([cadquery.Shape.cast(result)])
        if isinstance(template, cadquery.Shape):
            return cadquery.Shape.cast(result)
    if root == "build123d":
        build123d = importlib.import_module("build123d")
        if isinstance(template, build123d.Part | build123d.BuildPart):
            return build123d.Part([build123d.Shape.cast(result)])
        if isinstance(template, build123d.Shape):
            return build123d.Shape.cast(result)
    return result


def safe_cut(source: Any, *tools: Any) -> Any:
    """``source`` less every one of ``tools``, in one Boolean."""
    if not tools:
        raise ValueError("safe_cut needs at least one tool")
    checked = _inputs("safe_cut", [source, *tools], "tool")
    kept, removed = checked[0].volume, sum(tool.volume for tool in checked[1:])
    result = _run("safe_cut", "cut", checked[0].shape, [tool.shape for tool in checked[1:]])
    volumes = tuple(each.volume for each in checked)
    _checked_result("safe_cut", result, _Bounds("remaining", max(0.0, kept - removed), kept, volumes))
    return _wrapped(source, result)


def safe_fuse(source: Any, *others: Any) -> Any:
    """The union of ``source`` and every one of ``others``, in one Boolean."""
    if not others:
        raise ValueError("safe_fuse needs at least two shapes")
    checked = _inputs("safe_fuse", [source, *others], "input")
    volumes = tuple(each.volume for each in checked)
    result = _run("safe_fuse", "fuse", checked[0].shape, [other.shape for other in checked[1:]])
    _checked_result("safe_fuse", result, _Bounds("union", max(volumes), sum(volumes), volumes))
    return _wrapped(source, result)


def safe_intersect(source: Any, *others: Any) -> Any:
    """The space ``source`` and every one of ``others`` share: one Boolean per other input, each step checked."""
    if not others:
        raise ValueError("safe_intersect needs at least two shapes")
    checked = _inputs("safe_intersect", [source, *others], "input")
    result, held = checked[0].shape, checked[0].volume
    for other in checked[1:]:
        result = _run("safe_intersect", "common", result, [other.shape])
        compared = (held, other.volume)
        held = _checked_result(
            "safe_intersect", result, _Bounds("intersection", 0.0, min(compared), compared)
        )
        if held <= volume_slack(min(compared)):
            raise SafeEditError(
                f"safe_intersect rejected an empty result: the inputs do not overlap; {REFUSED}"
            )
    return _wrapped(source, result)
