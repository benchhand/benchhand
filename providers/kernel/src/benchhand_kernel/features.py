# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's named features (design-v8.7 §2 Features, §3 Build tree; ``contracts/store/features.tsp``; prototype
``cadmodel.runner.feature_locators``).

When the request names a ``features`` destination, the worker calls the model's ``drawing_features(params, shape)``
with the shape ``build`` returned, while it holds it, and writes the part's ``FeaturesDocument`` there. A model
without the hook gets a document whose part has no feature. The hook's result is checked against
``DrawingFeaturesResult``, strictly, so a bool is no number, and then for what the schema can't say: each normal and
direction is a unit vector, and each relation names another feature of the same result. A result that fails either
check fails the part with ``kernel.features_invalid``, naming the hook, the place and the reason: nothing is dropped.
A hook that raises fails the part as its model does, with ``kernel.model_failed`` and the model's line."""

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
from pydantic import ValidationError

HOOK = "drawing_features"
CODE_INVALID = "kernel.features_invalid"
FORMAT = "benchhand.features/1"
UNIT_TOLERANCE = 1e-6
"""How far a normal's or a direction's length may be from 1, the prototype's bound."""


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


def _refused(error: ValidationError) -> str:
    first = error.errors()[0]
    where = ".".join(str(each) for each in first["loc"][1:]) or "the result"
    more = error.error_count() - 1
    return f"{where}: {first['msg']}" + (f" (and {more} more)" if more else "")


def _unit(vector: list[float], where: str) -> None:
    length = math.hypot(*vector)
    if abs(length - 1.0) > UNIT_TOLERANCE:
        raise FeaturesInvalid(f"{HOOK} result at {where}: it isn't a unit vector, its length is {length:.9g}")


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


def checked(result: Any) -> dict[str, Any]:
    """The part's features, by id, from what its hook returned. ``FeaturesInvalid`` when that isn't JSON, breaks
    ``DrawingFeaturesResult``, holds a non-unit vector or relates a feature to itself or to an unknown one."""
    try:
        text = json.dumps({"features": result}, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise FeaturesInvalid(f"{HOOK} returned a value that isn't plain JSON: {error}") from None
    try:
        parsed = DrawingFeaturesResult.model_validate_json(text, strict=True)
    except ValidationError as error:
        raise FeaturesInvalid(f"{HOOK} result at {_refused(error)}") from None
    for name, feature in parsed.features.items():
        _check(name, feature, parsed.features)
    return {name: _stored(feature) for name, feature in parsed.features.items()}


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
