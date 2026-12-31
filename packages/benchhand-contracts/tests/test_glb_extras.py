# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``extras.benchhand`` mark of a GLB node (``viewer/glb-extras``): the schema the viewer reads and the model
the kernel writes from judge the same marks."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.viewer.glb_extras_schema import GlbMark
from pydantic import ValidationError

SCHEMA = "https://benchhand.dev/contracts/viewer/glb-extras.schema.json"
OCCURRENCE = {
    "kind": "occurrence",
    "pn": "LMP-0008",
    "occurrence": "base-bushing",
    "role": "buy",
    "hidden": False,
}
JOINT = {
    "kind": "joint",
    "joint": "j-003",
    "type": "revolute",
    "parent": "upper-link",
    "child": "head",
    "axis": [0.0, 1.0, 0.0],
    "origin": [360.0, 0.0, 40.0],
    "nominal": 0.0,
    "range": [-45.0, 45.0],
    "hidden": True,
}
MARKS = [
    {"kind": "group", "key": "product", "hidden": False},
    OCCURRENCE,
    JOINT,
]


@pytest.mark.parametrize("mark", MARKS, ids=[each["kind"] for each in MARKS])
def test_each_kind_of_mark_is_whole_to_the_schema_and_the_model(mark: dict[str, Any]) -> None:
    assert violations(SCHEMA, mark) == []
    assert GlbMark.model_validate(mark).root.model_dump(mode="json") == mark


@pytest.mark.parametrize(
    "mark",
    [
        {k: v for k, v in OCCURRENCE.items() if k != "role"},
        {**OCCURRENCE, "role": "product"},
        {**OCCURRENCE, "pn": "lmp-0008"},
        {**OCCURRENCE, "hidden": 2},
        {**OCCURRENCE, "extra": 1},
        {"kind": "group", "key": "", "hidden": False},
        {k: v for k, v in JOINT.items() if k != "joint"},
        {k: v for k, v in JOINT.items() if k != "axis"},
        {**JOINT, "type": "ball"},
        {**JOINT, "range": [-45.0]},
        {**JOINT, "child": "Head"},
    ],
    ids=[
        "no-role",
        "unknown-role",
        "bad-pn",
        "hidden-not-bool",
        "extra-key",
        "empty-key",
        "joint-no-id",
        "joint-no-axis",
        "joint-unknown-type",
        "joint-range-of-one",
        "joint-child-not-a-path",
    ],
)
def test_a_mark_the_viewer_cant_read_is_refused_by_the_schema_and_the_model(mark: dict[str, Any]) -> None:
    assert violations(SCHEMA, mark) != []
    with pytest.raises(ValidationError):
        GlbMark.model_validate(mark)
