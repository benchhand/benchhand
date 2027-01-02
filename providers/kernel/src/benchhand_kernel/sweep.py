# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``joint_sweep`` operation of ``kernel/inspect``: each joint of a scene moved through its range, one side of
``nominal`` at a time (design-v8.7 §6 Motion sweeps, §14 M3.11; O20, C-02, C-03, C-23, K-6).

- **Poses.** Pinocchio poses the scene from the joint table (``benchhand_kernel.kinematics``). One joint moves and
  every other joint stays at ``nominal``. The moving occurrences are those that ride on the joint, and each is paired
  with every occurrence that doesn't.
- **Samples.** A pose at ``nominal``, then the whole travel certified at once where it can be, and split only where it
  can't, at a pose every 1 deg or 1 mm from ``nominal`` could take, the end itself sampled last (ADR-0035). At each
  sample every pair still open gets the exact overlap components (``measure.overlap_components``). A component that
  no qualified fit explains is an unintended overlap, a collision. FCL only orders the pairs, nearest first; it never
  clears one.
- **Between samples.** A sample proves nothing about the poses beside it. Between two samples, every pose is within
  half the motion the kinematic model evaluates between them of one of them. That motion is read from the two
  placements the model gives the moving occurrence, never from the configurations it was given: the displacement of
  a point is ``(R1 - R0) R0^-1 (p - t0) + (t1 - t0)``, an affine function of where the point is at the first sample,
  so over a box it is largest at a corner. It is exact for a prismatic joint, whose two rotations are the same, and a
  chord for a revolute one, whose arc strays from its nearer end by at most half the chord over ``cos(turn / 4)``,
  ``turn`` being the larger of the turn evaluated and the configurations' difference. ``MOTION_SLACK_MM`` is added
  for the rounding of that arithmetic. No point of the moving occurrence then travels farther than that from its
  place at the nearer sample, the largest at a corner of its box. A point where the pair could meet on the interval
  lies in the other occurrence's bounding box and within that distance of the moving one's box at one of the two
  samples; its chord is no more than the largest at a corner of what those boxes share, since a rigid motion moves
  every point as far as the others at its distance from the axis. Where they share nothing the pair can't meet. A
  pair is certified clear on the interval when its exact distance at both samples exceeds that bound, or, with no
  exact distance, when a certified lower bound does (``Side.certified``: the world boxes' gap or the parts' enclosing
  bounds placed as oriented boxes, ``oriented_gap``, which no OCCT distance enters), or when the certified bound at
  its start exceeds the most any point moves over it (conservative advancement). An OCCT distance stands only at the
  pose it was taken at, never carried to another: it can overestimate (OCCT #1123). The walk goes top down: the whole
  travel first, an interval split at a first-step sample, as far as conservative advancement clears every open pair
  when that is past the middle, only for the pairs it doesn't certify, and one longer than a step is certified
  without an exact distance when each of its first steps is. A first-step interval is halved, only for the pairs not
  yet certified, down to 1/64 of the first step. At the floor an uncertified pair leaves the interval unbounded. An
  interval is searched, its split or middle sample and then its earlier part first, before its later part, so the
  collision a side reports is the earliest the search reaches. The distance is the exact one between the boundaries
  (``measure.distance``, spread over OCCT's thread pool, since it is most of a sweep's time).
- **Magnitudes.** A request whose placements or joint values hold a number beyond ``MAX_MAGNITUDE`` (1e6 mm or
  deg) in magnitude is refused before anything is posed, as a rule of the kernel's admission, not of the wire. At ``2**48`` each evaluated pose
  rounds by more than the 1/64 a sweep resolves; at 1e6 a float's spacing is about 1e-10.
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
- **Press fits.** A ``fit`` that states no region and carries ``surfaces``, the mating surfaces of a press fit that
  states its limits, is resolved once (``benchhand_kernel.fit_surface``); one that doesn't resolve explains nothing.
  At each sample, for every pair it names, a component that lies on its surfaces no deeper than its ``max_depth_mm``
  is intended, as ``interference`` reads it: the same test at every pose, so a part that slips off its seat collides
  and the fit is no exemption for the pair. It bounds no interval between samples, which only a distance or a fit
  region certifies, so a pair that stays engaged leaves its intervals unbounded. A resolved one that names a swept
  pair is listed in ``left_out``.
- **Result of a side.** ``fail`` at the earliest sample the search reaches with an unintended overlap, naming the
  pair, with ``measured`` the travel from ``nominal`` up to which every interval, halved ones included, is certified
  clear, and no further than the first ambiguous sample. ``pass`` when every interval is certified and no sample is ambiguous. Otherwise ``unknown``: with
  ``sweep.fit_boundary`` when a sample is, else with ``sweep.clearance_unbounded`` when some interval has no bound. A
  side with any travel at all has its end sampled and bounded. A fixed joint is ``not_applicable``. Nothing is
  guessed: no interval is certified without a bound, and no overlap is dropped without a region.
- **Reuse.** A request's ``sweep`` names the joints to sweep; the scene is still posed from the whole joint table,
  so a joint's subjects are the same as in a sweep of every joint. For a host that negotiated ``REUSE``, each swept
  side also gives ``moving``, its moving occurrences, ``engaged``, each static occurrence whose box met a moving one
  at a sample or that took an exact distance or a halving, and ``envelope``: at most ``MAX_ENVELOPE`` world boxes,
  each the union over consecutive first-step intervals up to the collision of the moving occurrences' boxes at the
  samples in them, grown by each first step's or halved interval's motion bound and ``CLEAR_SLACK_MM``; the bound of
  an interval of several steps reads a static box only where a step's would. A static occurrence's box is its part's tight
  bounds (``measure.bounds_of``, the ``bounds_mm`` its build record stores) placed at nominal: the box round the eight
  placed corners, as the host's lookup places the record's. OCCT's plain box of an unmeshed spline can reach its
  control poles, far past the geometry, so a box the host can't recompute would let a static occurrence the lookup
  reads as clear be engaged. A static occurrence whose box stays outside the envelope meets no moving box at a
  sample and can't meet one between samples, so it takes no distance and no halving and can't change the side's
  result (result cache design §4, §5.6). Those three fields are given side by side in order while the whole reply
  fits the budget the caller gives; the side they first don't fit and every later one keep their results without
  them and aren't reused.

The kernel needs python-fcl and pin for it: the build123d provider has both and the cadquery provider neither."""

from __future__ import annotations

import bisect
import importlib.util
import itertools
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from benchhand_contracts import fit_region
from benchhand_provider import framing

from benchhand_kernel import collision, fit_surface, measure, placement

AVAILABLE: Final = collision.AVAILABLE and importlib.util.find_spec("pinocchio") is not None
"""Whether this environment holds both libraries the sweep needs."""

STEP: Final = 1.0
"""The first step of a sweep: 1 deg for a revolute joint, 1 mm for a prismatic one."""
FLOOR: Final = STEP / 64
"""The smallest step the halving reaches."""
CLEAR_SLACK_MM: Final = 1e-6
"""What a distance must exceed the bound by: the rounding of OCCT's distance and of a pose."""
MOTION_SLACK_MM: Final = 1e-9
"""What the motion between two samples is padded by: the rounding of reading it from the two placements, whose
numbers are at most ``MAX_MAGNITUDE``."""
MAX_MAGNITUDE: Final = 1e6
"""The largest magnitude, in mm or deg, of a number of a placement or of a joint's ``axis``, ``origin``, ``nominal``
or ``range`` that a sweep admits. A float's spacing there is about 1e-10, many
orders under the 1/64 mm or deg a sweep resolves."""
MAX_TURN: Final = math.pi / 2
"""The largest turn between two samples whose arc the chord bounds; a sweep's steps of at most 1 deg never reach it."""
CUT_INSET_MM: Final = 2 * fit_region.REGION_TOLERANCE_MM
"""How far inside each face of a fit region its cut stops: the band a sample reads as the region's boundary, and as
much again for the bounds of a component, which may reach that far past the component itself."""
MAX_UNBOUNDED: Final = 64
"""The most uncertified intervals a result lists, and the most it halves before it stops looking for more."""
REUSE: Final = "sweep-reuse"
"""The feature a host negotiates to be given each side's ``moving``, ``engaged`` and ``envelope``."""
MAX_ENVELOPE: Final = 64
"""The most boxes a side's swept envelope holds: consecutive first-step intervals share one past that."""
AXIS_FLOOR: Final = 1e-9
"""The shortest cross product of two box edges ``oriented_gap`` projects on: two edges nearer parallel add no axis."""
STEP_SLACK: Final = 1e-12
"""The rounding a first-step interval's length may carry past ``STEP``."""
COLLISION: Final = "sweep.collision"
FIT_BOUNDARY: Final = "sweep.fit_boundary"
UNBOUNDED: Final = "sweep.clearance_unbounded"
FIXED_JOINT: Final = "fixed_joint"

Matrix = tuple[float, ...]
Point = tuple[float, float, float]


class SweepError(ValueError):
    """A request the sweep can't be answered for: it is refused as a malformed query."""


def bounded(values: Sequence[float], what: str) -> None:
    """Refuse ``values`` when a number is beyond ``MAX_MAGNITUDE`` in magnitude, naming ``what`` holds it."""
    if not all(abs(each) <= MAX_MAGNITUDE for each in values):
        raise SweepError(
            f"{what} holds a number beyond {MAX_MAGNITUDE:g} in magnitude, the most a sweep admits"
        )


def _admit(request: Any) -> None:
    """Refuse a request with a number beyond ``MAX_MAGNITUDE``. This is the kernel's admission rule, not a rule of the
    wire: the contract bounds none of these numbers, so a request past it reaches here and reads ``unknown`` on the
    host, never ``pass``."""
    for each in request.occurrences:
        bounded(each.placement, f"the placement of {each.occurrence}")
    for each in request.joints:
        for name in ("axis", "origin", "range"):
            bounded(getattr(each, name), f"the {name} of joint {each.joint}")
        bounded((each.nominal,), f"the nominal of joint {each.joint}")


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
    surfaces: fit_surface.Surfaces | None = None
    """A press fit's resolved mating surfaces, for a fit that states its limits and no region."""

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
    """A moving occurrence and one that doesn't move with the joint, with the qualified fits that name them.
    ``bounds`` holds the pair's clearance bounds, one per fit whose regions were cut (``applied``), or the plain one:
    an interval is certified when every piece of one of them clears it."""

    moving: str
    other: str
    fits: tuple[Fit, ...] = ()
    bounds: tuple[tuple[Piece, ...], ...] = (WHOLE,)
    applied: tuple[Fit, ...] = ()
    surfaced: tuple[Fit, ...] = ()
    """The press fits whose surfaces resolved, which explain a component at a sample and bound no interval."""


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


def _fits(request: Any, scene: Scene, features_of: Callable[[str], Mapping[str, Any]] | None) -> list[Fit]:
    found = []
    for each in request.fits or []:
        for end in (each.a, each.b):
            if end not in scene.nominal:
                raise SweepError(
                    f"the interface {each.id} names the occurrence {end}, which the request doesn't hold"
                )
        regions = tuple(
            (end, Region(tuple(box.min), tuple(box.max)))  # type: ignore[arg-type]
            for end, box in ((each.a, each.a_region), (each.b, each.b_region))
            if box is not None
        )
        surfaces = None if regions else _surfaces(each, scene, features_of)
        found.append(Fit(each, regions, surfaces))
    return found


def _surfaces(
    fit: Any, scene: Scene, features_of: Callable[[str], Mapping[str, Any]] | None
) -> fit_surface.Surfaces | None:
    """The resolved surfaces of a regionless press fit, or None when it states none or they don't resolve, so it
    explains nothing."""
    stated = fit.surfaces
    if stated is None or fit.kind.value != "fit":
        return None
    if stated.hole not in (fit.a, fit.b):
        raise SweepError(
            f"the interface {fit.id} holds its hole in {stated.hole}, which is neither of its ends"
        )
    if features_of is None:
        return None
    shaft = fit.b if stated.hole == fit.a else fit.a
    hole_pn, shaft_pn = scene.pn[stated.hole], scene.pn[shaft]
    try:
        diameter = stated.hole_diameter_mm
        return fit_surface.resolve(
            scene.shape_of(hole_pn),
            features_of(hole_pn).get(stated.hole_feature),
            scene.shape_of(shaft_pn),
            features_of(shaft_pn).get(stated.shaft_feature),
            None if diameter is None else (diameter.min, diameter.max),
        )
    except (fit_surface.Unresolved, measure.MeasureError):
        return None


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
        self._bounds: dict[str, measure.Bounds] = {}
        self._enclosing: dict[str, measure.Bounds] = {}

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
        """The box of a static occurrence: its part's tight bounds in the part's frame, the ``bounds_mm`` of its build
        record, placed at nominal, the box round the eight placed corners. It holds the occurrence, and the host's
        lookup can place the record's bounds the same way."""
        if path not in self._boxes:
            pn = self.pn[path]
            if pn not in self._bounds:
                self._bounds[pn] = measure.bounds_of(self.part(path))
            self._boxes[path] = _placed_box(self._bounds[pn], self.nominal[path])
        return self._boxes[path]

    def enclosing(self, path: str) -> measure.Bounds:
        """The bounds of the part of ``path`` in its own frame that never cut it (``measure.enclosing_bounds_of``): the
        box a certified lower bound places."""
        pn = self.pn[path]
        if pn not in self._enclosing:
            self._enclosing[pn] = measure.enclosing_bounds_of(self.part(path))
        return self._enclosing[pn]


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

    def oriented_gap(self, pair: Pair) -> float:
        """A certified lower bound of the pair's distance read from no OCCT distance: the gap of each part's
        enclosing bounds, placed in the world as an oriented box (``oriented_gap``)."""
        return oriented_gap(
            (self.scene.enclosing(pair.moving), self.matrix(pair.moving)),
            (self.scene.enclosing(pair.other), self.matrix(pair.other)),
        )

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


def _placed_box(bounds: measure.Bounds, matrix: Sequence[float]) -> Any:
    """The OCCT box round the eight corners of ``bounds`` placed by the row-major ``matrix``."""
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415

    found = Bnd_Box()
    for x, y, z in fit_region.corners(*bounds):
        found.Update(
            *(
                matrix[row] * x + matrix[row + 1] * y + matrix[row + 2] * z + matrix[row + 3]
                for row in (0, 4, 8)
            )
        )
    return found


def _world_corners(bounds: measure.Bounds, matrix: Sequence[float]) -> list[Point]:
    """The eight corners of ``bounds`` placed by the row-major ``matrix``."""
    return [
        tuple(  # type: ignore[misc]
            matrix[row] * x + matrix[row + 1] * y + matrix[row + 2] * z + matrix[row + 3] for row in (0, 4, 8)
        )
        for x, y, z in fit_region.corners(*bounds)
    ]


def _axes(one: Sequence[float], other: Sequence[float]) -> list[Point]:
    """The separating axes of two placed boxes: each box's three edge directions and the nine cross products."""
    edges = [
        tuple(matrix[row + column] for row in (0, 4, 8)) for matrix in (one, other) for column in range(3)
    ]
    crossed = [
        (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
        for a in edges[:3]
        for b in edges[3:]
    ]
    return [*edges, *crossed]  # type: ignore[list-item]


def oriented_gap(
    one: tuple[measure.Bounds, Sequence[float]], other: tuple[measure.Bounds, Sequence[float]]
) -> float:
    """A lower bound of the distance between two placed boxes, each given as its bounds in its own frame and the
    row-major matrix that places it: the largest gap between their projections on a separating axis, or 0. No
    point of the one lies nearer a point of the other than along any unit axis, and a placed box projects onto an
    axis between its lowest and its highest corner, so the bound never exceeds the distance of what the boxes hold.
    It reads no OCCT distance, so no overestimate of one can reach it (OCCT #1123, bead bhn-zqruu)."""
    first, second = (_world_corners(bounds, matrix) for bounds, matrix in (one, other))
    best = 0.0
    for axis in _axes(one[1], other[1]):
        length = math.hypot(*axis)
        if length < AXIS_FLOOR:
            continue
        low_a, high_a = _projected(first, axis)
        low_b, high_b = _projected(second, axis)
        best = max(best, (low_b - high_a) / length, (low_a - high_b) / length)
    return best


def _projected(corners: Sequence[Point], axis: Point) -> tuple[float, float]:
    along = [corner[0] * axis[0] + corner[1] * axis[1] + corner[2] * axis[2] for corner in corners]
    return min(along), max(along)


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


def _located(
    component: measure.Component, pair: Pair, pose: Pose, found: measure.Overlap
) -> tuple[str, str | None]:
    """How one component reads against the pair's qualified fits: inside every region of one, or lying on a press
    fit's surfaces within its depth, with its id; on the boundary of one and outside none of its regions, with the
    first such fit's id; or outside them all."""
    edge = None
    for fit in pair.fits:
        where = fit_region.worst(_holds(component, pose, path, region) for path, region in fit.regions)
        if where == fit_region.INSIDE:
            return where, fit.raw.id
        if where == fit_region.BOUNDARY and edge is None:
            edge = fit.raw.id
    for fit in pair.surfaced:
        if _explains(fit, component, pose, found):
            return fit_region.INSIDE, fit.raw.id
    return (fit_region.OUTSIDE, None) if edge is None else (fit_region.BOUNDARY, edge)


def _explains(fit: Fit, component: measure.Component, pose: Pose, found: measure.Overlap) -> bool:
    """Whether the press fit explains ``component`` at ``pose``: it lies on the fit's surfaces, no deeper than the
    request's most (``fit_surface.read``). A reading that fails explains nothing."""
    stated = fit.raw.surfaces
    assert fit.surfaces is not None and stated is not None  # only a resolved fit is surfaced
    shaft = fit.raw.b if stated.hole == fit.raw.a else fit.raw.a
    try:
        read = fit_surface.read(
            component,
            found,
            (pose.shape(stated.hole), pose.shape(shaft)),
            fit.surfaces,
            pose.matrix(stated.hole),
        )
    except measure.MeasureError:
        return False
    return read.located and read.depth_mm is not None and read.depth_mm <= stated.max_depth_mm


@dataclass(frozen=True)
class Joint:
    """A moving joint: its world origin at nominal, its range and how its travel is measured."""

    ident: str
    revolute: bool
    origin: Point
    nominal: float
    low: float
    high: float

    @property
    def unit(self) -> str:
        return "deg" if self.revolute else "mm"

    def configuration(self, value: float) -> float:
        """The configuration the kinematic model is given for the joint at ``value``: radians, or mm
        (``kinematics.Kinematics``)."""
        return math.radians(value) if self.revolute else value


def _inverted(rotation: Sequence[Sequence[float]]) -> list[list[float]]:
    """The inverse of a 3x3 matrix whose determinant is near 1: its adjugate over its determinant. A placement's
    rotation is a rotation only within ``placement.TOLERANCE``, so its transpose isn't its inverse."""
    (a, b, c), (d, e, f), (g, h, i) = rotation
    adjugate = [
        [e * i - f * h, c * h - b * i, b * f - c * e],
        [f * g - d * i, a * i - c * g, c * d - a * f],
        [d * h - e * g, b * g - a * h, a * e - b * d],
    ]
    determinant = a * adjugate[0][0] + b * adjugate[1][0] + c * adjugate[2][0]
    return [[value / determinant for value in row] for row in adjugate]


@dataclass(frozen=True)
class Motion:
    """How the kinematic model moves an occurrence between two samples, read from the two placements it gives it: a
    point at ``p`` at the first is displaced by ``turn (p - start) + shift``. ``reach`` is the most a point strays
    from the nearer of its two places for a chord of 1 mm: 1/2 for a straight motion, more for an arc, and inf for a
    turn past ``MAX_TURN``."""

    turn: tuple[Point, Point, Point]
    start: Point
    shift: Point
    reach: float

    @classmethod
    def between(cls, first: Matrix, last: Matrix, who: str, least_turn: float) -> Motion:
        """The motion from the placement ``first`` to ``last``; ``least_turn`` is the turn, in radians, the arc takes at
        least. ``(R1 - R0)`` is taken first, so the two equal rotations of a prismatic joint give a turn of 0."""
        try:
            (r0, t0), (r1, t1) = placement.rigid(first, who), placement.rigid(last, who)
        except placement.PlacementError as failure:
            raise SweepError(str(failure)) from None
        back = _inverted(r0)
        apart = [[r1[row][k] - r0[row][k] for k in range(3)] for row in range(3)]
        turn = tuple(
            tuple(sum(apart[row][k] * back[k][column] for k in range(3)) for column in range(3))
            for row in range(3)
        )
        spin = math.hypot(turn[2][1] - turn[1][2], turn[0][2] - turn[2][0], turn[1][0] - turn[0][1]) / 2
        angle = max(math.atan2(spin, 1 + (turn[0][0] + turn[1][1] + turn[2][2]) / 2), least_turn)
        reach = 1 / (2 * math.cos(angle / 4)) if angle < MAX_TURN else math.inf
        shift = tuple(t1[index] - t0[index] for index in range(3))
        return cls(turn, t0, shift, reach)  # type: ignore[arg-type]

    def chord(self, point: Sequence[float]) -> float:
        """How far the point at ``point`` at the first sample is from its place at the last."""
        offset = [point[index] - self.start[index] for index in range(3)]
        return math.hypot(
            *(self.shift[row] + sum(self.turn[row][k] * offset[k] for k in range(3)) for row in range(3))
        )

    def strays(self, low: Sequence[float], high: Sequence[float]) -> float:
        """The most a point of the box from ``low`` to ``high`` strays from the nearer of its places at the two samples,
        with ``MOTION_SLACK_MM``: the chord is largest at a corner, since it is the length of an affine function."""
        if math.isinf(self.reach):
            return math.inf
        corners = itertools.product(*zip(low, high, strict=True))
        return self.reach * max(self.chord(corner) for corner in corners) + MOTION_SLACK_MM

    def sweeps(self, low: Sequence[float], high: Sequence[float]) -> float:
        """The most a point of the box from ``low`` to ``high`` moves from its place at the first sample at any pose up
        to the last, with ``MOTION_SLACK_MM``: on a line or an arc of less than ``MAX_TURN`` that is the chord to its
        last place, and twice ``reach`` is at least 1."""
        if math.isinf(self.reach):
            return math.inf
        corners = itertools.product(*zip(low, high, strict=True))
        return 2 * self.reach * max(self.chord(corner) for corner in corners) + MOTION_SLACK_MM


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
    it and their pairs, and the collision model that orders the pairs, made for the side when None."""

    scene: Scene
    model: Any
    joint: Joint
    moving: frozenset[str]
    pairs: Sequence[Pair]
    fcl: collision.CollisionModel | None = None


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
        self._motions: dict[tuple[float, float, str], Motion] = {}
        self._lower: dict[tuple[float, str, str], float] = {}
        """The certified lower bound of each pair's distance at a travel (``certified``)."""
        self._step_meets: dict[tuple[str, str, int], bool] = {}
        """Whether a pair's bound over a first-step interval, by its index, lets it meet there."""
        self._stops: list[float] | None = None
        self._fcl = run.fcl or collision.CollisionModel(self.scene.shape_of)
        self.consulted: set[str] = set()
        """The static occurrences the side took an exact distance or overlap with, or halved an interval for: the
        reply's ``engaged``, named apart from ``ReachSide.engaged``, the occurrences of a reach's unit."""
        self.walked: list[tuple[float, float]] = []
        """The first-step intervals from nominal out to the collision, or to the end: those the envelope covers."""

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
        if self._stops is None:
            stops = [float(each) * STEP for each in range(int(math.floor(self.travel / STEP)) + 1)]
            if self.travel > stops[-1]:
                stops.append(self.travel)
            self._stops = stops
        return self._stops

    def sample(self, travel: float, pairs: Sequence[Pair], found: Outcome) -> Hit | None:
        """The first unintended overlap of ``pairs`` at ``travel``, the nearest pairs first. Without one, the first
        pair whose overlap is on a fit region's boundary is added to ``found``."""
        self.samples += 1
        pose = self.pose(travel)
        meeting = [each for each in pairs if pose.meet(each)]
        self.consulted.update(each.other for each in meeting)
        edge = None
        for pair in collision.nearest_first(meeting, lambda each: self._mesh(each, pose)):
            found_overlap = measure.overlap(pose.shape(pair.moving), pose.shape(pair.other))
            read = [(each, *_located(each, pair, pose, found_overlap)) for each in found_overlap.components]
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
        self.consulted.add(pair.other)
        if cached not in self._apart:
            self._apart[cached] = self.pose(travel).apart(pair, pair.bounds[key[0]][key[1]])
        return self._apart[cached] - CLEAR_SLACK_MM > bound

    def cleared(self, pair: Pair, start: float, end: float) -> bool:
        """Whether no pose from ``start`` to ``end`` can bring the pair into an unintended overlap: without an exact
        distance (``_cheaply_cleared``), over the whole interval or over each first-step interval of it; or the
        exact distance of every piece of one of the pair's bounds is farther than the bound at both ends. An exact
        distance stands only at the pose it was taken at: no OCCT distance is carried to another."""
        if self._cheaply_cleared(pair, start, end) or self._clear_by_steps(pair, start, end):
            return True
        bound = self._bound(pair, start, end)
        if bound is None:  # read as clear above; kept for the type
            return True
        return any(
            all(
                self._far(pair, (which, index), each, bound)
                for index in range(len(pieces))
                for each in (start, end)
            )
            for which, pieces in enumerate(pair.bounds)
        )

    def _cheaply_cleared(self, pair: Pair, start: float, end: float) -> bool:
        """Whether the pair is clear from ``start`` to ``end`` on no OCCT distance: it can't meet there at all, or the
        certified lower bound exceeds the bound at both ends, or exceeds at ``start`` the most any point moves over
        the interval (conservative advancement)."""
        bound = self._bound(pair, start, end)
        if bound is None:
            return True
        if all(self.certified(pair, each) - CLEAR_SLACK_MM > bound for each in (start, end)):
            return True
        return self._advances(pair, start, end)

    def certified(self, pair: Pair, travel: float) -> float:
        """A lower bound of the pair's distance at ``travel`` that no OCCT distance enters: the larger of the gap of
        the two world boxes and the gap of the two parts' enclosing bounds placed as oriented boxes. Both boxes hold
        what they bound, so it never exceeds the true distance, whatever ``measure.distance`` would read there."""
        key = (travel, pair.moving, pair.other)
        if key not in self._lower:
            pose = self.pose(travel)
            self._lower[key] = max(pose.gap(pair), pose.oriented_gap(pair))
        return self._lower[key]

    def _advances(self, pair: Pair, start: float, end: float) -> bool:
        """Conservative advancement: whether the certified lower bound at ``start`` exceeds the most any point of the
        moving occurrence moves from its place there at a pose up to ``end``. The distance can shrink by no more than
        that, so the pair stays apart the whole way."""
        motion = self._motion(pair.moving, start, end)
        moved = motion.sweeps(*_corners(self.pose(start).box(pair.moving)))
        return self.certified(pair, start) - CLEAR_SLACK_MM > moved

    def _clear_by_steps(self, pair: Pair, start: float, end: float) -> bool:
        """Whether, over an interval of more than one first step, the pair is clear of every first-step interval of
        it on no OCCT distance. The whole interval's bound reads the static box against moving boxes grown by the
        whole interval's motion, which reach past the envelope and past what a first step's certified bound
        clears; read step by step, a static occurrence outside the envelope never takes a distance, and a pair the
        boxes clear at each step takes none for the whole."""
        if end - start <= STEP + STEP_SLACK:
            return False
        stops = self.stops()
        first, last = bisect.bisect_right(stops, start) - 1, bisect.bisect_left(stops, end)
        return all(self._step_clear(pair, index) for index in range(first, last))

    def _step_clear(self, pair: Pair, index: int) -> bool:
        key = (pair.moving, pair.other, index)
        if key not in self._step_meets:
            stops = self.stops()
            self._step_meets[key] = self._cheaply_cleared(pair, stops[index], stops[index + 1])
        return self._step_meets[key]

    def _bound(self, pair: Pair, start: float, end: float) -> float | None:
        """The most a point where the pair could meet strays from its place at the nearer of ``start`` and ``end``, or
        None when the pair can't meet between them. Such a point is in the other occurrence's box and, at the nearer
        end, no farther from the moving occurrence's box than any point of it strays, so its chord is at most the
        largest at a corner of where those boxes meet, and at most the largest of the moving box's own corners. Both
        are read from the placements the model evaluates at ``start`` and ``end``."""
        motion = self._motion(pair.moving, start, end)
        first, last = (_corners(self.pose(each).box(pair.moving)) for each in (start, end))
        own = motion.strays(*first)
        other_low, other_high = _corners(self.scene.box(pair.other))
        low = [
            max(min(one, other) - own, static)
            for one, other, static in zip(first[0], last[0], other_low, strict=True)
        ]
        high = [
            min(max(one, other) + own, static)
            for one, other, static in zip(first[1], last[1], other_high, strict=True)
        ]
        if any(one > other for one, other in zip(low, high, strict=True)):
            return None
        return min(own, motion.strays(low, high))

    def _motion(self, path: str, start: float, end: float) -> Motion:
        """The motion of ``path`` from ``start`` to ``end``, whose turn is at least the configurations' difference."""
        key = (start, end, path)
        if key not in self._motions:
            ends = [self.joint.configuration(self.value(each)) for each in (start, end)]
            least = abs(ends[1] - ends[0]) if self.joint.revolute else 0.0
            first, last = (self.pose(each).matrix(path) for each in (start, end))
            self._motions[key] = Motion.between(first, last, path, least)
        return self._motions[key]

    def certify(self, start: float, end: float, pairs: Sequence[Pair], found: Outcome) -> Hit | None:
        """Certify ``pairs`` clear from ``start`` to ``end``, whose start is a clear sample, halving where a bound is
        missing. The earlier half is searched before the later one, and before a hit at the middle is returned, so
        the hit is the earliest the search reaches. Certified intervals extend ``found.certified``; those left
        unbounded are added to ``found``."""
        open_ = [each for each in pairs if not self.cleared(each, start, end)]
        if not open_:
            found.clear(start, end)
            return None
        self.consulted.update(each.other for each in open_)
        if (end - start) / 2 < FLOOR - 1e-12 or len(found.gaps) >= MAX_UNBOUNDED:
            found.gaps.extend(Gap(each.moving, each.other, start, end) for each in open_)
            return None
        middle = (start + end) / 2
        hit = self.sample(middle, open_, found)
        earlier = self.certify(start, middle, open_, found)
        if earlier is not None or hit is not None:
            return earlier or hit
        return self.certify(middle, end, open_, found)

    def walk(self, found: Outcome | None = None) -> Outcome:
        """The sweep from nominal to the end, top down: the whole travel is certified at once where it can be, and an
        interval is split, at a first-step sample, only for the pairs it doesn't certify, its split sample and then
        its earlier part first; a first-step interval is halved as ``certify`` halves it. The end is sampled last.
        What it finds goes to ``found``, a new ``Outcome`` when None, so a caller keeps what was found before a
        stop."""
        found = Outcome() if found is None else found
        stops = self.stops()
        found.hit = self.sample(stops[0], self.pairs, found)
        if found.hit is None and len(stops) > 1:
            found.hit = self._descend(0, len(stops) - 1, self.pairs, found) or self.sample(
                stops[-1], self.pairs, found
            )
        reached = self.travel if found.hit is None else found.hit.pose
        self.walked = [(start, end) for start, end in itertools.pairwise(stops) if start < reached]
        return found

    def _descend(self, first: int, last: int, pairs: Sequence[Pair], found: Outcome) -> Hit | None:
        """Certify ``pairs`` from the first-step sample ``first`` to ``last``, whose start is a clear sample: at once,
        or split at a first-step sample for the pairs still open, the split sampled, then the earlier part searched
        before the later one, so the hit is the earliest the search reaches."""
        stops = self.stops()
        if last - first == 1:
            return self.certify(stops[first], stops[last], pairs, found)
        open_ = [each for each in pairs if not self.cleared(each, stops[first], stops[last])]
        if not open_:
            found.clear(stops[first], stops[last])
            return None
        middle = self._split(first, last, open_)
        hit = self.sample(stops[middle], open_, found)
        earlier = self._descend(first, middle, open_, found)
        if earlier is not None or hit is not None:
            return earlier or hit
        return self._descend(middle, last, open_, found)

    def _split(self, first: int, last: int, pairs: Sequence[Pair]) -> int:
        """Where to split the first-step samples ``first`` to ``last``: as far as conservative advancement clears
        every open pair from ``first``, the certified lower bound at its start over the most a point moves, when
        that lies past the middle; else the middle."""
        stops = self.stops()
        middle = (first + last) // 2
        low, high = middle, last - 1
        while low < high:
            ahead = (low + high + 1) // 2
            if all(self._advances(each, stops[first], stops[ahead]) for each in pairs):
                low = ahead
            else:
                high = ahead - 1
        return low

    def envelope(self) -> list[dict[str, list[float]]] | None:
        """The side's swept envelope once it is walked: at most ``MAX_ENVELOPE`` world boxes, each the union over
        consecutive first-step intervals of what ``_spans`` holds for each. None when a motion has no bound."""
        spans = self._spans()
        if spans is None:
            return None
        size = -(-len(spans) // MAX_ENVELOPE)
        boxes = []
        for first in range(0, len(spans), size):
            chunk = spans[first : first + size]
            low = [min(each[0][axis] for each in chunk) for axis in range(3)]
            high = [max(each[1][axis] for each in chunk) for axis in range(3)]
            if not all(math.isfinite(value) for value in (*low, *high)):
                return None
            boxes.append({"min": low, "max": high})
        return boxes

    def _spans(self) -> list[tuple[list[float], list[float]]] | None:
        """For each first-step interval walked, or for nominal alone when none was, the box that holds every moving
        occurrence over it: its box at every sample taken in it, and for the interval and each part of it a clearance
        bound was taken over, its boxes at both ends grown by its motion bound there, each with ``CLEAR_SLACK_MM``. A
        pose between two samples puts each point of an occurrence within that bound of its place at the nearer one,
        so the box holds every box the occurrence takes at a pose of the interval and every region a bound of the
        side reads a static box against. None when a motion has no bound."""
        walked = self.walked or [(0.0, 0.0)]
        spans = [([math.inf] * 3, [-math.inf] * 3) for _ in walked]
        starts = [start for start, _ in walked]
        for start, end in self.walked:
            for path in self.moving:
                self._motion(path, start, end)
        held = [(travel, travel, path, CLEAR_SLACK_MM) for travel in self._poses for path in self.moving]
        for (first, last, path), motion in self._motions.items():
            if last - first > STEP + STEP_SLACK:
                continue  # a bound over several first steps reads no static box the steps' own don't
            grow = motion.strays(*_corners(self.pose(first).box(path)))
            if math.isinf(grow):
                return None
            held.extend((first, each, path, grow + CLEAR_SLACK_MM) for each in (first, last))
        for at, travel, path, grow in held:
            index = max(bisect.bisect_right(starts, at) - 1, 0)
            low, high = spans[index]
            box = _corners(self.pose(travel).box(path))
            for axis in range(3):
                low[axis] = min(low[axis], box[0][axis] - grow)
                high[axis] = max(high[axis], box[1][axis] + grow)
        return spans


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


def fitted_pair(
    scene: Scene, moving: str, other: str, named: tuple[Fit, ...], surfaced: tuple[Fit, ...]
) -> Pair:
    """The pair with a bound for each fit whose regions cut: each region's remainder against the whole of the other
    occurrence. A fit whose cut fails gives no bound and stays out of ``applied``. ``surfaced`` are the press fits
    that name the pair, which bound nothing."""
    bounds, applied = [], []
    for fit in named:
        try:
            bounds.append(tuple(_remainder(scene, path, region) for path, region in fit.regions))
        except measure.MeasureError:
            continue
        applied.append(fit)
    return Pair(moving, other, named, tuple(bounds) or (WHOLE,), tuple(applied), surfaced)


def _pairs(
    scene: Scene, moving: frozenset[str], fits: Sequence[Fit], surfaced: Sequence[Fit] = ()
) -> list[Pair]:
    """Each moving occurrence against each occurrence that stays, in order of their paths."""
    pairs = []
    for path in sorted(moving):
        for other in sorted(set(scene.nominal) - moving):
            named = tuple(each for each in fits if each.names(path, other))
            pressed = tuple(each for each in surfaced if each.names(path, other))
            pairs.append(fitted_pair(scene, path, other, named, pressed))
    return pairs


def _world_joint(each: Any, scene: Scene) -> Joint:
    """A moving joint of the request with its origin taken into the world frame at nominal."""
    rotation, translation = placement.rigid(scene.nominal[each.parent], each.parent)
    origin = tuple(
        translation[row] + sum(rotation[row][column] * each.origin[column] for column in range(3))
        for row in range(3)
    )
    return Joint(
        each.joint,
        each.type.value == "revolute",
        origin,  # type: ignore[arg-type]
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


def _reuse(side: Side) -> dict[str, Any]:
    """What the host reads to reuse a walked side: what it moved, what it engaged and its swept envelope, which is
    left out when a motion has no bound."""
    order = list(side.scene.nominal)
    found: dict[str, Any] = {
        "moving": [path for path in order if path in side.moving],
        "engaged": [path for path in order if path in side.consulted],
    }
    envelope = side.envelope()
    if envelope is not None:
        found["envelope"] = envelope
    return found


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


def _joint_subjects(
    each: Any, scene: Scene, model: Any, fits: Sequence[Fit]
) -> list[tuple[dict[str, Any], Side | None]]:
    """The joint's subjects, each with the side it walked: none for a fixed joint."""
    if each.type.value == "fixed":
        return [({"joint": each.joint, "status": "not_applicable", "reason": FIXED_JOINT}, None)]
    joint = _world_joint(each, scene)
    moving = model.moving(joint.ident)
    qualified = _qualified(fits, joint, scene)
    surfaced = [each for each in fits if each.surfaces is not None]
    pairs = _pairs(scene, moving, qualified, surfaced)
    used = [each for each in fits if any(each in pair.applied or each in pair.surfaced for pair in pairs)]
    left_out = [fit.raw.model_dump(mode="json", exclude_none=True) for fit in used]
    subjects = []
    for name in ("low", "high"):
        side = Side(Run(scene, model, joint, moving, pairs), name)
        subjects.append((_subject(side, side.walk(), left_out), side))
    return subjects


def _chosen(request: Any) -> list[Any]:
    """The joints of the request to sweep, in ``joints``' order: those ``sweep`` names, or every joint without it.
    ``SweepError`` for a name the joint table doesn't hold."""
    if request.sweep is None:
        return list(request.joints)
    wanted = set(request.sweep)
    missing = sorted(wanted - {each.joint for each in request.joints})
    if missing:
        raise SweepError(f"the sweep names the joint {missing[0]}, which the joints don't hold")
    return [each for each in request.joints if each.joint in wanted]


def _with_reuse(subjects: list[tuple[dict[str, Any], Side | None]], budget: int | None) -> dict[str, Any]:
    """The ``values`` of the subjects, each side given its reuse fields, in order, while the whole reply's JSON stays
    within ``budget`` bytes: the side they first don't fit and every later one keep their results alone. None gives
    no side them."""
    values: dict[str, Any] = {"subjects": [subject for subject, _ in subjects]}
    if budget is None:
        return values
    used = len(framing.dumps(values))
    for subject, side in subjects:
        if side is None:
            continue
        reuse = _reuse(side)
        cost = len(framing.dumps(reuse)) - 1  # its fields and a comma before them, without its braces
        if used + cost > budget:
            break
        subject.update(reuse)
        used += cost
    return values


def joint_sweep(
    request: Any,
    shape_of: Callable[[str], Any],
    features_of: Callable[[str], Mapping[str, Any]] | None = None,
    reuse_budget: int | None = None,
) -> dict[str, Any]:
    """The ``values`` of a ``joint_sweep`` result for ``request``, whose parts' shapes ``shape_of`` gives by part
    number in their own frame, and their features by id ``features_of``, None when the request names no features
    file. Only the joints the request's ``sweep`` names are swept, when it names any, over the whole joint table.
    With ``reuse_budget``, for a host that negotiated ``REUSE``, sides carry their reuse fields while the values fit
    it in bytes. ``SweepError`` for a request that can't be answered."""
    _admit(request)
    scene = Scene(request, shape_of)
    model = _kinematics(request, scene)
    chosen = _chosen(request)
    fits = _fits(request, scene, features_of)
    subjects: list[tuple[dict[str, Any], Side | None]] = []
    for each in chosen:
        subjects.extend(_joint_subjects(each, scene, model, fits))
    return _with_reuse(subjects, reuse_budget)
