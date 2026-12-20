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
``input 2``): it must be a shape (``TypeError``), not null, hold a solid, pass OCCT's B-rep check and have only solids
of positive signed volume, each measured on its own. Every input is checked before any Boolean runs, the fusing of an
input's own members included. A shape's volume is the space its solids occupy, so overlapping members of one input
count once, and the Boolean runs on that fused shape. ``safe_cut`` and ``safe_fuse`` each run one Boolean on copies of their inputs;
``safe_intersect`` runs one per input after the first, and checks each step.

The result must hold a solid, pass the B-rep check, hold no overlapping solid members, have a positive volume, and
have a volume inside the bounds its inputs allow, widened on each side by :func:`volume_slack` of the volumes compared:

- a cut keeps between its source less the sum of its tools (never below zero) and its source;
- a fuse holds between its largest input and the sum of its inputs;
- an intersection holds between zero and its smaller input, and an intersection no larger than the slack of its
  smaller input is empty: the inputs don't overlap. The slack of the smaller input, not the larger, so a small valid
  intersection of a large solid is kept.

``safe_cut`` and ``safe_fuse`` take an opt-in guard of keyword arguments (FR-045, see :mod:`benchhand_sdk.guards`):
``require_change``, ``expected_net_mm3`` with ``tolerance_mm3``, and for a fuse ``single_solid``. A result that breaks
one is refused with a finding that names it. Without them the edit keeps the generic contract above.

A refused edit raises :class:`SafeEditError`, a ``ValueError``, and accepts no result. A Boolean OCCT can't carry out
is one too, chained from the kernel's :class:`GeometryError`; any other exception passes through as it is. Too few
arguments, or a guard that is not well formed, is a plain ``ValueError``, raised before anything else.

The kernel's warnings from the edit's Booleans (FR-046) are kept by :mod:`benchhand_sdk.warnings` (the edit's own buffer, apart from the run's capped history) and, when the edit
is refused, added to its error text as ``; kernel warnings: ...``. They are for diagnosis only and never decide the
outcome.
"""

from __future__ import annotations

import importlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from . import _occ, warnings
from ._occ import GeometryError, volume_slack
from .guards import Guard
from .guards import mm3 as _mm3

__all__ = ["SafeEditError", "safe_cut", "safe_fuse", "safe_intersect"]

ACCEPTED = "must be a TopoDS_Shape or a CadQuery/build123d shape"
REFUSED = "no result was accepted"


class SafeEditError(ValueError):
    """A safe edit refused an input or its result, and accepted no result."""


@contextmanager
def _diagnosed() -> Iterator[None]:
    """Add the kernel warnings kept while the block ran to the text of the refusal it raises. The refusal is
    otherwise as it was, with its chain."""
    with warnings.collecting() as kept:
        try:
            yield
        except SafeEditError as error:
            if kept:
                error.args = (f"{error}; kernel warnings: {'; '.join(kept)}",)
            raise


@dataclass(frozen=True)
class _Input:
    """A checked input: its occupied shape and volume."""

    shape: Any
    volume: float


def _non_positive_member(shape: Any) -> tuple[int, int, float] | None:
    """The first solid of ``shape`` whose own signed volume isn't positive, as its number from 1, the count of
    solids and its volume, or None. Each member is measured on its own, so an inside-out solid can't hide behind a
    larger one in the same compound."""
    members = _occ.solids(shape)
    for number, member in enumerate(members, start=1):
        counted = _occ.volume(member)
        if counted <= 0:
            return number, len(members), counted
    return None


def _non_positive_input(name: str, shape: Any) -> str | None:
    found = _non_positive_member(shape)
    if found is None:
        return None
    number, count, counted = found
    which = "has" if count == 1 else f"has a solid (number {number}) with"
    return f"{name} {which} non-positive volume {_mm3(counted)} mm^3 (inside-out solid?)"


def _checked(edit: str, label: str, value: Any) -> Any:
    """One input's shape, checked, or the refusal that names it as ``<edit> <label>``. Nothing is fused here: no
    Boolean runs until every input has passed."""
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
    if (refusal := _non_positive_input(name, shape)) is not None:
        raise SafeEditError(refusal)
    return shape


def _inputs(edit: str, values: Sequence[Any], role: str) -> list[_Input]:
    """Every input checked in argument order, and only then each one's solids fused (a Boolean of its own)."""
    labels = ["source", *(f"{role} {index}" for index in range(1, len(values)))]
    shapes = [_checked(edit, label, value) for label, value in zip(labels, values, strict=True)]
    return [_Input(*_occ.occupied(shape)) for shape in shapes]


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
    found = _non_positive_member(result)
    if found is not None:
        raise SafeEditError(
            f"{edit} returned a solid with non-positive volume {_mm3(found[2])} mm^3; {REFUSED}"
        )
    counted = _occ.volume(result)
    _, occupied = _occ.occupied(result)
    if abs(counted - occupied) > volume_slack(counted, occupied):
        raise SafeEditError(
            f"{edit} returned overlapping solid members ({_mm3(counted)} mm^3 counted, {_mm3(occupied)} occupied)"
        )
    if occupied <= 0:
        raise SafeEditError(f"{edit} returned a non-positive volume {_mm3(occupied)} mm^3; {REFUSED}")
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


def _guarded(edit: str, guard: Guard, result: Any, *, source: float, occupied: float) -> None:
    """Refuse a ``result`` that breaks the caller's ``guard``, naming the broken condition."""
    finding = guard.broken(edit, solids=len(_occ.solids(result)), source=source, result=occupied)
    if finding is not None:
        raise SafeEditError(f"{finding}; {REFUSED}")


def safe_cut(
    source: Any,
    *tools: Any,
    require_change: bool = False,
    expected_net_mm3: float | None = None,
    tolerance_mm3: float | None = None,
) -> Any:
    """``source`` less every one of ``tools``, in one Boolean. The opt-in guard requires a change and a net removal
    of ``expected_net_mm3`` within ``tolerance_mm3``."""
    if not tools:
        raise ValueError("safe_cut needs at least one tool")
    guard = Guard(False, require_change, expected_net_mm3, tolerance_mm3)
    with _diagnosed():
        checked = _inputs("safe_cut", [source, *tools], "tool")
        kept, removed = checked[0].volume, sum(tool.volume for tool in checked[1:])
        result = _run("safe_cut", "cut", checked[0].shape, [tool.shape for tool in checked[1:]])
        volumes = tuple(each.volume for each in checked)
        bounds = _Bounds("remaining", max(0.0, kept - removed), kept, volumes)
        occupied = _checked_result("safe_cut", result, bounds)
        _guarded("safe_cut", guard, result, source=kept, occupied=occupied)
    return _wrapped(source, result)


def safe_fuse(
    source: Any,
    *others: Any,
    single_solid: bool = False,
    require_change: bool = False,
    expected_net_mm3: float | None = None,
    tolerance_mm3: float | None = None,
) -> Any:
    """The union of ``source`` and every one of ``others``, in one Boolean. The opt-in guard requires one solid, a
    change and a net gain of ``expected_net_mm3`` within ``tolerance_mm3``."""
    if not others:
        raise ValueError("safe_fuse needs at least two shapes")
    guard = Guard(single_solid, require_change, expected_net_mm3, tolerance_mm3)
    with _diagnosed():
        checked = _inputs("safe_fuse", [source, *others], "input")
        volumes = tuple(each.volume for each in checked)
        result = _run("safe_fuse", "fuse", checked[0].shape, [other.shape for other in checked[1:]])
        bounds = _Bounds("union", max(volumes), sum(volumes), volumes)
        occupied = _checked_result("safe_fuse", result, bounds)
        _guarded("safe_fuse", guard, result, source=volumes[0], occupied=occupied)
    return _wrapped(source, result)


def safe_intersect(source: Any, *others: Any) -> Any:
    """The space ``source`` and every one of ``others`` share: one Boolean per other input, each step checked."""
    if not others:
        raise ValueError("safe_intersect needs at least two shapes")
    with _diagnosed():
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
