# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The checks of a part.toml ``[features]`` table that a hook's result doesn't get (bead bhn-4umo9; design note
bhn-7m48k section 1): a part imported as STEP states its features by hand, so the kernel holds each to the face it
names and to the geometry its kind says, on the shape the part's STEP reads back as. :func:`check` runs after
``features.located``, which holds each witness to exactly one face with the patch's normal there.

- **Support.** Each patch's ``support_type`` is the surface type of its face, as OCCT names it.
- **Kind.** A ``bore`` is a bore ``fit_surface.bore_of`` resolves: cylinders of one axis and one radius that face it,
  and its ``lead_in`` cones. A ``shaft`` is one ``fit_surface.shaft_of`` accepts: cylinders and cones about one axis
  that face away from it, and planes across it or along it that never face it. A ``plane_face`` is planes of one
  plane, within ``fit_surface.AXIS_TOLERANCE_MM`` and ``fit_surface.AXIS_COSINE``. A ``ribbed_bore`` is one
  ``fit_surface.ribbed_bore_of`` resolves: its tips, seats, flanks and lead-ins, and its rib set in exactly the ``ribs``
  groups it states (bead bhn-gaqnh).

A table that fails any of these fails the part with ``kernel.features_invalid``, naming the feature and why. The
kernel proves that the faces exist and hold their kind's geometry; that they are the faces the author meant stays the
author's (the lead's decision 3 on bhn-7m48k)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

from benchhand_kernel import features, fit_surface, measure


def _support_type(face: Any) -> str:
    """The ``FeatureSupport`` name of ``face``'s surface type."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import (  # noqa: PLC0415
        GeomAbs_BezierSurface,
        GeomAbs_BSplineSurface,
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_OffsetSurface,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_SurfaceOfExtrusion,
        GeomAbs_SurfaceOfRevolution,
        GeomAbs_Torus,
    )

    names = {
        GeomAbs_Plane: "plane",
        GeomAbs_Cylinder: "cylinder",
        GeomAbs_Cone: "cone",
        GeomAbs_Sphere: "sphere",
        GeomAbs_Torus: "torus",
        GeomAbs_BezierSurface: "bezier",
        GeomAbs_BSplineSurface: "bspline",
        GeomAbs_SurfaceOfRevolution: "revolution",
        GeomAbs_SurfaceOfExtrusion: "extrusion",
        GeomAbs_OffsetSurface: "offset",
    }
    return names.get(BRepAdaptor_Surface(face, True).GetType(), "other")


def _supported(name: str, feature: Mapping[str, Any], shape: Any) -> None:
    """``FeaturesInvalid`` unless each patch's ``support_type`` is its face's surface type."""
    patches = feature["locator"]["patches"]
    on = measure.faces_at(shape, [patch["point_mm"] for patch in patches], features.WITNESS_TOLERANCE_MM)
    faces = measure.faces_of(shape)
    for index, (patch, held) in enumerate(zip(patches, on, strict=True)):
        found = _support_type(faces[held[0]]) if len(held) == 1 else None
        if found != patch["support_type"]:
            raise features.FeaturesInvalid(
                f"{features.TABLE} at {name}.patches.{index}: its support_type is {patch['support_type']}, but the "
                f"face it lies on is {found or 'not one face'}"
            )


def _plane_face(shape: Any, feature: Mapping[str, Any]) -> None:
    """``Unresolved`` unless ``feature`` names on ``shape`` planes of one plane."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Plane  # noqa: PLC0415

    held = features.faces_of_feature(feature, shape)
    if isinstance(held, str):
        raise fit_surface.Unresolved(f"its feature doesn't resolve: {held}")
    faces = measure.faces_of(shape)
    first: tuple[tuple[float, ...], tuple[float, ...]] | None = None
    for index in held:
        surface = BRepAdaptor_Surface(faces[index], True)
        if surface.GetType() != GeomAbs_Plane:
            raise fit_surface.Unresolved(f"its face {index} isn't a plane")
        position = surface.Plane().Position()
        direction, location = position.Direction(), position.Location()
        normal, point = (
            (direction.X(), direction.Y(), direction.Z()),
            (location.X(), location.Y(), location.Z()),
        )
        if first is None:
            first = (normal, point)
            continue
        across = math.fsum(a * b for a, b in zip(normal, first[0], strict=True))
        offset = math.fsum((a - b) * c for a, b, c in zip(point, first[1], first[0], strict=True))
        if abs(across) < fit_surface.AXIS_COSINE or abs(offset) > fit_surface.AXIS_TOLERANCE_MM:
            raise fit_surface.Unresolved(f"its face {index} isn't in the plane of face {held[0]}")


KINDS: Mapping[str, Callable[[Any, Mapping[str, Any]], object]] = {
    "bore": fit_surface.bore_of,
    "shaft": fit_surface.shaft_of,
    "plane_face": _plane_face,
    fit_surface.RIBBED: fit_surface.ribbed_bore_of,
}
"""Each kind a ``[features]`` table states, with the check of its geometry, which raises ``Unresolved``."""


def check(found: Mapping[str, Any], shape: Any) -> None:
    """Check ``found``, the part's features from its ``[features]`` table, already located on ``shape``, the shape its
    STEP reads back as: each patch's support type, and each feature's kind. ``FeaturesInvalid`` names the first
    that doesn't hold."""
    for name, feature in found.items():
        _supported(name, feature, shape)
        kind = feature["kind"]
        geometry = KINDS.get(kind)
        if geometry is None:
            raise features.FeaturesInvalid(f"{features.TABLE} at {name}: the kernel checks no kind {kind!r}")
        try:
            geometry(shape, feature)
        except fit_surface.Unresolved as error:
            raise features.FeaturesInvalid(
                f"{features.TABLE} at {name}: it isn't a {kind}: {error}"
            ) from None
