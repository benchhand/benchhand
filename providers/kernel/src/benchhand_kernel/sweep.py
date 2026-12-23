# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``joint_sweep`` operation of ``kernel/inspect``: each joint of a scene moved through its range, one side of
``nominal`` at a time (design-v8.7 §6 Motion sweeps, §14 M3.11; O20, C-02, C-03, C-23, K-6).

- **Poses.** Pinocchio poses the scene from the joint table (``benchhand_kernel.kinematics``). One joint moves and
  every other joint stays at ``nominal``. The moving occurrences are those that ride on the joint, and each is paired
  with every occurrence that doesn't.
- **Samples.** A pose every 1 deg or 1 mm from ``nominal`` to the range's end, the end itself last. At each sample
  every pair gets the exact overlap components (``measure.overlap_components``). A component that no qualified fit
  explains is an unintended overlap, a collision. FCL only orders the pairs, nearest first; it never clears one.
- **Between samples.** A sample proves nothing about the poses beside it. Between samples a step apart, every pose is
  within half a step of one of them, so no point of a moving occurrence is then more than ``r`` times half the step
  (in radians) from where it was, ``r`` being the farthest corner of its bounding box from the axis, or half the step
  for a prismatic joint. A pair is certified clear on the interval when its exact distance at both samples exceeds
  that bound. Otherwise the step is halved, only for the pairs not yet certified, down to 1/64 of the first step. At
  the floor an uncertified pair leaves the interval unbounded. The distance is the exact one between the boundaries
  (``measure.distance``), or the gap of the two bounding boxes where that already exceeds the bound, which is never
  more than it.
- **Fit regions.** A ``fit`` or ``contact`` interface whose regions all contain the joint's origin touches at every
  pose by design. Only those regions leave the clearance bound: each region is cut from the occurrence it is stated on,
  in that occurrence's own frame, so the rest of both occurrences is bounded like any other pair. When the cut fails,
  the pair has no bound and every interval is unbounded. At a sample, a component inside every region of a qualified
  fit, to within a rounding of the kernel's bounds, is intended. Unlike ``no_interference`` (M3.3b), a component that
  reaches a region's face is inside it, not on its boundary: a region is the box of its feature, and the overlap ends at
  the feature.
- **Result of a side.** ``fail`` at the first sample (halved ones included) with an unintended overlap, naming the
  pair, with ``measured`` the last first-step sample up to which every interval is certified clear. ``pass`` when
  every interval is certified. ``unknown`` otherwise: some interval or pair has no bound. A fixed joint is
  ``not_applicable``. Nothing is guessed: no interval is certified without a bound, and no overlap is dropped without
  a region.

The kernel needs python-fcl and pin for it: the build123d provider has both and the cadquery provider neither."""

from __future__ import annotations

import importlib.util
import itertools
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from benchhand_kernel import collision, measure, placement

AVAILABLE: Final = collision.AVAILABLE and importlib.util.find_spec("pinocchio") is not None
"""Whether this environment holds both libraries the sweep needs."""

STEP: Final = 1.0
"""The first step of a sweep: 1 deg for a revolute joint, 1 mm for a prismatic one."""
FLOOR: Final = STEP / 64
"""The smallest step the halving reaches."""
CLEAR_SLACK_MM: Final = 1e-6
"""What a distance must exceed the bound by: the rounding of OCCT's distance and of a pose."""
REGION_TOLERANCE_MM: Final = 1e-6
"""How far past a fit region's face a component's box may reach and still count as inside: the rounding of the
kernel's bounds. A fit's region is often the box of the feature it fits, so an overlap reaching its face is in it."""
MAX_UNBOUNDED: Final = 64
"""The most uncertified intervals a result lists, and the most it halves before it stops looking for more."""
COLLISION: Final = "sweep.collision"
UNBOUNDED: Final = "sweep.clearance_unbounded"
FIXED_JOINT: Final = "fixed_joint"

Matrix = tuple[float, ...]
Point = tuple[float, float, float]


class SweepError(ValueError):
    """A request the sweep can't be answered for: it is refused as a malformed query."""


@dataclass(frozen=True)
class Region:
    """A box in the frame of an occurrence, in mm."""

    low: Point
    high: Point


@dataclass(frozen=True)
class Fit:
    """A fit or contact interface of two occurrences, with the regions it states by occurrence, and the request's
    entry that the result repeats."""

    raw: Any
    regions: tuple[tuple[str, Region], ...]

    def names(self, one: str, other: str) -> bool:
        return {self.raw.a, self.raw.b} == {one, other}


@dataclass(frozen=True)
class Hit:
    """An unintended overlap at a pose."""

    pose: float
    moving: str
    other: str
    volume_mm3: float


@dataclass(frozen=True)
class Gap:
    """An interval of a pair that no clearance bound covers."""

    moving: str
    other: str
    start: float
    end: float


@dataclass
class Pair:
    """A moving occurrence and one that doesn't move with the joint, with the qualified fits that name them. ``rate``
    is how far, in mm, a point of the moving occurrence travels for one unit of the joint's travel at most.
    ``pieces`` is what each occurrence has left once its fit regions are cut, None for an occurrence with nothing
    left, or None as a whole for a pair with no fit to cut; ``separable`` is False when a cut failed."""

    moving: str
    other: str
    rate: float
    fits: tuple[Fit, ...] = ()
    pieces: tuple[Any, Any] | None = None
    separable: bool = True


def _local(point: Sequence[float], matrix: Sequence[float], who: str) -> Point:
    """``point`` in the frame ``matrix`` places an occurrence in."""
    try:
        rotation, translation = placement.rigid(matrix, who)
    except placement.PlacementError as failure:
        raise SweepError(str(failure)) from None
    shifted = [point[index] - translation[index] for index in range(3)]
    return tuple(  # type: ignore[return-value]
        sum(rotation[row][column] * shifted[row] for row in range(3)) for column in range(3)
    )


def _inside(bounds: tuple[Point, Point], region: Region, matrix: Sequence[float], who: str) -> bool:
    """Whether every corner of the world box ``bounds`` lies inside ``region`` of the occurrence ``matrix`` places,
    to within the rounding of the kernel's bounds."""
    for corner in itertools.product(*zip(*bounds, strict=True)):
        local = _local(corner, matrix, who)
        for value, low, high in zip(local, region.low, region.high, strict=True):
            if not low - REGION_TOLERANCE_MM <= value <= high + REGION_TOLERANCE_MM:
                return False
    return True


def _contains(region: Region, point: Sequence[float], matrix: Sequence[float], who: str) -> bool:
    local = _local(point, matrix, who)
    return all(low <= value <= high for value, low, high in zip(local, region.low, region.high, strict=True))


def _fits(request: Any, known: Mapping[str, Any]) -> list[Fit]:
    found = []
    for each in request.fits or []:
        for end in (each.a, each.b):
            if end not in known:
                raise SweepError(
                    f"the interface {each.id} names the occurrence {end}, which the request doesn't hold"
                )
        regions = tuple(
            (end, Region(tuple(box.min), tuple(box.max)))  # type: ignore[arg-type]
            for end, box in ((each.a, each.a_region), (each.b, each.b_region))
            if box is not None
        )
        found.append(Fit(each, regions))
    return found


class Scene:
    """The request's occurrences at nominal: each one's part, placement, shape and bounding box, and the remainders
    of parts once a fit region is cut."""

    def __init__(self, request: Any, shape_of: Callable[[str], Any]) -> None:
        self.nominal: dict[str, Matrix] = {}
        self.pn: dict[str, str] = {}
        for each in request.occurrences:
            if each.occurrence in self.nominal:
                raise SweepError("the occurrences name an occurrence twice")
            self.nominal[each.occurrence] = tuple(each.placement)
            self.pn[each.occurrence] = each.pn
        self.shape_of = shape_of
        self._placed: dict[str, Any] = {}
        self._boxes: dict[str, Any] = {}

    def part(self, path: str) -> Any:
        return self.shape_of(self.pn[path])

    def moved(self, path: str, matrix: Sequence[float], shape: Any = None) -> Any:
        """``shape``, or the part of ``path``, moved by ``matrix``."""
        try:
            return measure.placed(self.part(path) if shape is None else shape, matrix)
        except ValueError as failure:
            raise SweepError(f"the placement of {path}: {failure}") from None

    def at_nominal(self, path: str) -> Any:
        if path not in self._placed:
            self._placed[path] = self.moved(path, self.nominal[path])
        return self._placed[path]

    def box(self, path: str) -> Any:
        """The bounding box of a static occurrence."""
        if path not in self._boxes:
            self._boxes[path] = measure.box(self.at_nominal(path))
        return self._boxes[path]


class Pose:
    """The scene with one joint at a travel: the moving occurrences' placements, and their shapes and boxes, made once."""

    def __init__(self, scene: Scene, travel: float, moved: Mapping[str, Matrix]) -> None:
        self.scene = scene
        self.travel = travel
        self._moved = dict(moved)
        self._shapes: dict[str, Any] = {}
        self._boxes: dict[str, Any] = {}

    def matrix(self, path: str) -> Matrix:
        return self._moved.get(path) or self.scene.nominal[path]

    def shape(self, path: str) -> Any:
        if path not in self._moved:
            return self.scene.at_nominal(path)
        if path not in self._shapes:
            self._shapes[path] = self.scene.moved(path, self._moved[path])
        return self._shapes[path]

    def box(self, path: str) -> Any:
        if path not in self._moved:
            return self.scene.box(path)
        if path not in self._boxes:
            self._boxes[path] = measure.box(self.shape(path))
        return self._boxes[path]

    def meet(self, pair: Pair) -> bool:
        return not self.box(pair.moving).IsOut(self.box(pair.other))

    def gap(self, pair: Pair) -> float:
        """The distance of the two bounding boxes, which never exceeds the distance of what they hold."""
        return float(self.box(pair.moving).Distance(self.box(pair.other)))

    def apart(self, pair: Pair) -> float:
        """The exact distance of the pair, less its fit regions: inf when one occurrence has nothing left."""
        if pair.pieces is None:
            return measure.distance(self.shape(pair.moving), self.shape(pair.other))
        shapes = []
        for path, piece in zip((pair.moving, pair.other), pair.pieces, strict=True):
            if piece is None:
                return math.inf
            shapes.append(self.scene.moved(path, self.matrix(path), piece))
        return measure.distance(*shapes)


def _within(bounds: tuple[Point, Point], region: Region) -> bool:
    """Whether ``bounds``, a box in the region's own frame, lies inside it, to within the rounding of the bounds."""
    return all(
        low - REGION_TOLERANCE_MM <= bottom and top <= high + REGION_TOLERANCE_MM
        for bottom, top, low, high in zip(bounds[0], bounds[1], region.low, region.high, strict=True)
    )


def _inverse(matrix: Sequence[float], who: str) -> Matrix:
    """The placement that takes an occurrence placed by ``matrix`` back to its own frame."""
    try:
        rotation, translation = placement.rigid(matrix, who)
    except placement.PlacementError as failure:
        raise SweepError(str(failure)) from None
    rows = []
    for row in range(3):
        back = [rotation[column][row] for column in range(3)]
        rows.extend([*back, -sum(back[column] * translation[column] for column in range(3))])
    return (*rows, 0.0, 0.0, 0.0, 1.0)


class _Frames:
    """A pair's overlap components read in the frame of each occurrence a fit states a region on. A rotated
    occurrence's region is a box in its own frame, and a world box round a component says too little of it: the
    component's tight bounds are those of the overlap taken there. The components are matched by their order, the
    largest first, and unmatched ones are never read as inside."""

    def __init__(self, pair: Pair, pose: Pose, count: int) -> None:
        self._pair, self._pose, self._count = pair, pose, count
        self._found: dict[str, list[measure.Component]] = {}

    def bounds(self, path: str, index: int) -> tuple[Point, Point] | None:
        if path not in self._found:
            back = _inverse(self._pose.matrix(path), path)
            scene, pair, pose = self._pose.scene, self._pair, self._pose
            one, other = (scene.moved(each, back, pose.shape(each)) for each in (pair.moving, pair.other))
            self._found[path] = measure.overlap_components(one, other)
        found = self._found[path]
        return found[index].bounds if len(found) == self._count else None

    def holds(self, index: int, component: measure.Component, path: str, region: Region) -> bool:
        """Whether the component lies inside ``region`` of the occurrence ``path``: by its world box, else by its
        bounds in that occurrence's frame."""
        if _inside(component.bounds, region, self._pose.matrix(path), path):
            return True
        local = self.bounds(path, index)
        return local is not None and _within(local, region)


def _explained(index: int, component: measure.Component, pair: Pair, frames: _Frames) -> bool:
    """Whether a qualified fit of the pair explains the component: it lies inside every region the fit states."""
    return any(
        all(frames.holds(index, component, path, region) for path, region in fit.regions) for fit in pair.fits
    )


def _loose(pair: Pair, pose: Pose, found: Sequence[measure.Component]) -> list[measure.Component]:
    """The components of ``found`` that no qualified fit of the pair explains."""
    if not pair.fits:
        return list(found)
    frames = _Frames(pair, pose, len(found))
    return [each for index, each in enumerate(found) if not _explained(index, each, pair, frames)]


@dataclass(frozen=True)
class Joint:
    """A moving joint: its world axis and origin at nominal, its range and how its travel is measured."""

    ident: str
    revolute: bool
    origin: Point
    axis: Point
    nominal: float
    low: float
    high: float

    @property
    def unit(self) -> str:
        return "deg" if self.revolute else "mm"

    def rate(self, reach: float) -> float:
        """The most a point ``reach`` mm from the axis travels per unit of travel."""
        return reach * math.pi / 180 if self.revolute else 1.0

    def reach(self, box: Any) -> float:
        """How far the farthest corner of ``box`` is from the axis."""
        low, high = box.CornerMin(), box.CornerMax()
        corners = itertools.product((low.X(), high.X()), (low.Y(), high.Y()), (low.Z(), high.Z()))
        return max(self._from_axis(corner) for corner in corners)

    def _from_axis(self, corner: Sequence[float]) -> float:
        offset = [corner[index] - self.origin[index] for index in range(3)]
        along = sum(offset[index] * self.axis[index] for index in range(3))
        return math.dist(offset, [along * each for each in self.axis])


@dataclass
class Outcome:
    """What a side's sweep found: a collision, or the uncertified intervals, and how far it was certified."""

    certified: float = 0.0
    hit: Hit | None = None
    gaps: list[Gap] = field(default_factory=list)
    unbounded: bool = False


@dataclass(frozen=True)
class Run:
    """What both sides of a joint share: the scene, the kinematic model, the joint, the occurrences that move with
    it and their pairs."""

    scene: Scene
    model: Any
    joint: Joint
    moving: frozenset[str]
    pairs: Sequence[Pair]


class Side:
    """One side of one joint: samples, halving and the result."""

    def __init__(self, run: Run, side: str) -> None:
        self.scene, self.model, self.joint, self.moving = run.scene, run.model, run.joint, run.moving
        self.side = side
        pairs = run.pairs
        self.sign = -1.0 if side == "low" else 1.0
        self.travel = (
            self.joint.nominal - self.joint.low if side == "low" else self.joint.high - self.joint.nominal
        )
        self.pairs = list(pairs)
        self.bounded = [each for each in pairs if each.separable]
        self.samples = 0
        self._poses: dict[float, Pose] = {}
        self._apart: dict[tuple[float, str, str], float] = {}
        self._fcl = collision.CollisionModel(self.scene.shape_of)

    def pose(self, travel: float) -> Pose:
        if travel not in self._poses:
            value = self.joint.nominal + self.sign * travel
            matrices = self.model.placements({self.joint.ident: value})
            self._poses[travel] = Pose(self.scene, travel, {path: matrices[path] for path in self.moving})
        return self._poses[travel]

    def stops(self) -> list[float]:
        """The first-step samples: every whole step from nominal, then the end."""
        whole = list(range(int(math.floor(self.travel + 1e-9)) + 1))
        stops = [float(each) * STEP for each in whole]
        if self.travel - stops[-1] > 1e-9:
            stops.append(self.travel)
        return stops

    def sample(self, travel: float, pairs: Sequence[Pair]) -> Hit | None:
        """The first unintended overlap of ``pairs`` at ``travel``, the nearest pairs first."""
        self.samples += 1
        pose = self.pose(travel)
        meeting = [each for each in pairs if pose.meet(each)]
        for pair in collision.nearest_first(meeting, lambda each: self._mesh(each, pose)):
            found = measure.overlap_components(pose.shape(pair.moving), pose.shape(pair.other))
            loose = _loose(pair, pose, found)
            if loose:
                return Hit(travel, pair.moving, pair.other, sum(each.volume_mm3 for each in loose))
        return None

    def _mesh(self, pair: Pair, pose: Pose) -> float:
        one, other = ((self.scene.pn[path], pose.matrix(path)) for path in (pair.moving, pair.other))
        return self._fcl.mesh_distance(one, other)

    def _far(self, pair: Pair, travel: float, bound: float) -> bool:
        """Whether the pair's distance at ``travel`` exceeds ``bound``: by the boxes' gap when that does, else exactly."""
        pose = self.pose(travel)
        if pose.gap(pair) - CLEAR_SLACK_MM > bound:
            return True
        key = (travel, pair.moving, pair.other)
        if key not in self._apart:
            self._apart[key] = pose.apart(pair)
        return self._apart[key] - CLEAR_SLACK_MM > bound

    def cleared(self, pair: Pair, start: float, end: float) -> bool:
        """Whether no pose from ``start`` to ``end`` can bring the pair into contact."""
        bound = pair.rate * (end - start) / 2
        return self._far(pair, start, bound) and self._far(pair, end, bound)

    def certify(self, start: float, end: float, pairs: Sequence[Pair], found: Outcome) -> Hit | None:
        """Certify ``pairs`` clear from ``start`` to ``end``, halving where a bound is missing. The first collision
        found is returned; the intervals left unbounded are added to ``found``."""
        open_ = [each for each in pairs if not self.cleared(each, start, end)]
        if not open_:
            return None
        if (end - start) / 2 < FLOOR - 1e-12 or len(found.gaps) >= MAX_UNBOUNDED:
            found.gaps.extend(Gap(each.moving, each.other, start, end) for each in open_)
            found.unbounded = True
            return None
        middle = (start + end) / 2
        hit = self.sample(middle, open_)
        if hit is not None:
            return hit
        return self.certify(start, middle, open_, found) or self.certify(middle, end, open_, found)

    def walk(self) -> Outcome:
        """The sweep from nominal to the end: first-step samples in order, each interval certified once its end
        sample is clear."""
        found = Outcome()
        for pair in self.pairs:
            if not pair.separable:
                found.gaps.append(Gap(pair.moving, pair.other, 0.0, self.travel))
                found.unbounded = True
        stops = self.stops()
        found.hit = self.sample(stops[0], self.pairs)
        for start, end in itertools.pairwise(stops):
            if found.hit is not None:
                break
            found.hit = self.sample(end, self.pairs) or self.certify(start, end, self.bounded, found)
            if found.hit is None and not found.unbounded:
                found.certified = end
        return found


def _qualified(fits: Sequence[Fit], joint: Joint, scene: Scene) -> list[Fit]:
    """The fits whose regions all contain the joint's origin: the pairs the joint turns in."""
    return [
        each
        for each in fits
        if each.regions
        and all(_contains(region, joint.origin, scene.nominal[path], path) for path, region in each.regions)
    ]


def _remainder(scene: Scene, path: str, regions: Sequence[Region]) -> Any:
    """The part of ``path`` with ``regions`` cut from it, in its own frame: None when nothing is left."""
    shape: Any = scene.part(path)
    for region in regions:
        shape = measure.cut_box(shape, region.low, region.high)
        if shape is None:
            return None
    return shape


def _pair(scene: Scene, moving: str, other: str, rate: float, named: tuple[Fit, ...]) -> Pair:
    pair = Pair(moving, other, rate, named)
    if not named:
        return pair
    try:
        pair.pieces = (
            _remainder(scene, moving, [r for each in named for p, r in each.regions if p == moving]),
            _remainder(scene, other, [r for each in named for p, r in each.regions if p == other]),
        )
    except measure.MeasureError:
        pair.separable = False
    return pair


def _pairs(scene: Scene, joint: Joint, moving: frozenset[str], fits: Sequence[Fit]) -> list[Pair]:
    """Each moving occurrence against each occurrence that stays, in order of their paths."""
    pairs = []
    for path in sorted(moving):
        rate = joint.rate(joint.reach(measure.box(scene.at_nominal(path))))
        for other in sorted(set(scene.nominal) - moving):
            named = tuple(each for each in fits if each.names(path, other))
            pairs.append(_pair(scene, path, other, rate, named))
    return pairs


def _world_joint(each: Any, scene: Scene) -> Joint:
    """A moving joint of the request with its axis and origin taken into the world frame at nominal."""
    rotation, translation = placement.rigid(scene.nominal[each.parent], each.parent)
    origin = tuple(
        translation[row] + sum(rotation[row][column] * each.origin[column] for column in range(3))
        for row in range(3)
    )
    axis = [sum(rotation[row][column] * each.axis[column] for column in range(3)) for row in range(3)]
    length = math.hypot(*axis)
    unit = tuple(value / length for value in axis)
    return Joint(
        each.joint,
        each.type.value == "revolute",
        origin,  # type: ignore[arg-type]
        unit,  # type: ignore[arg-type]
        each.nominal,
        each.range[0],
        each.range[1],
    )


def _kinematics(request: Any, scene: Scene) -> Any:
    from benchhand_contracts.models.project.assembly_schema import ProjectJoint  # noqa: PLC0415

    from benchhand_kernel import kinematics  # noqa: PLC0415

    idents = [each.joint for each in request.joints]
    if len(set(idents)) != len(idents):
        raise SweepError("the joints name a joint twice")
    joints = {}
    for each in request.joints:
        if not each.range[0] <= each.nominal <= each.range[1]:
            raise SweepError(f"the nominal of joint {each.joint} is outside its range")
        joints[each.joint] = ProjectJoint.model_validate(
            {
                "type": each.type.value,
                "parent": each.parent,
                "child": each.child,
                "axis": each.axis,
                "origin": each.origin,
                "nominal": each.nominal,
                "range": each.range,
            }
        )
    try:
        return kinematics.Kinematics(joints, scene.nominal)
    except kinematics.KinematicsError as failure:
        raise SweepError(str(failure)) from None


def _gap_row(gap: Gap) -> dict[str, Any]:
    return {"a": gap.moving, "b": gap.other, "from": gap.start, "to": gap.end}


def _subject(side: Side, found: Outcome, left_out: list[dict[str, Any]]) -> dict[str, Any]:
    """The result of one side: the hit with the travel certified before it, or the intervals left unbounded, or the
    authored travel."""
    record: dict[str, Any] = {
        "joint": side.joint.ident,
        "side": side.side,
        "unit": side.joint.unit,
        "deflection_mm": collision.DEFLECTION_MM,
        "samples": side.samples,
        "left_out": left_out,
    }
    if found.hit is not None:
        hit = found.hit
        collided = {"pose": hit.pose, "a": hit.moving, "b": hit.other, "overlap_mm3": hit.volume_mm3}
        return {
            **record,
            "status": "fail",
            "reason": COLLISION,
            "measured": found.certified,
            "collision": collided,
        }
    if found.unbounded:
        gaps = sorted(found.gaps, key=lambda each: (each.start, each.moving, each.other))
        rows = [_gap_row(each) for each in gaps[:MAX_UNBOUNDED]]
        return {**record, "status": "unknown", "reason": UNBOUNDED, "unbounded": rows}
    return {**record, "status": "pass", "measured": side.travel}


def _joint_subjects(each: Any, scene: Scene, model: Any, fits: Sequence[Fit]) -> list[dict[str, Any]]:
    if each.type.value == "fixed":
        return [{"joint": each.joint, "status": "not_applicable", "reason": FIXED_JOINT}]
    joint = _world_joint(each, scene)
    moving = model.moving(joint.ident)
    qualified = _qualified(fits, joint, scene)
    pairs = _pairs(scene, joint, moving, qualified)
    used = [each for each in qualified if any(pair.fits and each in pair.fits for pair in pairs)]
    left_out = [fit.raw.model_dump(mode="json", exclude_none=True) for fit in used]
    subjects = []
    for name in ("low", "high"):
        side = Side(Run(scene, model, joint, moving, pairs), name)
        subjects.append(_subject(side, side.walk(), left_out))
    return subjects


def joint_sweep(request: Any, shape_of: Callable[[str], Any]) -> dict[str, Any]:
    """The ``values`` of a ``joint_sweep`` result for ``request``, whose parts' shapes ``shape_of`` gives by part
    number in their own frame. ``SweepError`` for a request that can't be answered."""
    scene = Scene(request, shape_of)
    model = _kinematics(request, scene)
    fits = _fits(request, scene.nominal)
    subjects: list[dict[str, Any]] = []
    for each in request.joints:
        subjects.extend(_joint_subjects(each, scene, model, fits))
    return {"subjects": subjects}
