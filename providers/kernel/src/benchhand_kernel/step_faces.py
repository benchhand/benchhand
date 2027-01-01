# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The authoring aid of a part.toml ``[features]`` table for a part imported as STEP (bead bhn-dyj9j; design note
bhn-7m48k section 1). Nobody types a witness to 1e-6 mm, so ``step_query`` lists a STEP's faces and writes the table
for the faces its caller chose, on the shape a build checks that table against.

- **Geometry.** :func:`authored` is that shape: the file's one top-level shape, written as STEP and read back by
  ``step.read_back``, the function the build reads a part back with, and valid (``readback.check_valid``). A file the
  build refuses as an imported part, one of two top-level shapes say, raises :class:`StepFacesError` with the build's
  reason, so the kernel offers no witness and writes no table for it.

- **Listing.** :func:`listing` gives each face of a page: its B-rep index, which is the index ``measure.faces_of`` and
  ``features.located`` count, its surface type (``record_features.support_type``), its axis and radius where it has
  them, and a witness: a point the kernel found on this face and on no other within ``features.WITNESS_TOLERANCE_MM``,
  with the face's outward normal there from ``measure.normal_at``, the function that validates a witness's normal. The
  search tries a few points of each face; a face where it found none has no witness the kernel can cite, and the row
  says so by omitting it. A page holds as many whole rows as the reply's ``budget`` takes, at least one.
- **Table.** :func:`table` takes the witness of each chosen face, builds the table as ``features.from_record`` reads
  one, and holds it to what a build holds it to, ``features.located`` and ``record_features.check``. A
  ``ribbed_bore`` names its faces by region, ``tip``, ``seat``, ``flank`` and ``lead_in``, and states its rib count
  as ``ribs`` (bead bhn-2ehl1). A table that fails either raises :class:`StepFacesError` with the build's own
  message: the kernel writes no table the build would refuse. It then renders the table as TOML text, which holds only enumerated names and floats, and refuses
  one larger than the reply's ``budget``.

The functions answer for the file they are given and say nothing of the part's own STEP: a part builds from the file
its record names, and its table is checked again at the build."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from benchhand_contracts.models.store.features_schema import RecordFeatures
from benchhand_provider import framing
from pydantic import ValidationError

from benchhand_kernel import features, fit_surface, measure, readback, record_features, step

DEFAULT_PAGE = 100
"""The faces of a page when the request names no ``limit``."""
LEAD_IN = "lead_in"
"""The region of a bore's entry cones."""
RIB_REGIONS = ("tip", "seat", "flank", LEAD_IN)
"""The regions of a ``ribbed_bore``, in the order its patches are written: each a key of its choice."""
RIBBED_FIELDS = ("ribs", "tip", "seat", "flank")
"""What only a ``ribbed_bore`` names, and must, besides its ``lead_in``: its count and its tips, seats and flanks."""
_ROUNDS = 3
"""The most samples of a face tried as its witness: the middle one, then the first and the last."""

Vector = tuple[float, float, float]


class StepFacesError(Exception):
    """A query the file can't answer: one a build refuses, a face it doesn't have, one with no witness found, a table
    a build would refuse or one larger than a reply."""


def authored(source: Path, scratch: Path) -> Any:
    """The shape a build of a part imported from the STEP file ``source`` checks its ``[features]`` table against: the
    file's one top-level shape, as it reads back from ``scratch`` (``step.read_back``), and valid. ``StepFacesError``
    with the build's reason for a file it refuses."""
    try:
        name, shape = step.read_shape(source)
        read = step.read_back(shape, name, scratch)
        readback.check_valid(read)
    except (step.StepError, readback.StepInvalid) as refused:
        raise StepFacesError(f"a build refuses this STEP file as an imported part: {refused}") from None
    return read.shape


def _size(value: Any) -> int:
    """The bytes ``value`` takes in a reply, encoded as the provider sends it."""
    return len(framing.dumps(value))


_ANALYTIC = {"cylinder": "Cylinder", "cone": "Cone", "sphere": "Sphere", "torus": "Torus"}
"""The ``BRepAdaptor_Surface`` accessor of each surface type that has a radius."""
_RADIUS = {"cylinder": "Radius", "cone": "RefRadius", "sphere": "Radius", "torus": "MajorRadius"}
"""The accessor of that surface's radius: a cone's is the one where its axis point lies on it."""


def _xyz(point: Any) -> list[float]:
    return [point.X(), point.Y(), point.Z()]


def _shape_facts(face: Any, surface_type: str) -> dict[str, Any]:
    """``face``'s axis, for a cylinder, a cone or a torus, and its radius, for those and a sphere, in the shape's
    coordinates. A radius of 0, as a cone's at its apex, is left out."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415

    accessor = _ANALYTIC.get(surface_type)
    if accessor is None:
        return {}
    analytic = getattr(BRepAdaptor_Surface(face, True), accessor)()
    facts: dict[str, Any] = {}
    if surface_type != "sphere":
        axis = analytic.Axis()
        facts["axis"] = {"point_mm": _xyz(axis.Location()), "direction": _xyz(axis.Direction())}
    if (radius := float(getattr(analytic, _RADIUS[surface_type])())) > 0.0:
        facts["radius_mm"] = radius
    return facts


def _candidates(face: Any) -> list[tuple[Vector, Vector]]:
    """The points of ``face`` to try as its witness, in order: the middle sample of ``measure.face_samples``, then the
    first and the last."""
    samples = measure.face_samples(face)
    order = dict.fromkeys([len(samples) // 2, 0, len(samples) - 1])
    return [samples[each] for each in order if 0 <= each < len(samples)][:_ROUNDS]


def _outward(face: Any, point: Vector) -> Vector | None:
    """The unit outward normal ``features.located`` finds at ``point``, or None where the surface has none."""
    found = measure.normal_at(face, point, features.WITNESS_TOLERANCE_MM)
    return None if found is None or not all(math.isfinite(each) for each in found) else found


def witnesses(shape: Any, indexes: Sequence[int]) -> dict[int, tuple[Vector, Vector]]:
    """The witness of each face of ``indexes``, those that have one: a point that lies on that face alone within
    ``features.WITNESS_TOLERANCE_MM``, with the face's outward normal there. One face index must name a face of
    ``shape``. Each round measures one candidate of every face still without a witness, in one pass over the shape's
    faces."""
    faces = measure.faces_of(shape)
    pending = {index: _candidates(faces[index]) for index in indexes}
    found: dict[int, tuple[Vector, Vector]] = {}
    for round_ in range(_ROUNDS):
        trying = [
            (index, each[round_])
            for index, each in pending.items()
            if index not in found and round_ < len(each)
        ]
        if not trying:
            break
        on = measure.faces_at(shape, [point for _, (point, _normal) in trying], features.WITNESS_TOLERANCE_MM)
        for (index, (point, _normal)), held in zip(trying, on, strict=True):
            outward = _outward(faces[index], point) if held == [index] else None
            if outward is not None:
                found[index] = (point, outward)
    return found


def _fitted(head: Mapping[str, Any], rows: Sequence[dict[str, Any]], budget: int) -> list[dict[str, Any]]:
    """The longest prefix of ``rows``, at least one row, that ``head`` with ``face_list`` holding it takes no more than
    ``budget`` bytes as."""
    used = _size({**head, "face_list": []})
    kept: list[dict[str, Any]] = []
    for row in rows:
        used += _size(row) + (1 if kept else 0)
        if kept and used > budget:
            break
        kept.append(row)
    return kept


def listing(shape: Any, first: int, limit: int, budget: int) -> dict[str, Any]:
    """The ``face_list`` values: the file's face count, ``first`` and the rows of the faces from ``first``, at most
    ``limit``, in B-rep order, and no more than take ``budget`` bytes: the next page starts after the last."""
    faces = measure.faces_of(shape)
    indexes = list(range(first, min(first + limit, len(faces))))
    found = witnesses(shape, indexes)
    rows = []
    for index in indexes:
        kind = record_features.support_type(faces[index])
        row: dict[str, Any] = {"face": index, "type": kind, **_shape_facts(faces[index], kind)}
        if index in found:
            row["witness"] = {"point_mm": list(found[index][0]), "normal": list(found[index][1])}
        rows.append(row)
    head = {"total_faces": len(faces), "first": first}
    return {**head, "face_list": _fitted(head, rows, budget)}


Region = tuple[int, str | None]
"""A face of a feature by its B-rep index, and the region its patch states, if any."""


def _patches(
    name: str, regions: Sequence[Region], faces: Sequence[Any], known: Mapping[int, tuple[Vector, Vector]]
) -> list[dict[str, Any]]:
    """The patches of feature ``name``, one for each of its faces, in the order of ``regions``."""
    patches = []
    for index, region in regions:
        if index not in known:
            raise StepFacesError(
                f"{name}: the kernel found no point that lies on face {index} alone, so it can't cite it"
            )
        point, normal = known[index]
        patch = {
            "support_type": record_features.support_type(faces[index]),
            "point_mm": list(point),
            "normal": list(normal),
        }
        patches.append({**patch, "region": region} if region else patch)
    return patches


def _ribbed_regions(name: str, feature: Mapping[str, Any]) -> list[Region]:
    """The faces of a ``ribbed_bore`` choice, each with its region, by ``RIB_REGIONS``. ``StepFacesError`` for a
    choice with a ``faces`` list or without its count or a region but ``lead_in``, or a face named in two regions: a
    patch has one."""
    if "faces" in feature:
        raise StepFacesError(f"{name}: a ribbed_bore names its faces by region, not as a faces list")
    if absent := [each for each in RIBBED_FIELDS if not feature.get(each)]:
        raise StepFacesError(f"{name}: a ribbed_bore needs its {absent[0]}")
    found: dict[int, str] = {}
    for region in RIB_REGIONS:
        for index in feature.get(region) or ():
            if index in found:
                raise StepFacesError(
                    f"{name}: face {index} is named as a {found[index]} and as a {region}, and a face has one region"
                )
            found[index] = region
    return [(index, region) for index, region in found.items()]


def _faces_regions(name: str, feature: Mapping[str, Any]) -> list[Region]:
    """The faces of a ``bore``, ``shaft`` or ``plane_face`` choice, the ``lead_in`` ones with their region.
    ``StepFacesError`` for a choice without ``faces`` or with a field only a ``ribbed_bore`` has, a ``lead_in`` of a
    face the feature doesn't carry or of a kind that has none."""
    kind = feature["kind"]
    if stray := [each for each in RIBBED_FIELDS if each in feature]:
        raise StepFacesError(f"{name}: a {kind} has no {stray[0]}, only a ribbed_bore has")
    if not feature.get("faces"):
        raise StepFacesError(f"{name}: a {kind} needs its faces")
    lead_in = feature.get(LEAD_IN) or []
    if lead_in and kind != "bore":
        raise StepFacesError(f"{name}: a {kind} has no lead_in faces, only a bore has")
    if stray := sorted(set(lead_in) - set(feature["faces"])):
        raise StepFacesError(f"{name}: lead_in names face {stray[0]}, which isn't one of its faces")
    return [(index, LEAD_IN if index in lead_in else None) for index in feature["faces"]]


def _regions(chosen: Mapping[str, Mapping[str, Any]], count: int) -> dict[str, list[Region]]:
    """The faces of each feature of the request with their regions. ``StepFacesError`` for a face the shape lacks, or
    a choice its kind doesn't allow."""
    planned: dict[str, list[Region]] = {}
    for name, feature in chosen.items():
        ribbed = feature["kind"] == fit_surface.RIBBED
        planned[name] = _ribbed_regions(name, feature) if ribbed else _faces_regions(name, feature)
        for index, _region in planned[name]:
            if index >= count:
                raise StepFacesError(f"the STEP file has no face {index}, it has {count}")
    return planned


def _built(chosen: Mapping[str, Mapping[str, Any]], shape: Any) -> dict[str, Any]:
    """The features of ``chosen`` as ``features.from_record`` stores them, each patch's witness on one face."""
    faces = measure.faces_of(shape)
    planned = _regions(chosen, len(faces))
    every = dict.fromkeys(index for regions in planned.values() for index, _region in regions)
    known = witnesses(shape, list(every))
    table = {
        name: {
            "kind": feature["kind"],
            **({"ribs": feature["ribs"]} if "ribs" in feature else {}),
            "patches": _patches(name, planned[name], faces, known),
        }
        for name, feature in chosen.items()
    }
    try:
        RecordFeatures.model_validate(table)
        found = features.from_record(table)
        features.located(found, shape, features.TABLE)
        record_features.check(found, shape)
    except (features.FeaturesInvalid, ValidationError) as error:
        raise StepFacesError(str(error)) from None
    return table


def _number(value: float) -> str:
    if not math.isfinite(value):
        raise StepFacesError("a witness isn't a finite number")
    return repr(float(value))


def _array(values: Sequence[float]) -> str:
    return "[" + ", ".join(_number(each) for each in values) + "]"


def _toml(table: Mapping[str, Any]) -> str:
    """``table`` as the ``[features]`` table of a part.toml. Each id matches ``^[a-z][a-z0-9_]*$``, a bare TOML key, and
    each string is a kind, a surface type or a region, none of which holds a character TOML escapes."""
    lines: list[str] = []
    for name, feature in table.items():
        lines += [
            f"[features.{name}]",
            f'kind = "{feature["kind"]}"',
            *([f"ribs = {int(feature['ribs'])}"] if "ribs" in feature else []),
            "",
        ]
        for patch in feature["patches"]:
            lines += [
                f"[[features.{name}.patches]]",
                f'support_type = "{patch["support_type"]}"',
                f"point_mm = {_array(patch['point_mm'])}",
                f"normal = {_array(patch['normal'])}",
                *([f'region = "{patch["region"]}"'] if "region" in patch else []),
                "",
            ]
    return "\n".join(lines)


def table(shape: Any, chosen: Mapping[str, Mapping[str, Any]], budget: int) -> str:
    """The part.toml ``[features]`` table, as TOML text, for the faces ``chosen`` names by feature id: each
    ``{"kind": ..., "faces": [...], "lead_in": [...]}``, or for a ``ribbed_bore`` ``{"kind": ..., "ribs": n, "tip":
    [...], "seat": [...], "flank": [...], "lead_in": [...]}``. ``StepFacesError`` when a face doesn't exist or has no
    witness found, the table fails what a build holds it to, or its ``toml`` value takes more than ``budget`` bytes."""
    text = _toml(_built(chosen, shape))
    if (size := _size({"toml": text})) > budget:
        raise StepFacesError(
            f"the table takes {size} bytes of the reply, which holds {budget}: write fewer features or faces at a time"
        )
    return text
