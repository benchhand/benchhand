# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's named features (design-v8.7 §2 Features, §3 Build tree; ``contracts/store/features.tsp``; prototype
``cadmodel.runner.feature_locators``).

When the request names a ``features`` destination, the worker calls the model's ``drawing_features(params, shape)``
with the shape ``build`` returned, while it holds it, and writes the part's ``FeaturesDocument`` there. A model
without the hook gets a document whose part has no feature. The hook's result, as JSON, is checked against the
generated ``DrawingFeaturesResult`` schema, so a bool is no number and an optional member set to null is refused,
not dropped, and then for what the schema can't say: each normal and direction is a unit vector, and each relation
names another feature of the same result. Once the part's STEP reads back, each patch's witness point must lie on
exactly one face of that shape, within ``WITNESS_TOLERANCE_MM``, with the patch's normal that face's outward normal
there, so a consumer resolves every patch to one face. A
result that fails any check fails the part with ``kernel.features_invalid``, naming the hook, the place and the
reason, and no features file is written: nothing is dropped. A hook that raises fails the part as its model does,
with ``kernel.model_failed`` and the model's line.

A part imported as STEP runs no hook: its features are its ``part.toml`` ``[features]`` table, which the request
carries as ``record_features`` (bead bhn-4umo9). :func:`from_record` stores them with source ``record``, after the
same unit-vector check, and :func:`located` holds them to the same faces; ``benchhand_kernel.record_features`` checks
the rest."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

from benchhand_contracts.models.store.features_schema import (
    DrawingFeature,
    DrawingFeaturesResult,
    FeaturesDocument,
)
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import violations

from benchhand_kernel import measure

HOOK = "drawing_features"
RECORD = "record"
"""The source of a feature of a part.toml ``[features]`` table."""
TABLE = "the [features] table"
"""How an error names a part.toml ``[features]`` table, where it names a hook's result as ``HOOK result``."""
CODE_INVALID = "kernel.features_invalid"
FORMAT = "benchhand.features/1"
UNIT_TOLERANCE = 1e-6
"""How far a normal's or a direction's length may be from 1, the prototype's bound."""
WITNESS_TOLERANCE_MM = 1e-6
"""How far a witness point may be from the face it names, in the part's read-back STEP."""
NORMAL_COSINE = 1 - 1e-6
"""How near a patch's normal must be to its face's outward normal at the witness: the cosine of the angle between
them, within about 0.08 degrees, as the drawing layer resolves a patch (``drawing.resolve.NORMAL_COSINE``)."""
RESULT_SCHEMA = contract_id("store/features.schema.json#/$defs/DrawingFeaturesResult")
MAX_REASON = 200
"""The most characters of a schema violation's message kept in the error, which can quote a whole feature."""


class FeaturesInvalid(Exception):
    """A ``drawing_features`` hook that isn't callable, or a result that breaks the features contract."""

    code = CODE_INVALID


def hook_of(module: ModuleType) -> Callable[..., Any] | None:
    """The model's ``drawing_features``, or None when it defines none. ``FeaturesInvalid`` when the name is bound
    to something that can't be called."""
    if HOOK not in vars(module):
        return None
    hook = vars(module)[HOOK]
    if not callable(hook):
        raise FeaturesInvalid(f"{module.__file__}: {HOOK} is not callable")
    return hook


def _refused(value: Any) -> str | None:
    """Where and how ``value``, the wrapped result, first breaks ``DrawingFeaturesResult``, or None."""
    found = violations(RESULT_SCHEMA, value)
    if not found:
        return None
    first = found[0]
    steps = first.pointer.split("/")[2:]
    where = ".".join(each.replace("~1", "/").replace("~0", "~") for each in steps) or "the result"
    reason = first.message if len(first.message) <= MAX_REASON else first.message[: MAX_REASON - 1] + "…"
    more = len(found) - 1
    return f"{where}: {reason}" + (f" (and {more} more)" if more else "")


def _unit(vector: list[float], where: str, what: str = f"{HOOK} result") -> None:
    length = math.hypot(*vector)
    if abs(length - 1.0) > UNIT_TOLERANCE:
        raise FeaturesInvalid(f"{what} at {where}: it isn't a unit vector, its length is {length:.9g}")


def _check(name: str, feature: DrawingFeature, names: Mapping[str, DrawingFeature]) -> None:
    for index, patch in enumerate(feature.patches):
        _unit(patch.normal, f"{name}.patches.{index}.normal")
    for anchor, point in (feature.anchors.root if feature.anchors else {}).items():
        if point.direction is not None:
            _unit(point.direction, f"{name}.anchors.{anchor}.direction")
    for relation, targets in (feature.relations.root if feature.relations else {}).items():
        for target in targets.root:
            if target == name or target not in names:
                raise FeaturesInvalid(
                    f"{HOOK} result at {name}.relations.{relation}: {target!r} isn't another feature of this part"
                )


def _stored(feature: DrawingFeature) -> dict[str, Any]:
    """The document's ``Feature`` for one checked hook feature: its kind, source, locator and relations."""
    found = feature.model_dump(mode="json", exclude_none=True)
    locator = {key: found[key] for key in ("patches", "anchors") if key in found}
    stored = {"kind": found["kind"], "source": HOOK, "locator": locator}
    if "relations" in found:
        stored["relations"] = found["relations"]
    return stored


def from_record(table: Mapping[str, Any]) -> dict[str, Any]:
    """The part's features, by id, from ``table``, its part.toml ``[features]`` table as the request carries it, which
    its schema bounds: each stored with source ``record``, a ``ribbed_bore`` with its ``ribs``. ``FeaturesInvalid``
    when a normal isn't a unit vector."""
    stored: dict[str, Any] = {}
    for name, feature in table.items():
        patches = [dict(patch) for patch in feature["patches"]]
        for index, patch in enumerate(patches):
            _unit(patch["normal"], f"{name}.patches.{index}.normal", TABLE)
        stored[name] = {"kind": feature["kind"], "source": RECORD, "locator": {"patches": patches}}
        if feature.get("ribs") is not None:
            stored[name]["ribs"] = feature["ribs"]
    return stored


def checked(result: Any) -> dict[str, Any]:
    """The part's features, by id, from what its hook returned. ``FeaturesInvalid`` when that isn't JSON, breaks
    the ``DrawingFeaturesResult`` schema, holds a non-unit vector or relates a feature to itself or to an unknown
    one."""
    try:
        text = json.dumps({"features": result}, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise FeaturesInvalid(f"{HOOK} returned a value that isn't plain JSON: {error}") from None
    refused = _refused(json.loads(text))
    if refused is not None:
        raise FeaturesInvalid(f"{HOOK} result at {refused}")
    parsed = DrawingFeaturesResult.model_validate_json(text, strict=True)
    for name, feature in parsed.features.items():
        _check(name, feature, parsed.features)
    return {name: _stored(feature) for name, feature in parsed.features.items()}


def _facing(patch: Mapping[str, Any], face: Any) -> bool:
    """Whether ``patch``'s normal, a checked unit vector, is ``face``'s outward normal at its witness."""
    outward = measure.normal_at(face, patch["point_mm"], WITNESS_TOLERANCE_MM)
    if outward is None:
        return False
    dot = math.fsum(a * b for a, b in zip(outward, patch["normal"], strict=True))
    return (
        dot / math.hypot(*patch["normal"]) >= NORMAL_COSINE
    )  # a unit vector within its tolerance, not exactly


def located(found: Mapping[str, Any], shape: Any, what: str = f"{HOOK} result") -> None:
    """Check that each patch's witness point in ``found``, the part's checked features, lies on exactly one face of
    ``shape``, the shape the part's STEP reads back as, and that the patch's normal is that face's outward normal
    there. ``FeaturesInvalid`` names the first that lies on none, or on more than one, which a consumer couldn't
    resolve to its face, or whose normal points another way, which a consumer would match to no face. ``what`` names
    where the features came from, the hook's result or the part.toml table."""
    where = [
        (name, index, patch)
        for name, feature in found.items()
        for index, patch in enumerate(feature["locator"]["patches"])
    ]
    on = measure.faces_at(shape, [patch["point_mm"] for _, _, patch in where], WITNESS_TOLERANCE_MM)
    faces = measure.faces_of(shape) if where else []
    for (name, index, patch), held in zip(where, on, strict=True):
        point = patch["point_mm"]
        if len(held) != 1:
            listed = "no face" if not held else f"{len(held)} faces, {', '.join(map(str, held))},"
            raise FeaturesInvalid(
                f"{what} at {name}.patches.{index}: the witness {point} lies on {listed} of the part's STEP "
                f"within {WITNESS_TOLERANCE_MM:g} mm, not on one"
            )
        if not _facing(patch, faces[held[0]]):
            raise FeaturesInvalid(
                f"{what} at {name}.patches.{index}: the normal {patch['normal']} isn't the outward normal of "
                f"face {held[0]} of the part's STEP at the witness {point}"
            )


def faces_of_feature(feature: Mapping[str, Any], shape: Any) -> list[int] | str:
    """The B-rep indices of the faces of ``shape`` that carry ``feature``, a stored feature of the part, in B-rep
    order: each patch's witness on exactly one face whose outward normal there is the patch's, as :func:`located`
    checks them when the features are written. Or why it doesn't resolve, as text."""
    patches = feature["locator"]["patches"]
    on = measure.faces_at(shape, [patch["point_mm"] for patch in patches], WITNESS_TOLERANCE_MM)
    faces = measure.faces_of(shape)
    held: set[int] = set()
    for index, (patch, found) in enumerate(zip(patches, on, strict=True)):
        if len(found) != 1 or not _facing(patch, faces[found[0]]):
            return f"patch {index} lies on {len(found)} faces of the part's STEP, not on one with its normal"
        held.add(found[0])
    return sorted(held)


def write(path: Path, pn: str, features: Mapping[str, Any]) -> None:
    """Write part ``pn``'s ``FeaturesDocument`` to ``path`` as sorted, compact JSON, so the same features give the
    same bytes."""
    document = FeaturesDocument.model_validate(
        {"format": FORMAT, "parts": {pn: {"features": dict(features)}}}
    )
    value = document.model_dump(mode="json", exclude_none=True, by_alias=True)
    path.write_bytes(
        (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
    )
