# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a ``drawing_features`` result may hold (design-v8.7 §2 Features; ``contracts/store/features.tsp``; bead
bhn-ni4ib.29), kernel-free. Ported, as behaviour, from the prototype's ``test_drawing_features.py``
``FeatureLocatorContract``: ``test_valid_result_is_copied_as_plain_json`` and ``test_invalid_results_are_contract_errors``.
Its frame cases go: v8 has no ``model_frame``, and a witness is in the STEP's coordinates. Its manufacture_features
cases go with that hook, which v8 doesn't call. The kernel suites (``tests/kernel/test_features.py``) run the hook in a
worker."""

from __future__ import annotations

import json
import types
from typing import Any

import pytest
from benchhand_kernel.features import FeaturesInvalid, checked, hook_of


def locator(**changes: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "kind": "bore",
        "frame": "assembly_zero",
        "patches": [{"support_type": "cylinder", "point_mm": [3.0, 0.0, 10.0], "normal": [-1.0, 0.0, 0.0]}],
    }
    value.update(changes)
    return value


def test_a_valid_result_becomes_the_document_s_features_as_plain_json() -> None:
    found = checked(
        {
            "hub_bore": locator(anchors={"entry": {"point_mm": (0, 0, 20), "direction": [0, 0, -1]}}),
            "bed_face": locator(
                kind="plane_face",
                relations={"perpendicular_to": ["hub_bore"]},
                patches=[
                    {
                        "support_type": "plane",
                        "point_mm": [0, 0, 0],
                        "normal": [0, 0, -1],
                        "region": "head_side_cheek",
                    }
                ],
            ),
        }
    )

    assert (
        json.loads(json.dumps(found))
        == found
        == {
            "hub_bore": {
                "kind": "bore",
                "source": "drawing_features",
                "locator": {
                    "patches": [
                        {"support_type": "cylinder", "point_mm": [3.0, 0.0, 10.0], "normal": [-1.0, 0.0, 0.0]}
                    ],
                    "anchors": {"entry": {"point_mm": [0.0, 0.0, 20.0], "direction": [0.0, 0.0, -1.0]}},
                },
            },
            "bed_face": {
                "kind": "plane_face",
                "source": "drawing_features",
                "locator": {
                    "patches": [
                        {
                            "support_type": "plane",
                            "point_mm": [0.0, 0.0, 0.0],
                            "normal": [0.0, 0.0, -1.0],
                            "region": "head_side_cheek",
                        }
                    ]
                },
                "relations": {"perpendicular_to": ["hub_bore"]},
            },
        }
    )


def patch(**changes: Any) -> list[dict[str, Any]]:
    return [{"support_type": "plane", "point_mm": [0, 0, 0], "normal": [0, 0, 1], **changes}]


INVALID = {
    "empty": ({}, "at the result: {} should be non-empty"),
    "not a mapping": ([locator()], "is not of type 'object'"),
    "camel-case id": ({"HubBore": locator()}, "at HubBore: 'HubBore' does not match"),
    "unknown frame": (
        {"hub_bore": locator(frame="manufacture")},
        "at hub_bore.frame: 'manufacture' is not one of",
    ),
    "unknown locator key": (
        {"hub_bore": locator(value=5.0)},
        "at hub_bore: Additional properties are not allowed ('value' was unexpected)",
    ),
    "no patches": (
        {"hub_bore": locator(patches=[])},
        "at hub_bore.patches: [] should be non-empty",
    ),
    "unknown support": (
        {"hub_bore": locator(patches=patch(support_type="nurbs"))},
        "at hub_bore.patches.0.support_type: 'nurbs' is not one of",
    ),
    "null region": (
        {"hub_bore": locator(patches=patch(region=None))},
        "at hub_bore.patches.0.region: None is not of type 'string'",
    ),
    "null direction": (
        {"hub_bore": locator(anchors={"entry": {"point_mm": [0, 0, 0], "direction": None}})},
        "at hub_bore.anchors.entry.direction: None is not of type 'array'",
    ),
    "null relations": (
        {"hub_bore": locator(relations=None)},
        "at hub_bore.relations: None is not of type 'object'",
    ),
    "kernel object as point": (
        {"hub_bore": locator(patches=patch(point_mm=object()))},
        "returned a value that isn't plain JSON: Object of type object",
    ),
    "bool as a coordinate": (
        {"hub_bore": locator(patches=patch(point_mm=[True, 0, 0]))},
        "at hub_bore.patches.0.point_mm.0: True is not of type 'number'",
    ),
    "non-finite point": (
        {"hub_bore": locator(patches=patch(point_mm=[0, float("nan"), 0]))},
        "returned a value that isn't plain JSON: Out of range float values",
    ),
    "normal not unit": (
        {"hub_bore": locator(patches=patch(normal=[0, 0, 2]))},
        "at hub_bore.patches.0.normal: it isn't a unit vector, its length is 2",
    ),
    "direction not unit": (
        {"hub_bore": locator(anchors={"entry": {"point_mm": [0, 0, 0], "direction": [0, 0.5, 0]}})},
        "at hub_bore.anchors.entry.direction: it isn't a unit vector, its length is 0.5",
    ),
    "relation to unknown feature": (
        {"hub_bore": locator(relations={"coaxial_with": ["journal"]})},
        "at hub_bore.relations.coaxial_with: 'journal' isn't another feature of this part",
    ),
    "relation to itself": (
        {"hub_bore": locator(relations={"coaxial_with": ["hub_bore"]})},
        "at hub_bore.relations.coaxial_with: 'hub_bore' isn't another feature of this part",
    ),
}


@pytest.mark.parametrize(("value", "message"), INVALID.values(), ids=INVALID.keys())
def test_a_result_that_breaks_the_contract_is_kernel_features_invalid_naming_where(
    value: Any, message: str
) -> None:
    with pytest.raises(FeaturesInvalid) as raised:
        checked(value)

    assert raised.value.code == "kernel.features_invalid"
    assert message in str(raised.value)


def test_a_model_without_the_hook_has_none_and_a_bound_non_callable_is_refused() -> None:
    model = types.ModuleType("model")
    model.__file__ = "parts/TST-0001/model.py"
    assert hook_of(model) is None

    model.drawing_features = {}  # type: ignore[attr-defined]

    with pytest.raises(
        FeaturesInvalid, match=r"^parts/TST-0001/model\.py: drawing_features is not callable$"
    ):
        hook_of(model)
