# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the ``cad-app/document-export`` hook refuses of a scene before any job starts (design-v8.7 §22, M4.18a)."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_cad_app_freecad.hooks.document_scene import scene_problem


def occurrence(id_: str, **fields: Any) -> dict[str, Any]:
    return {"id": id_, "at": [0, 0, 0], "rot": {"axis": [0, 0, 1], "deg": 0}, "role": "product"} | fields


def scene(**fields: Any) -> dict[str, Any]:
    return {
        "project": "lamp-fdm",
        "version": {"name": "0.1.0", "commit": "0" * 40},
        "parts": [
            {"pn": "LMP-0001", "title": "Base", "supply": "make", "step": "/work/a.step"},
            {"pn": "LMP-0002", "title": "Arm", "supply": "make", "step": "/work/b.step"},
        ],
        "subassemblies": [
            {"id": "arm_sub", "title": "Arm"},
            {"id": "elbow_sub", "title": "E", "parent": "arm_sub"},
        ],
        "occurrences": [
            occurrence("base", pn="LMP-0001"),
            occurrence("arm", sub="arm_sub"),
            occurrence("pin", pn="LMP-0002", parent="elbow_sub"),
        ],
        "joints": [],
    } | fields


def test_a_scene_whose_references_all_name_what_it_lists_is_buildable() -> None:
    assert scene_problem(scene()) is None


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"parts": [scene()["parts"][0], scene()["parts"][0]]}, "part number LMP-0001 twice"),
        ({"subassemblies": [{"id": "a", "title": "A"}, {"id": "a", "title": "B"}]}, "subassembly a twice"),
        (
            {"occurrences": [occurrence("x", pn="LMP-0001"), occurrence("x", pn="LMP-0002")]},
            "occurrence x twice",
        ),
        ({"occurrences": [occurrence("x", pn="NOPE-0001")]}, "x is of the part NOPE-0001"),
        ({"occurrences": [occurrence("x", sub="nope_sub")]}, "x is of the subassembly nope_sub"),
        ({"occurrences": [occurrence("x", pn="LMP-0001", parent="nope_sub")]}, "x sits in nope_sub"),
        ({"subassemblies": [{"id": "a", "title": "A", "parent": "nope_sub"}]}, "a sits in nope_sub"),
        (
            {"occurrences": [occurrence("x", pn="LMP-0001", rot={"axis": [0, 0, 0], "deg": 0})]},
            "x has no axis",
        ),
    ],
)
def test_a_scene_that_repeats_an_id_or_names_what_it_doesnt_list_is_described(
    change: dict[str, Any], says: str
) -> None:
    problem = scene_problem(scene(**change))

    assert problem is not None
    assert says in problem


@pytest.mark.parametrize(
    "change",
    [
        {
            "subassemblies": [
                {"id": "a", "title": "A", "parent": "b"},
                {"id": "b", "title": "B", "parent": "a"},
            ],
            "occurrences": [],
        },
        {"occurrences": [occurrence("x", sub="arm_sub", parent="arm_sub")]},
        {"occurrences": [occurrence("x", sub="arm_sub", parent="elbow_sub")]},
        {
            "subassemblies": [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}],
            "occurrences": [occurrence("x", sub="b", parent="a"), occurrence("y", sub="a", parent="b")],
        },
    ],
)
def test_a_subassembly_that_contains_itself_has_no_finite_document(change: dict[str, Any]) -> None:
    problem = scene_problem(scene(**change))

    assert problem is not None
    assert "contain themselves" in problem


def test_a_subassembly_placed_twice_in_different_holders_is_not_a_cycle() -> None:
    placed = scene(
        occurrences=[
            occurrence("a1", sub="elbow_sub"),
            occurrence("a2", sub="elbow_sub", parent="arm_sub"),
            occurrence("a3", sub="arm_sub"),
        ]
    )

    assert scene_problem(placed) is None
