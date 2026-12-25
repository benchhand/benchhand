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
- **Between samples.** A sample proves nothing about the poses beside it. Between two samples, every pose is within
  half the motion the kinematic model evaluates between them of one of them: half the difference of the two
  configurations it is given, in radians or mm, not half the step requested, which the absolute joint value rounds
  (at a nominal of 2**48 deg half a degree turns 9/1024 rad). So no point of a moving occurrence is then more than
  ``r`` times that half turn from where it was, ``r`` being its distance from the axis, or that half for a prismatic
  joint. A
  point where the pair could meet on the interval lies in the other occurrence's bounding box and within that
  distance of the moving one's box at one of the two samples, so ``r`` is at most the farthest corner from the axis
  of what those boxes share, and of the moving occurrence's own box; where they share nothing the pair can't meet.
  A pair is certified clear on the interval when its exact distance at both samples exceeds that bound. Otherwise
  the step is halved, only for the pairs not yet certified, down to 1/64 of the first step. At
  the floor an uncertified pair leaves the interval unbounded. The search goes from ``nominal`` outwards: an interval
  is searched, its middle sample and then its earlier half first, before the sample at its end, so the collision a
  side reports is the earliest the search reaches. The distance is the exact one between the boundaries
  (``measure.distance``, spread over OCCT's thread pool, since it is most of a sweep's time), or the gap of the two
  bounding boxes where that already exceeds the bound, which is never more than it.
- **Fit regions.** A ``fit`` or ``contact`` interface whose regions all contain the joint's origin touches at every
  pose by design. Its regions leave the clearance bound as the sample rule allows and no further: a component the fit
  doesn't explain reaches outside one of its regions' strict interior, so it meets what is left of that region's
  occurrence once only that interior is cut, in that occurrence's own frame: the region shrunk by ``CUT_INSET_MM``,
  so the band a sample reads as its boundary stays in the bound. The fit's bound is each such remainder against the
  whole of the other occurrence; a remainder with nothing left, which the part's own bounds confirm, can't meet it. A
  pair is certified on an interval when one fit's bound, or with no fit the plain one, clears it. A fit whose cut
  fails bounds nothing and isn't left out. At a sample, a component is read against each region of a qualified fit
  as ``no_interference`` (M3.3b) reads it, by the
  shared rule of ``benchhand_contracts.fit_region``: inside it by more than the rounding of the kernel's bounds,
  outside it by more, or else on its boundary. A component inside every region of a fit is intended. One on the
  boundary of a fit's region, and outside none of them, is ambiguous: neither intended nor a collision. A component is
  read by its world box, and where that isn't inside, again by its own bounds in the region's frame, and the better
  reading stands: both boxes hold the component.
- **Result of a side.** ``fail`` at the earliest sample the search reaches with an unintended overlap, naming the
  pair, with ``measured`` the travel from ``nominal`` up to which every interval, halved ones included, is certified
  clear, and no further than the first ambiguous sample. ``pass`` when every interval is certified and no sample is ambiguous. Otherwise ``unknown``: with
  ``sweep.fit_boundary`` when a sample is, else with ``sweep.clearance_unbounded`` when some interval has no bound. A
  side with any travel at all has its end sampled and bounded. A fixed joint is ``not_applicable``. Nothing is
  guessed: no interval is certified without a bound, and no overlap is dropped without a region.

The kernel needs python-fcl and pin for it: the build123d provider has both and the cadquery provider neither."""

from __future__ import annotations

import importlib.util
import itertools
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from benchhand_contracts import fit_region

from benchhand_kernel import collision, measure, placement

AVAILABLE: Final = collision.AVAILABLE and importlib.util.find_spec("pinocchio") is not None
"""Whether this environment holds both libraries the sweep needs."""

STEP: Final = 1.0
"""The first step of a sweep: 1 deg for a revolute joint, 1 mm for a prismatic one."""
FLOOR: Final = STEP / 64
"""The smallest step the halving reaches."""
CLEAR_SLACK_MM: Final = 1e-6
"""What a distance must exceed the bound by: the rounding of OCCT's distance and of a pose."""
CUT_INSET_MM: Final = 2 * fit_region.REGION_TOLERANCE_MM
"""How far inside each face of a fit region its cut stops: the band a sample reads as the region's boundary, and as
much again for the bounds of a component, which may reach that far past the component itself."""
MAX_UNBOUNDED: Final = 64
"""The most uncertified intervals a result lists, and the most it halves before it stops looking for more."""
COLLISION: Final = "sweep.collision"
FIT_BOUNDARY: Final = "sweep.fit_boundary"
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
class Boundary:
    """A sample whose overlap of a pair is on the boundary of a fit region: ``interface`` is the first such fit."""

    pose: float
    moving: str
    other: str
    interface: str


@dataclass(frozen=True)
class Gap:
    """An interval of a pair that no clearance bound covers."""

    moving: str
    other: str
    start: float
    end: float


@dataclass(frozen=True)
class Piece:
    """One distance a clearance bound takes. With no ``path``, the whole of both occurrences. Otherwise what is left
    of the occurrence ``path`` once a fit region is cut, in its own frame, against the whole of the other one;
    ``shape`` is None when nothing is left, which meets nothing."""

    path: str | None = None
    shape: Any = None


WHOLE: Final = (Piece(),)
"""The bound of a pair with no fit that cuts: the distance of the two occurrences."""


@dataclass
class Pair:
    """A moving occurrence and one that doesn't move with the joint, with the qualified fits that name them. ``rate``
    is how far, in mm, a point of the moving occurrence travels for one unit of the joint's configuration, a radian or
    a mm, at most.
    ``bounds`` holds the pair's clearance bounds, one per fit whose regions were cut (``applied``), or the plain one:
    an interval is certified when every piece of one of them clears it."""

    moving: str
    other: str
    rate: float
    fits: tuple[Fit, ...] = ()
    bounds: tuple[tuple[Piece, ...], ...] = (WHOLE,)
    applied: tuple[Fit, ...] = ()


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


def _placed_in(bounds: tuple[Point, Point], region: Region, matrix: Sequence[float], who: str) -> str:
    """Where the world box ``bounds`` lies against ``region`` of the occurrence ``matrix`` places."""
    local = [_local(corner, matrix, who) for corner in fit_region.corners(*bounds)]
    return fit_region.containment(local, region.low, region.high)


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

    def apart(self, pair: Pair, piece: Piece) -> float:
        """The exact distance ``piece`` of the pair takes: inf when its remainder has nothing left."""
        if piece.path is None:
            return measure.distance(self.shape(pair.moving), self.shape(pair.other), parallel=True)
        if piece.shape is None:
            return math.inf
        opposite = pair.other if piece.path == pair.moving else pair.moving
        cut = self.scene.moved(piece.path, self.matrix(piece.path), piece.shape)
        return measure.distance(cut, self.shape(opposite), parallel=True)


_READINGS: Final = (fit_region.OUTSIDE, fit_region.BOUNDARY, fit_region.INSIDE)
"""The containments from the weakest to the strongest."""


def _corners(box: Any) -> tuple[Point, Point]:
    """The lowest and the highest corner of an OCCT bounding box, its gap included."""
    low, high = box.CornerMin(), box.CornerMax()
    return (low.X(), low.Y(), low.Z()), (high.X(), high.Y(), high.Z())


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


def _holds(component: measure.Component, pose: Pose, path: str, region: Region) -> str:
    """Where the component lies against ``region`` of the occurrence ``path``: by its world box, and where that isn't
    inside, by the tight bounds of the component itself taken back to that occurrence's frame, the better of the
    two. A rotated occurrence's region is a box in its own frame, and a world box round a component says too little
    of it."""
    matrix = pose.matrix(path)
    world = _placed_in(component.bounds, region, matrix, path)
    if world == fit_region.INSIDE or component.solid is None:
        return world
    back = pose.scene.moved(path, _inverse(matrix, path), component.solid)
    own = fit_region.containment(fit_region.corners(*measure.bounds_of(back)), region.low, region.high)
    return max(world, own, key=_READINGS.index)


def _located(component: measure.Component, pair: Pair, pose: Pose) -> tuple[str, str | None]:
    """How one component reads against the pair's qualified fits: inside every region of one, with its id; on the
    boundary of one and outside none of its regions, with the first such fit's id; or outside them all."""
    edge = None
    for fit in pair.fits:
        where = fit_region.worst(_holds(component, pose, path, region) for path, region in fit.regions)
        if where == fit_region.INSIDE:
            return where, fit.raw.id
        if where == fit_region.BOUNDARY and edge is None:
            edge = fit.raw.id
    return (fit_region.OUTSIDE, None) if edge is None else (fit_region.BOUNDARY, edge)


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
        """The most a point ``reach`` mm from the axis travels per unit of the configuration: a radian, or a mm."""
        return reach if self.revolute else 1.0

    def configuration(self, value: float) -> float:
        """The configuration the kinematic model is given for the joint at ``value``: radians, or mm
        (``kinematics.Kinematics``)."""
        return math.radians(value) if self.revolute else value

    def reach(self, box: Any) -> float:
        """How far the farthest corner of ``box`` is from the axis."""
        return self.farthest(*_corners(box))

    def farthest(self, low: Sequence[float], high: Sequence[float]) -> float:
        """How far the farthest corner of the box from ``low`` to ``high`` is from the axis: no point of the box is
        farther, since the distance from a line is convex."""
        corners = itertools.product(*zip(low, high, strict=True))
        return max(self._from_axis(corner) for corner in corners)

    def _from_axis(self, corner: Sequence[float]) -> float:
        offset = [corner[index] - self.origin[index] for index in range(3)]
        along = sum(offset[index] * self.axis[index] for index in range(3))
        return math.dist(offset, [along * each for each in self.axis])


@dataclass
class Outcome:
    """What a side's sweep found: a collision, or the uncertified intervals, and the travel from nominal up to which
    every interval is certified."""

    certified: float = 0.0
    hit: Hit | None = None
    gaps: list[Gap] = field(default_factory=list)
    boundaries: list[Boundary] = field(default_factory=list)

    def clear(self, start: float, end: float) -> None:
        """Record ``start`` to ``end`` certified: the certified travel grows when it reaches ``start``."""
        if self.certified == start:
            self.certified = end

    @property
    def measured(self) -> float:
        """The certified travel, stopped at the first sample on a fit region's boundary: an ambiguous pose is never
        credited as clear."""
        return min([self.certified, *(each.pose for each in self.boundaries)])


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
        self.samples = 0
        self._poses: dict[float, Pose] = {}
        self._apart: dict[tuple[float, str, str, int, int], float] = {}
        self._fcl = collision.CollisionModel(self.scene.shape_of)

    def value(self, travel: float) -> float:
        """The joint value ``travel`` from nominal on this side."""
        return self.joint.nominal + self.sign * travel

    def pose(self, travel: float) -> Pose:
        if travel not in self._poses:
            matrices = self.model.placements({self.joint.ident: self.value(travel)})
            self._poses[travel] = Pose(self.scene, travel, {path: matrices[path] for path in self.moving})
        return self._poses[travel]

    def stops(self) -> list[float]:
        """The first-step samples: every whole step from nominal, then the end whenever it lies past the last."""
        stops = [float(each) * STEP for each in range(int(math.floor(self.travel / STEP)) + 1)]
        if self.travel > stops[-1]:
            stops.append(self.travel)
        return stops

    def sample(self, travel: float, pairs: Sequence[Pair], found: Outcome) -> Hit | None:
        """The first unintended overlap of ``pairs`` at ``travel``, the nearest pairs first. Without one, the first
        pair whose overlap is on a fit region's boundary is added to ``found``."""
        self.samples += 1
        pose = self.pose(travel)
        meeting = [each for each in pairs if pose.meet(each)]
        edge = None
        for pair in collision.nearest_first(meeting, lambda each: self._mesh(each, pose)):
            components = measure.overlap_components(pose.shape(pair.moving), pose.shape(pair.other))
            read = [(each, *_located(each, pair, pose)) for each in components]
            loose = [each.volume_mm3 for each, where, _ in read if where == fit_region.OUTSIDE]
            if loose:
                return Hit(travel, pair.moving, pair.other, sum(loose))
            ident = next((ident for _, where, ident in read if where == fit_region.BOUNDARY), None)
            if edge is None and ident is not None:
                edge = Boundary(travel, pair.moving, pair.other, ident)
        if edge is not None:
            found.boundaries.append(edge)
        return None

    def _mesh(self, pair: Pair, pose: Pose) -> float:
        one, other = ((self.scene.pn[path], pose.matrix(path)) for path in (pair.moving, pair.other))
        return self._fcl.mesh_distance(one, other)

    def _far(self, pair: Pair, key: tuple[int, int], travel: float, bound: float) -> bool:
        """Whether the piece ``key`` of the pair's bounds is farther than ``bound`` at ``travel``."""
        cached = (travel, pair.moving, pair.other, *key)
        if cached not in self._apart:
            self._apart[cached] = self.pose(travel).apart(pair, pair.bounds[key[0]][key[1]])
        return self._apart[cached] - CLEAR_SLACK_MM > bound

    def cleared(self, pair: Pair, start: float, end: float) -> bool:
        """Whether no pose from ``start`` to ``end`` can bring the pair into an unintended overlap: the pair can't meet
        there at all, or the boxes are apart by more than the bound at both ends, or every piece of one of the pair's
        bounds is."""
        bound = self._bound(pair, start, end)
        if bound is None:
            return True
        if all(self.pose(each).gap(pair) - CLEAR_SLACK_MM > bound for each in (start, end)):
            return True
        return any(
            all(
                self._far(pair, (which, index), each, bound)
                for index in range(len(pieces))
                for each in (start, end)
            )
            for which, pieces in enumerate(pair.bounds)
        )

    def _bound(self, pair: Pair, start: float, end: float) -> float | None:
        """The most a point where the pair could meet travels from the nearer of ``start`` and ``end``, or None when
        the pair can't meet between them. Such a point is in the other occurrence's box and, at the nearer end, no
        farther than the moving occurrence's widest travel from its box: its distance from the axis is at most the
        farthest corner of where those boxes meet. The motion is half the configurations' difference the model evaluates
        at ``start`` and ``end``, whatever rounding the absolute joint value takes."""
        half = (
            abs(self.joint.configuration(self.value(end)) - self.joint.configuration(self.value(start))) / 2
        )
        travel = pair.rate * half + CLEAR_SLACK_MM
        (first_low, first_high), (last_low, last_high) = (
            _corners(self.pose(each).box(pair.moving)) for each in (start, end)
        )
        other_low, other_high = _corners(self.scene.box(pair.other))
        low = [
            max(min(one, other) - travel, static)
            for one, other, static in zip(first_low, last_low, other_low, strict=True)
        ]
        high = [
            min(max(one, other) + travel, static)
            for one, other, static in zip(first_high, last_high, other_high, strict=True)
        ]
        if any(one > other for one, other in zip(low, high, strict=True)):
            return None
        return min(pair.rate, self.joint.rate(self.joint.farthest(low, high))) * half

    def certify(self, start: float, end: float, pairs: Sequence[Pair], found: Outcome) -> Hit | None:
        """Certify ``pairs`` clear from ``start`` to ``end``, whose start is a clear sample, halving where a bound is
        missing. The earlier half is searched before the later one, and before a hit at the middle is returned, so
        the hit is the earliest the search reaches. Certified intervals extend ``found.certified``; those left
        unbounded are added to ``found``."""
        open_ = [each for each in pairs if not self.cleared(each, start, end)]
        if not open_:
            found.clear(start, end)
            return None
        if (end - start) / 2 < FLOOR - 1e-12 or len(found.gaps) >= MAX_UNBOUNDED:
            found.gaps.extend(Gap(each.moving, each.other, start, end) for each in open_)
            return None
        middle = (start + end) / 2
        hit = self.sample(middle, open_, found)
        earlier = self.certify(start, middle, open_, found)
        if earlier is not None or hit is not None:
            return earlier or hit
        return self.certify(middle, end, open_, found)

    def walk(self) -> Outcome:
        """The sweep from nominal to the end: each first-step interval searched, then the sample at its end."""
        found = Outcome()
        stops = self.stops()
        found.hit = self.sample(stops[0], self.pairs, found)
        for start, end in itertools.pairwise(stops):
            if found.hit is not None:
                break
            found.hit = self.certify(start, end, self.pairs, found) or self.sample(end, self.pairs, found)
        return found


def _qualified(fits: Sequence[Fit], joint: Joint, scene: Scene) -> list[Fit]:
    """The fits whose regions all contain the joint's origin: the pairs the joint turns in."""
    return [
        each
        for each in fits
        if each.regions
        and all(_contains(region, joint.origin, scene.nominal[path], path) for path, region in each.regions)
    ]


def _remainder(scene: Scene, path: str, region: Region) -> Piece:
    """What is left of the part of ``path`` once the strict interior of ``region`` is cut, in its own frame: the
    region shrunk by ``CUT_INSET_MM`` on every side, so the band a sample reads as the region's boundary stays in the
    remainder. Nothing is left only when the part's own bounds lie inside that interior; ``MeasureError`` when the
    interior has no volume, OCCT's cut fails, or it leaves nothing of a part that reaches past the interior."""
    low = tuple(each + CUT_INSET_MM for each in region.low)
    high = tuple(each - CUT_INSET_MM for each in region.high)
    part = scene.part(path)
    left = measure.cut_box(part, low, high)
    if left is None and fit_region.containment(fit_region.corners(*measure.bounds_of(part)), low, high) != (
        fit_region.INSIDE
    ):
        raise measure.MeasureError("the cut left nothing of a part that reaches past the region's interior")
    return Piece(path, left)


def _pair(scene: Scene, moving: str, other: str, rate: float, named: tuple[Fit, ...]) -> Pair:
    """The pair with a bound for each fit whose regions cut: each region's remainder against the whole of the other
    occurrence. A fit whose cut fails gives no bound and stays out of ``applied``."""
    bounds, applied = [], []
    for fit in named:
        try:
            bounds.append(tuple(_remainder(scene, path, region) for path, region in fit.regions))
        except measure.MeasureError:
            continue
        applied.append(fit)
    return Pair(moving, other, rate, named, tuple(bounds) or (WHOLE,), tuple(applied))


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


def _edge_row(edge: Boundary) -> dict[str, Any]:
    return {"pose": edge.pose, "a": edge.moving, "b": edge.other, "interface": edge.interface}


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
            "measured": found.measured,
            "collision": collided,
        }
    gaps = sorted(found.gaps, key=lambda each: (each.start, each.moving, each.other))
    rows = [_gap_row(each) for each in gaps[:MAX_UNBOUNDED]]
    if found.boundaries:
        edges = sorted(found.boundaries, key=lambda each: each.pose)[:MAX_UNBOUNDED]
        ambiguous = {
            **record,
            "status": "unknown",
            "reason": FIT_BOUNDARY,
            "boundary": [_edge_row(e) for e in edges],
        }
        return {**ambiguous, "unbounded": rows} if rows else ambiguous
    if rows:
        return {**record, "status": "unknown", "reason": UNBOUNDED, "unbounded": rows}
    return {**record, "status": "pass", "measured": side.travel}


def _joint_subjects(each: Any, scene: Scene, model: Any, fits: Sequence[Fit]) -> list[dict[str, Any]]:
    if each.type.value == "fixed":
        return [{"joint": each.joint, "status": "not_applicable", "reason": FIXED_JOINT}]
    joint = _world_joint(each, scene)
    moving = model.moving(joint.ident)
    qualified = _qualified(fits, joint, scene)
    pairs = _pairs(scene, joint, moving, qualified)
    used = [each for each in qualified if any(each in pair.applied for pair in pairs)]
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
