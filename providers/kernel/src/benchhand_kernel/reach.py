# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``tool_reach`` operation of ``kernel/inspect``: whether a tool's envelope can back out of an assembly step
along its approach without meeting the parts in place (design-v8.8 §14 M6.7).

- **Placing the envelope.** The envelope is in the operated part's model frame at the engaged pose
  (``contracts/project/assembly.tsp``, ``tool_access``). The kernel moves it into the world frame by the placement of
  ``base`` alone, the operated occurrence: the step's part, or a unit's base. ``approach`` is in the model frame of
  ``receiving``, the step's ``into``, so only that occurrence's rotation takes it into the world frame.
- **Obstacles.** Every occurrence of ``in_place`` and of ``unit`` is an obstacle. The unit moves with the base, and
  the envelope engages it at the engaged pose, so within the engagement band, ``ENGAGEMENT_MM`` of travel from that
  pose or the whole reach when it is shorter, the envelope may meet the unit, but no deeper than the band: the
  sample at the band's far end, the reach's non-engaged start for a short reach, must find no overlap with it, or
  no interval of the band is certified clear of it (``ReachSide``). Every pose at or past that end that meets the
  operated part or a member of its unit collides, as any other obstacle does (PR #1441 reviews r1 and r2, P0). The
  request names the base and the unit apart: the envelope rides
  on the base alone. Reaches whose obstacles are the same occurrences share one obstacle set; an occurrence is placed
  and boxed once for the whole request (``sweep.Scene``).
- **A part's own path.** A reach with ``unit_travels`` (schema 2.36.0, bead bhn-i1lhf) is the insertion path of the
  part itself: its envelope is the geometry of an occurrence of ``unit``, and the whole unit travels with it, so no
  occurrence of the unit is an obstacle at any pose. Its obstacles are ``in_place`` less the unit; a reach with none
  is clear over its whole travel. The receiver, ``receiving``, is one of them when the host lists it, and takes the
  engagement band in the unit's place, so a part seated against it leaves it. Its ``fits`` are the step's intended
  engagement regions: a component of the base's overlap with an obstacle that lies inside every region of a fit that
  pairs them is intended, at every sample, and the pair is certified between samples on each region's remainder, as
  ``joint_sweep`` reads a fit region (``sweep.fitted_pair``); a sample on a region's boundary leaves the reach
  ``unknown``. So a press-fitted pin backs out of its bore clear, while one pressed through the bore's closed wall
  meets the wall outside the region. A receiver the part overlaps at its installed pose where no fit explains it,
  one sample charged to the budget (``ReachSide.seated``), can't be told from a wall: it is left out of the walk and
  unbounded over the whole travel, never clear.
- **Backing out.** The envelope travels from the engaged pose against ``approach`` for ``reach_mm``: a prismatic
  motion whose every point moves 1 mm per mm. The walk is the sweep's (``sweep.Side``, ADR-0035): a sample at the
  engaged pose, then the whole travel certified at once where it can be and split at a sample every 1 mm from the
  engaged pose could take where it can't, the end itself sampled last, each sample with the exact overlap of the
  envelope and each obstacle still open whose box it meets, nearest first by the collision model. An interval is
  certified clear of an obstacle when the exact distance at both its ends, or the certified lower bound of the boxes
  there, exceeds the bound M3.12c reads from the two placements the walk evaluates, never from the travel requested:
  half the envelope's displacement between them, plus ``sweep.MOTION_SLACK_MM``, at the largest corner of the
  envelope's box or of where it meets the obstacle's; or when the certified bound at its start exceeds the most the
  envelope moves over it. Otherwise the interval is split, and a 1 mm interval halved, for the obstacles still open,
  down to 1/64 mm, and at the floor it is left unbounded. The walk stops at the first collision, the earliest
  the search reaches.
- **Budget.** The request's samples together stay within ``budget``, 20,000 by default and at most. The reach it runs
  out on, and every reach after it, is ``unknown`` with ``reach.budget_exceeded``, never a pass.
- **Result of a reach.** The base's world placement, the envelope's world bounds at the engaged pose, the samples it
  took and its intervals: each run of certified travel ``clear``, each uncertified one ``unbounded`` with its
  obstacles, adjacent ones of a status joined, and last the colliding pose. ``fail`` with ``reach.collision`` names the
  obstacle, ``pass`` needs the whole travel certified, one clear interval from 0 to ``reach_mm``, and otherwise it
  is ``unknown`` with ``reach.clearance_unbounded``.
- **Coverage.** ``pass`` only when every reach was answered, ``pass`` or ``fail``. A reach left ``unknown``, by the
  budget or by an unbounded interval, makes the coverage ``unknown`` with a reason that counts them (``coverage``), so
  a request whose reaches were never assessed never reads as a pass.
- **Size.** The intervals of a whole request list at most ``NAME_BYTES`` of obstacle paths; an interval past that
  lists the rest only as their count, ``obstacles_omitted``. A reach lists no more intervals than its samples,
  besides its collision, so the request's budget bounds them too.

A request the kernel can't answer is refused before any file is read, never answered in part: an occurrence or reach
id named twice, a reach that names an occurrence the request doesn't hold, a base outside its unit, an approach of
length 0, a placement that holds a number beyond ``sweep.MAX_MAGNITUDE`` (1e6 mm, the kernel's admission rule as for
``joint_sweep``), the placement of any occurrence that isn't a rotation and a translation or whose last row isn't
exactly 0 0 0 1, or an envelope that holds no solid.
A sourced envelope is read and verified once for each path and sha256, however many reaches share it. Both kernels
serve it: the collision model only orders the obstacles, and without python-fcl they keep the request's order."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from benchhand_contracts.models.provider.protocol_schema import (
    KernelFileRef,
    KernelPartRef,
    KernelReach,
    KernelToolReachInput,
)

from benchhand_kernel import collision, measure, placement, sweep

BUDGET: Final = 20_000
"""The most poses a request samples, and the budget of one that sets none."""
ENGAGEMENT_MM: Final = sweep.FLOOR
"""The travel from the engaged pose, 1/64 mm, over which the envelope may meet the occurrences of its unit, and the
deepest it may hold them: the engagement tolerance at the end of the approach. At and past it the unit's occurrences
are obstacles."""
MAX_INTERVALS: Final = 256
"""The most intervals a reach lists."""
NAME_BYTES: Final = 1 << 20
"""The most bytes of obstacle paths the intervals of one request list, 1 MiB: each path's length and 3 for its
quotes and comma."""
COLLISION: Final = "reach.collision"
UNBOUNDED: Final = "reach.clearance_unbounded"
BUDGET_EXCEEDED: Final = "reach.budget_exceeded"
ENVELOPE: Final = "#envelope/"
"""The prefix of each envelope's place in the scene: no instance path starts with ``#``."""
SOURCED: Final = "#file/"
"""The prefix of a sourced envelope's key among the part numbers: no part number starts with ``#``."""


class ReachError(sweep.SweepError):
    """A request the kernel refuses: ``str`` says why."""


class Exhausted(Exception):
    """The request's budget is spent."""


@dataclass
class Budget:
    """The poses the request may still sample."""

    limit: int
    spent: int = 0

    def charge(self) -> None:
        if self.spent >= self.limit:
            raise Exhausted
        self.spent += 1


@dataclass
class Tally(sweep.Outcome):
    """A walk's outcome, with every interval it certified, in the order it certified them."""

    cleared: list[tuple[float, float]] = field(default_factory=list)

    def clear(self, start: float, end: float) -> None:
        self.cleared.append((start, end))
        super().clear(start, end)


@dataclass(frozen=True)
class _Leaf:
    occurrence: str
    pn: str
    placement: Sequence[float]


@dataclass(frozen=True)
class _Occurrences:
    """What ``sweep.Scene`` reads of a request: the occurrences, the envelopes among them."""

    occurrences: Sequence[_Leaf]


@dataclass(frozen=True)
class Backout:
    """The kinematic model of one reach: the envelope placed at the engaged pose and moved ``travel`` mm along
    ``direction``, the world direction opposite ``approach``."""

    ident: str
    path: str
    engaged: Sequence[float]
    direction: tuple[float, float, float]

    def placements(self, values: Mapping[str, float]) -> dict[str, tuple[float, ...]]:
        travel = values[self.ident]
        matrix = list(self.engaged)
        for row in range(3):
            matrix[4 * row + 3] += travel * self.direction[row]
        return {self.path: tuple(matrix)}


class ReachSide(sweep.Side):
    """M3.11's walk of one side, each sample charged to the request's budget. ``engaged`` are the occurrences of the
    reach's unit, and ``band`` the engagement band: ``ENGAGEMENT_MM`` of travel from the engaged pose, or the whole
    reach when it is shorter. No sample inside the band takes the unit's overlap, and every sample at or past it
    does, so the band's far end, the reach's non-engaged start for a short reach, is always checked. An interval of
    the band is certified clear of the unit only on evidence that the envelope meets it no deeper than the band: the
    exact distance certifies it, or the sample at the band's far end finds no overlap with any occurrence of the unit
    (PR #1441 review r2, P0)."""

    def __init__(self, run: sweep.Run, budget: Budget, engaged: frozenset[str]) -> None:
        super().__init__(run, "high")
        self.budget = budget
        self.engaged = engaged
        self.band = min(ENGAGEMENT_MM, self.travel)
        self._left: bool | None = None

    def sample(self, travel: float, pairs: Sequence[sweep.Pair], found: sweep.Outcome) -> sweep.Hit | None:
        self.budget.charge()
        if travel < self.band:
            pairs = [each for each in pairs if each.other not in self.engaged]
        return super().sample(travel, pairs, found)

    def cleared(self, pair: sweep.Pair, start: float, end: float) -> bool:
        if super().cleared(pair, start, end):
            return True
        if pair.other not in self.engaged or start >= self.band or not self.leaves():
            return False
        return end <= self.band or super().cleared(pair, self.band, end)

    def leaves(self) -> bool:
        """Whether the envelope at the band's far end overlaps no occurrence of the unit: one sample, taken once. A
        pose within the band then holds the unit no deeper than the travel left to that end, never more than the
        tolerance."""
        if self._left is None:
            unit = [each for each in self.pairs if each.other in self.engaged]
            self._left = self.sample(self.band, unit, sweep.Outcome()) is None
        return self._left

    def seated(self, pair: sweep.Pair) -> bool:
        """Whether, at the installed pose, the envelope meets the receiver of ``pair`` only where a fit of the pair
        explains it: one sample, charged to the budget, of the pair the band otherwise leaves out there. An overlap
        no fit explains, or one on a region's boundary, can't be told from a wall the part is pressed through."""
        self.budget.charge()
        found = sweep.Outcome()
        return sweep.Side.sample(self, 0.0, [pair], found) is None and not found.boundaries


def _envelope_key(reach: KernelReach) -> str:
    envelope = reach.envelope
    if isinstance(envelope, KernelPartRef):
        return envelope.pn
    return f"{SOURCED}{envelope.step.sha256}"


def _scene(request: KernelToolReachInput, shape_of: Callable[[str], Any]) -> sweep.Scene:
    """The request's occurrences, then one envelope for each reach placed by its base."""
    leaves = [_Leaf(each.occurrence, each.pn, tuple(each.placement)) for each in request.occurrences]
    placed = {each.occurrence: each.placement for each in leaves}
    for index, reach in enumerate(request.reaches):
        leaves.append(_Leaf(f"{ENVELOPE}{index}", _envelope_key(reach), placed[reach.base]))
    return sweep.Scene(_Occurrences(leaves), shape_of)


def _admit(request: KernelToolReachInput) -> dict[str, Sequence[float]]:
    """The request's placements by occurrence, once every reach id and occurrence is named once, every reach names
    only occurrences the request holds, and every placement holds no number beyond ``sweep.MAX_MAGNITUDE`` and is a
    rotation and a translation with a last row of exactly 0 0 0 1: checked before any file is read, whichever
    occurrence a reach moves, excludes or rotates its approach by."""
    ids = [each.id for each in request.reaches]
    if len(set(ids)) != len(ids):
        raise ReachError("the reaches name a reach id twice")
    placed: dict[str, Sequence[float]] = {}
    for each in request.occurrences:
        if each.occurrence in placed:
            raise ReachError("the occurrences name an occurrence twice")
        placed[each.occurrence] = each.placement
    for reach in request.reaches:
        _check(reach, placed)
    for name, matrix in placed.items():
        try:
            sweep.bounded(matrix, f"the placement of {name}")
        except sweep.SweepError as failure:
            raise ReachError(str(failure)) from None
        if list(matrix[12:]) != [0.0, 0.0, 0.0, 1.0]:
            raise ReachError(f"the placement of {name} has a last row other than exactly 0 0 0 1")
        try:
            placement.rigid(matrix, name)
        except placement.PlacementError as failure:
            raise ReachError(str(failure)) from None
    return placed


def _check(reach: KernelReach, known: Mapping[str, Any]) -> None:
    fits = reach.fits or []
    named = [
        reach.base,
        reach.receiving,
        *reach.unit,
        *reach.in_place,
        *(end for fit in fits for end in (fit.a, fit.b)),
    ]
    missing = next((each for each in named if each not in known), None)
    if missing is not None:
        raise ReachError(
            f"the reach {reach.id} names the occurrence {missing}, which the request doesn't hold"
        )
    if reach.base not in reach.unit:
        raise ReachError(f"the reach {reach.id} has its base {reach.base} outside its unit")
    if fits and not reach.unit_travels:
        raise ReachError(f"the reach {reach.id} carries fits, which only a part's own insertion path may")
    stray = next((fit.id for fit in fits if reach.base not in (fit.a, fit.b) or fit.a == fit.b), None)
    if stray is not None:
        raise ReachError(
            f"the fit {stray} of the reach {reach.id} doesn't pair its base with another occurrence"
        )


def _fits(reach: KernelReach, path: str, other: str) -> tuple[sweep.Fit, ...]:
    """The fits of ``reach`` that pair its base with ``other`` and state a region, each with the base's end moved
    onto the envelope at ``path``, which stands where the base does: a region of the base's end is then read in the
    envelope's frame as it travels. A fit with no region explains nothing and bounds nothing, so it is left out."""
    found = []
    for fit in reach.fits or []:
        if {fit.a, fit.b} != {reach.base, other}:
            continue
        a, b = (path if end == reach.base else end for end in (fit.a, fit.b))
        regions = tuple(
            (end, sweep.Region(tuple(box.min), tuple(box.max)))  # type: ignore[arg-type]
            for end, box in ((a, fit.a_region), (b, fit.b_region))
            if box is not None
        )
        if regions:
            found.append(sweep.Fit(fit.model_copy(update={"a": a, "b": b}), regions))
    return tuple(found)


def _direction(reach: KernelReach, scene: sweep.Scene) -> tuple[float, float, float]:
    """The world direction the envelope backs out along: ``approach`` through ``receiving``'s rotation, reversed."""
    try:
        rotation, _ = placement.rigid(scene.nominal[reach.receiving], reach.receiving)
    except placement.PlacementError as failure:
        raise ReachError(str(failure)) from None
    largest = max(abs(each) for each in reach.approach)
    if not math.isfinite(largest) or largest == 0:
        raise ReachError(f"the approach of the reach {reach.id} has no direction")
    scaled = [each / largest for each in reach.approach]
    world = [sum(rotation[row][column] * scaled[column] for column in range(3)) for row in range(3)]
    length = math.hypot(*world)
    return (-world[0] / length, -world[1] / length, -world[2] / length)


@dataclass
class Names:
    """The bytes of obstacle paths the request's intervals may still list."""

    left: int = NAME_BYTES

    def interval(self, start: float, end: float, status: str, names: Sequence[str]) -> dict[str, Any]:
        """The interval, listing its obstacles in order while the bytes last and counting the rest."""
        listed = []
        for name in names:
            cost = len(name.encode()) + 3
            if cost > self.left:
                break
            self.left -= cost
            listed.append(name)
        row: dict[str, Any] = {"from": start, "to": end, "status": status, "obstacles": listed}
        if len(listed) < len(names):
            row["obstacles_omitted"] = len(names) - len(listed)
        return row


def _intervals(found: Tally, names: Names) -> list[dict[str, Any]]:
    """The travel a walk covered, nearest first: certified runs and unbounded ones, adjacent ones of a status
    joined, then the colliding pose."""
    gaps: dict[tuple[float, float], set[str]] = {}
    for gap in found.gaps:
        gaps.setdefault((gap.start, gap.end), set()).add(gap.other)
    rows = [(start, end, "clear", frozenset[str]()) for start, end in found.cleared]
    rows += [(start, end, "unbounded", frozenset(names)) for (start, end), names in gaps.items()]
    joined: list[tuple[float, float, str, frozenset[str]]] = []
    for start, end, status, others in sorted(rows, key=lambda each: (each[0], each[1])):
        if joined and joined[-1][2] == status and joined[-1][1] == start:
            first, _, _, before = joined.pop()
            joined.append((first, end, status, before | others))
        else:
            joined.append((start, end, status, others))
    kept = joined[: MAX_INTERVALS - (found.hit is not None)]
    listed = [names.interval(start, end, status, sorted(others)) for start, end, status, others in kept]
    if found.hit is not None:
        pose = found.hit.pose
        listed.append(names.interval(pose, pose, "collision", [found.hit.other]))
    return listed


def _subject(record: dict[str, Any], found: Tally, exhausted: bool, travel: float) -> dict[str, Any]:
    """The result of one reach, from what its walk found."""
    if found.hit is not None:
        hit = found.hit
        collided = {"pose": hit.pose, "obstacle": hit.other, "overlap_mm3": hit.volume_mm3}
        return {
            **record,
            "status": "fail",
            "reason": COLLISION,
            "measured": found.measured,
            "collision": collided,
        }
    if exhausted:
        return {**record, "status": "unknown", "reason": BUDGET_EXCEEDED}
    if found.gaps or found.boundaries or found.certified != travel or not _whole(record["intervals"], travel):
        return {**record, "status": "unknown", "reason": UNBOUNDED}
    return {**record, "status": "pass", "measured": travel}


def _whole(intervals: Sequence[Mapping[str, Any]], travel: float) -> bool:
    """Whether the walk's intervals are the one clear interval from 0 to ``travel`` that a pass carries."""
    return [(each["from"], each["to"], each["status"]) for each in intervals] == [(0.0, travel, "clear")]


def _obstacle_key(reach: KernelReach) -> frozenset[str]:
    """What the reach's envelope may not meet: ``in_place`` and the unit, or for a part's own insertion path, whose
    unit travels with the envelope, ``in_place`` less the unit, its receiver among them when the host lists it."""
    if reach.unit_travels:
        return frozenset(reach.in_place) - frozenset(reach.unit)
    return frozenset(reach.in_place) | frozenset(reach.unit)


def _band(reach: KernelReach, obstacles: Sequence[str]) -> frozenset[str]:
    """The occurrences the engagement band lets the envelope meet: a tool's unit, or for a part's own insertion path
    the receiver it ends engaged in, when it is an obstacle."""
    if not reach.unit_travels:
        return frozenset(reach.unit)
    return frozenset({reach.receiving}) & frozenset(obstacles)


def _unseated(side: ReachSide, reach: KernelReach, band: frozenset[str]) -> list[sweep.Pair]:
    """The receivers of a part's own insertion path that the part meets at its installed pose where no fit explains
    it, taken out of the walk: it can't tell that overlap from a wall, so the caller leaves each unbounded over the
    whole travel, never clear."""
    if not reach.unit_travels:
        return []
    unseated = [each for each in side.pairs if each.other in band and not side.seated(each)]
    for each in unseated:
        side.pairs.remove(each)
    return unseated


@dataclass
class _Request:
    """What the reaches of one request share: the scene, the collision model, the obstacle sets and the budget."""

    scene: sweep.Scene
    fcl: collision.CollisionModel
    budget: Budget
    obstacle_sets: dict[frozenset[str], tuple[str, ...]] = field(default_factory=dict)
    names: Names = field(default_factory=Names)

    def obstacles(self, reach: KernelReach) -> tuple[str, ...]:
        """The obstacle set of the reach's state, made once for every reach whose obstacles are the same: each
        obstacle placed and boxed."""
        key = _obstacle_key(reach)
        if key not in self.obstacle_sets:
            paths = tuple(sorted(key))
            for path in paths:
                self.scene.box(path)
            self.obstacle_sets[key] = paths
        return self.obstacle_sets[key]

    def reach(self, index: int, reach: KernelReach) -> dict[str, Any]:
        path = f"{ENVELOPE}{index}"
        engaged = self.scene.nominal[path]
        low, high = measure.bounds_of(self.scene.at_nominal(path))
        direction = _direction(reach, self.scene)
        joint = sweep.Joint(reach.id, False, (0.0, 0.0, 0.0), 0.0, 0.0, reach.reach_mm)
        obstacles = self.obstacles(reach)
        pairs = [
            sweep.fitted_pair(self.scene, path, other, _fits(reach, path, other), ()) for other in obstacles
        ]
        model = Backout(reach.id, path, engaged, direction)
        band = _band(reach, obstacles)
        run = sweep.Run(self.scene, model, joint, frozenset({path}), pairs, self.fcl)
        side = ReachSide(run, self.budget, band)
        found, exhausted = Tally(), False
        try:
            unseated = _unseated(side, reach, band)
            side.walk(found)
        except Exhausted:
            exhausted = True
        else:
            if found.hit is None and unseated:
                found.cleared.clear()
                found.certified = 0.0
                found.gaps.extend(sweep.Gap(path, each.other, 0.0, reach.reach_mm) for each in unseated)
        record = {
            "id": reach.id,
            "base_placement": list(self.scene.nominal[reach.base]),
            "envelope_mm": {"min": list(low), "max": list(high)},
            "samples": side.samples,
            "intervals": _intervals(found, self.names),
        }
        return _subject(record, found, exhausted, reach.reach_mm)


def _solid(shape: Any, reach: KernelReach) -> None:
    if not measure.count_solids(shape):
        raise ReachError(f"the envelope of the reach {reach.id} holds no solid")


def _sourced(request: KernelToolReachInput, file_shape: Callable[[KernelFileRef], Any]) -> dict[str, Any]:
    """Each sourced envelope's shape by its key, read and verified once for each path and sha256: a second path with
    the same sha256 is read and verified too, and its shape is the first's."""
    read: dict[tuple[str, str], Any] = {}
    known: dict[str, Any] = {}
    for reach in request.reaches:
        envelope = reach.envelope
        if isinstance(envelope, KernelPartRef):
            continue
        ref = envelope.step
        if (ref.path, ref.sha256) not in read:
            read[ref.path, ref.sha256] = file_shape(ref)
        known.setdefault(_envelope_key(reach), read[ref.path, ref.sha256])
    return known


def coverage(values: Mapping[str, Any]) -> str | None:
    """Why the coverage of a result is ``unknown``: the reaches it left ``unknown``, counted by reason with the
    first named. None when every reach was answered."""
    unknown = [each for each in values["reaches"] if each["status"] == "unknown"]
    if not unknown:
        return None
    counts = {reason: 0 for reason in sorted({each["reason"] for each in unknown})}
    for each in unknown:
        counts[each["reason"]] += 1
    by_reason = ", ".join(f"{count} {reason}" for reason, count in counts.items())
    return (
        f"{len(unknown)} of {len(values['reaches'])} reaches are unknown ({by_reason}), "
        f"the first {unknown[0]['id']}"
    )


def tool_reach(
    request: KernelToolReachInput,
    shape_of: Callable[[str], Any],
    file_shape: Callable[[KernelFileRef], Any],
) -> dict[str, Any]:
    """The ``values`` of a ``tool_reach`` result for ``request``. ``shape_of`` gives a part's shape in its own frame
    by part number, and ``file_shape`` a sourced envelope's from its verified file. ``ReachError``, or the
    ``sweep.SweepError`` of a placement, for a request it refuses."""
    _admit(request)
    known = _sourced(request, file_shape)

    def shape(key: str) -> Any:
        return known[key] if key in known else shape_of(key)

    scene = _scene(request, shape)
    for reach in request.reaches:
        _solid(shape(_envelope_key(reach)), reach)
    shared = _Request(scene, collision.CollisionModel(shape), Budget(request.budget or BUDGET))
    subjects = [shared.reach(index, each) for index, each in enumerate(request.reaches)]
    return {
        "reaches": subjects,
        "obstacle_sets": len(shared.obstacle_sets),
        "samples": shared.budget.spent,
        "budget": shared.budget.limit,
    }
