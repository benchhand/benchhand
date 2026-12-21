# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The manufacturing components of a custom-made part: every disconnected solid of its manufacturing state, bound once
each to the component its record declares (spec 016, FR-043).

A part made of one solid is its own implicit component ``main``. A part made of several declares them, and each binds
one solid by an interior ``witness`` point or by a ``locator`` naming a feature whose final-surface patch points lie on
that solid, both in the native frame of the manufacturing state (the model frame for a part made as installed). A
component with ``multiplicity`` n also takes the n - 1 other unbound solids congruent to its bound one, so the members
of a deliberate loose kit are enumerated, never assumed. A solid's volume, area and principal moments only shortlist it:
it is congruent once a rigid motion lays it onto the bound solid with no symmetric difference the Boolean resolves: at
most ``RESOLVED_MM3``, an absolute floor that doesn't grow with the bulk of the part. The motions tried are the translation between their centres of volume and the four that take
its principal frame onto the bound solid's; a solid that none of them lays on it, such as a mirror image, a plate with
other hole spacings, or one whose equal principal moments leave its frame open and which is turned, is not confirmed.

Identity is never guessed: a component ID declared twice, a witness on a surface or in two solids, a feature on several
solids, two components on one solid, overlapping solids, a solid no component binds, and a group without exactly its
count of confirmed congruent members are all refused with a :class:`BindingError`. Every two solids whose boxes meet are
checked for overlap: any shared volume the Boolean resolves, more than the same absolute floor, is one, so neither a
large solid nor a shallow penetration hides it. Faces that only touch share none.

Solid indices are the exploration order of this one shape and name nothing outside it: no binding is stored by index,
and a check binds again from the witness and locator points on the sealed files.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from . import _occ as occ

__all__ = [
    "IMPLICIT",
    "BindingError",
    "Bound",
    "ComponentSpec",
    "Solid",
    "bind",
    "check_points",
    "overlaps",
    "solids",
]

IMPLICIT = "main"
"""The id of a sole solid's implicit component."""
BIND_TOLERANCE_MM = 1e-3
"""A witness this close to a boundary is ambiguous; a feature point this close lies on it."""
CONGRUENT_REL = 1e-6
"""The relative agreement of the volume, area and principal moments that shortlists a group member. It only shortlists:
a member is confirmed by a Boolean, never by this."""
RESOLVED_MM3 = occ.RESOLVED_MM3
"""The largest symmetric difference that confirms a group member, and the largest shared volume of two solids that
don't overlap: absolute, never scaled to either solid."""

Vec = tuple[float, float, float]


class BindingError(ValueError):
    """The part's solids can't be bound to its declared components without guessing."""


class ComponentSpec(Protocol):
    """The fields of a declared component that binding reads."""

    @property
    def id(self) -> str: ...

    @property
    def witness(self) -> Vec | None: ...

    @property
    def locator(self) -> Mapping[str, Any] | None: ...

    @property
    def multiplicity(self) -> int: ...


@dataclass(frozen=True)
class Solid:
    """One disconnected solid of a manufacturing state, with the rigid-motion invariants that grouping compares."""

    index: int
    shape: Any
    volume_mm3: float
    area_mm2: float
    centre_mm: Vec
    low: Vec
    high: Vec
    moments: Vec

    def facts(self) -> dict[str, Any]:
        """JSON facts in the native frame of the state."""
        return {
            "volume_mm3": self.volume_mm3,
            "area_mm2": self.area_mm2,
            "centre_of_volume_mm": list(self.centre_mm),
            "bbox_mm": {
                "min": list(self.low),
                "max": list(self.high),
                "size": [self.high[i] - self.low[i] for i in range(3)],
            },
            "principal_moments_mm5": list(self.moments),
        }


@dataclass(frozen=True)
class Bound:
    """A component and the solids it binds: its representative first, then the congruent group members."""

    id: str
    binding: str  # implicit, witness or locator
    members: tuple[Solid, ...]
    points: tuple[Vec, ...]  # the witness (inside) or the feature patch points (on the surface), native frame
    locator: Mapping[str, Any] | None

    @property
    def shape(self) -> Any:
        return (
            self.members[0].shape if len(self.members) == 1 else occ.compound(m.shape for m in self.members)
        )

    @property
    def volume_mm3(self) -> float:
        return sum(m.volume_mm3 for m in self.members)


def _shape(value: Any) -> Any:
    """The OCCT shape behind ``value``: a raw shape, or a CadQuery or build123d one that wraps it."""
    shape = occ.topods_shape(value)
    if shape is None:
        raise TypeError(
            f"components need a TopoDS_Shape or a CadQuery/build123d shape, got {type(value).__name__}"
        )
    return shape


def solids(shape: Any) -> list[Solid]:
    """Every solid of ``shape``, measured, in exploration order."""
    found = []
    for index, solid in enumerate(occ.subshapes(_shape(shape), "SOLID")):
        volume, centre = occ.mass_properties(solid)
        low, high = occ.bbox(solid)
        found.append(
            Solid(index, solid, volume, occ.area(solid), centre, low, high, occ.principal_moments(solid))
        )
    return found


def _describe(solid: Solid) -> str:
    centre = ", ".join(f"{c:.3f}" for c in solid.centre_mm)
    return f"solid {solid.index} ({solid.volume_mm3:.3f} mm3 at {centre})"


def _boxes_meet(a: Solid, b: Solid) -> bool:
    return all(a.low[k] <= b.high[k] and b.low[k] <= a.high[k] for k in range(3))


def overlaps(found: Sequence[Solid]) -> list[tuple[int, int, float]]:
    """The ``(i, j, shared volume)`` of every two solids whose interiors overlap: each two whose boxes meet and whose
    common Boolean resolves more than ``RESOLVED_MM3``."""
    shared = []
    for i, a in enumerate(found):
        for b in found[i + 1 :]:
            if not _boxes_meet(a, b):
                continue
            common = occ.resolved_volume(occ.boolean("common", a.shape, [b.shape]))
            if common > RESOLVED_MM3:
                shared.append((a.index, b.index, common))
    return shared


def _shortlisted(a: Solid, b: Solid) -> bool:
    """Whether ``a`` and ``b`` agree in volume, area and principal moments: needed for congruence, not enough."""
    pairs = [(a.volume_mm3, b.volume_mm3), (a.area_mm2, b.area_mm2), *zip(a.moments, b.moments, strict=True)]
    return all(abs(x - y) <= CONGRUENT_REL * max(abs(x), abs(y), 1e-12) for x, y in pairs)


def _laid_on(candidate: Solid, representative: Solid) -> bool:
    """Whether a rigid motion tried lays ``candidate`` onto ``representative`` with no symmetric difference the
    Boolean resolves: at most ``RESOLVED_MM3``. A Boolean OCCT can't carry out confirms nothing."""
    for image in occ.rigid_images(candidate.shape, representative.shape):
        try:
            if occ.symmetric_difference(image, representative.shape) <= RESOLVED_MM3:
                return True
        except occ.GeometryError:
            continue
    return False


def _by_witness(found: Sequence[Solid], ident: str, witness: Vec) -> Solid:
    states = [(solid, occ.classify(solid.shape, witness, BIND_TOLERANCE_MM)) for solid in found]
    on = [solid for solid, state in states if state == "on"]
    inside = [solid for solid, state in states if state == "in"]
    where = ", ".join(f"{c:g}" for c in witness)
    if on:
        raise BindingError(
            f"component {ident}: witness ({where}) lies within {BIND_TOLERANCE_MM} mm of the surface of "
            f"{_describe(on[0])}; a witness is a point well inside its solid"
        )
    if len(inside) > 1:
        raise BindingError(
            f"component {ident}: witness ({where}) lies inside {len(inside)} solids "
            f"({', '.join(_describe(s) for s in inside)}): they overlap"
        )
    if not inside:
        raise BindingError(
            f"component {ident}: witness ({where}) lies inside no solid of the manufacturing state"
        )
    return inside[0]


def _point(values: Sequence[float]) -> Vec:
    x, y, z = values
    return (x, y, z)


def _locator_points(
    ident: str, locator: Mapping[str, Any], features: Mapping[str, Any] | None
) -> tuple[Vec, ...]:
    feature, region = locator.get("feature"), locator.get("region")
    if locator.get("component") not in (None, ident):
        raise BindingError(f"component {ident}: its locator names component {locator['component']}")
    if features is None or not isinstance(feature, str) or feature not in features:
        raise BindingError(
            f"component {ident}: feature {feature} has no locator in this manufacturing state "
            "(drawing_features for a part made as installed, manufacture_features for a different state)"
        )
    points = tuple(
        _point(patch["point_mm"])
        for patch in features[feature]["patches"]
        if region is None or patch.get("region") == region
    )
    if not points:
        raise BindingError(f"component {ident}: feature {feature} has no patch in region {region}")
    return points


def _by_locator(
    found: Sequence[Solid], ident: str, locator: Mapping[str, Any], features: Mapping[str, Any] | None
) -> tuple[Solid, tuple[Vec, ...]]:
    points = _locator_points(ident, locator, features)
    holding = [s for s in found if all(occ.classify(s.shape, p, BIND_TOLERANCE_MM) == "on" for p in points)]
    if len(holding) != 1:
        raise BindingError(
            f"component {ident}: feature {locator.get('feature')} lies on {len(holding)} solids, not exactly one"
            + (f" ({', '.join(_describe(s) for s in holding)})" if holding else "")
        )
    return holding[0], points


def _chosen(
    found: Sequence[Solid], spec: ComponentSpec, features: Mapping[str, Any] | None
) -> tuple[Solid, str, tuple[Vec, ...]]:
    """The solid ``spec`` names, how it names it, and the points that name it."""
    if spec.witness is not None:
        return _by_witness(found, spec.id, spec.witness), "witness", (spec.witness,)
    if spec.locator is not None:
        solid, points = _by_locator(found, spec.id, spec.locator, features)
        return solid, "locator", points
    raise BindingError(f"component {spec.id} declares neither a witness nor a locator")


def _group(
    found: Sequence[Solid], spec: ComponentSpec, representative: Solid, taken: set[int]
) -> list[Solid]:
    """The other solids of a component with a multiplicity: the unbound ones shortlisted by their measures and then
    laid onto its representative."""
    shortlist = [s for s in found if s.index not in taken and _shortlisted(s, representative)]
    pool = [s for s in shortlist if _laid_on(s, representative)]
    needed = spec.multiplicity - 1
    if len(pool) != needed:
        kind = "non-equivalent grouping" if len(pool) < needed else "ambiguous grouping"
        confirmed = {s.index for s in pool}
        unconfirmed = [s for s in shortlist if s.index not in confirmed]
        raise BindingError(
            f"component {spec.id}: {kind}: multiplicity {spec.multiplicity} needs {needed} other solids "
            f"congruent to {_describe(representative)}, found {len(pool)}"
            + (
                f"; {', '.join(_describe(s) for s in unconfirmed)} share its volume, area and principal moments, "
                "but no rigid motion tried lays them onto it"
                if unconfirmed
                else ""
            )
        )
    return pool


def _checked_solids(shape: Any) -> list[Solid]:
    found = solids(shape)
    if not found:
        raise BindingError("the manufacturing state holds no solid")
    shared = overlaps(found)
    if shared:
        raise BindingError(
            "; ".join(
                f"{_describe(found[i])} and {_describe(found[j])} overlap by {volume:.6g} mm3"
                for i, j, volume in shared
            )
            + ": a part's components are disconnected solids"
        )
    return found


def _implicit(found: Sequence[Solid]) -> tuple[Bound, ...]:
    if len(found) == 1:
        return (Bound(IMPLICIT, "implicit", (found[0],), (), None),)
    raise BindingError(
        f"the manufacturing state holds {len(found)} disconnected solids "
        f"({', '.join(_describe(s) for s in found)}) and the part declares no components; "
        "declare each with an interior witness point or a feature locator"
    )


def _refuse_repeated_ids(declared: Sequence[ComponentSpec]) -> None:
    seen: set[str] = set()
    for spec in declared:
        if spec.id in seen:
            raise BindingError(
                f"component {spec.id} is declared more than once; each component ID names one component"
            )
        seen.add(spec.id)


def bind(
    shape: Any, declared: Sequence[ComponentSpec], features: Mapping[str, Any] | None
) -> tuple[Bound, ...]:
    """The components of the manufacturing state ``shape``, bound from ``declared`` (in record order; empty for the
    implicit sole component) and ``features`` (the state's feature locators by semantic ID, or None).

    Raises :class:`BindingError` when a component ID is declared twice, or when any solid's identity is ambiguous,
    overlapping, claimed twice or unclaimed."""
    _refuse_repeated_ids(declared)
    found = _checked_solids(shape)
    if not declared:
        return _implicit(found)
    owner: dict[int, str] = {}
    chosen: dict[str, tuple[Solid, str, tuple[Vec, ...]]] = {}
    for spec in declared:
        picked = _chosen(found, spec, features)
        if picked[0].index in owner:
            raise BindingError(
                f"components {owner[picked[0].index]} and {spec.id} both bind {_describe(picked[0])}"
            )
        owner[picked[0].index] = spec.id
        chosen[spec.id] = picked
    members: dict[str, list[Solid]] = {spec.id: [chosen[spec.id][0]] for spec in declared}
    for spec in declared:
        if spec.multiplicity > 1:
            pool = _group(found, spec, chosen[spec.id][0], set(owner))
            owner.update({solid.index: spec.id for solid in pool})
            members[spec.id] += pool
    unbound = [s for s in found if s.index not in owner]
    if unbound:
        raise BindingError(
            f"{', '.join(_describe(s) for s in unbound)} is bound by no declared component; "
            "every solid of the manufacturing state binds exactly once"
        )
    return tuple(
        Bound(
            spec.id,
            chosen[spec.id][1],
            tuple(members[spec.id]),
            chosen[spec.id][2],
            spec.locator if chosen[spec.id][1] == "locator" else None,
        )
        for spec in declared
    )


def check_points(shape: Any, points: Sequence[Vec], expected: str) -> bool:
    """Whether every point lies ``expected`` (``in`` or ``on``) against some solid of ``shape``, and inside or on no
    second solid: the binding read again on a written file."""
    found = occ.subshapes(_shape(shape), "SOLID")
    for point in points:
        states = [occ.classify(solid, point, BIND_TOLERANCE_MM) for solid in found]
        if states.count(expected) != 1 or sum(state != "out" for state in states) != 1:
            return False
    return True
