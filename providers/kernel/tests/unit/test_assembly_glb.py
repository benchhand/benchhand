# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel-free half of the assemble stage (spec 016, FR-021, FR-023, FR-058; bead bhn-cpd): the GLB container
and its node check (IR-158), the placement and identity rules of a leaf, and the merge of part GLBs into the GLB of
a tree. No kernel is installed or needed."""

from __future__ import annotations

import json
import math
import re
import struct
from pathlib import Path
from typing import Any

import pytest
from benchhand_kernel import assemble, assembly_glb, glb, placement

IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def part_glb() -> tuple[dict[str, Any], bytes]:
    points = struct.pack("<9f", 0, 0, 0, 0.001, 0, 0, 0, 0.001, 0)
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "faces", "mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
        "bufferViews": [{"buffer": 0, "byteLength": 36}],
        "buffers": [{"byteLength": 36}],
    }
    return document, points


def test_a_glb_packs_to_the_same_bytes_and_unpacks_to_what_went_in() -> None:
    document, binary = part_glb()

    packed = glb.pack(document, binary)

    assert packed == glb.pack(dict(reversed(list(document.items()))), binary)
    assert len(packed) % 4 == 0
    assert glb.unpack(packed) == (document, binary)


@pytest.mark.parametrize(
    "data",
    [b"", b"glTF" + b"\0" * 30, glb.pack(part_glb()[0], b"")[:-4]],
)
def test_bytes_that_are_not_a_glb_are_refused(data: bytes) -> None:
    with pytest.raises(glb.GlbError):
        glb.unpack(data)


def _glb_of(chunks: bytes) -> bytes:
    """A GLB whose outer header is right for ``chunks``, whatever the chunks hold."""
    return glb.HEADER.pack(glb.MAGIC, glb.VERSION, glb.HEADER.size + len(chunks)) + chunks


JSON_BODY = b'{"asset":{"version":"2.0"}}\x20'
"""A JSON chunk body of 28 bytes, four-byte aligned."""


@pytest.mark.parametrize(
    ("chunks", "message"),
    [
        (
            glb.CHUNK.pack(len(JSON_BODY), glb.JSON_CHUNK) + JSON_BODY + b"\0" * 4,
            "a chunk header runs past the end of the file",
        ),
        (
            glb.CHUNK.pack(6, glb.JSON_CHUNK) + b"{}    \0\0",
            "a chunk runs past the end of the file or isn't four-byte aligned",
        ),
        (
            glb.CHUNK.pack(8, glb.JSON_CHUNK) + b"{}  ",
            "a chunk runs past the end of the file or isn't four-byte aligned",
        ),
        (glb.CHUNK.pack(4, glb.JSON_CHUNK) + b"{x  ", "the JSON chunk doesn't parse: "),
        (glb.CHUNK.pack(4, glb.JSON_CHUNK) + b"\xff   ", "the JSON chunk doesn't parse: "),
        # the chunks are read in file order: the JSON chunk refuses before the truncated header after it is read
        (glb.CHUNK.pack(4, glb.JSON_CHUNK) + b"{x  " + b"\0" * 4, "the JSON chunk doesn't parse: "),
    ],
    ids=[
        "truncated chunk header",
        "misaligned chunk",
        "overlong chunk",
        "bad JSON",
        "bad UTF-8",
        "JSON first",
    ],
)
def test_a_glb_whose_chunks_are_broken_is_refused_with_the_first_fault(chunks: bytes, message: str) -> None:
    with pytest.raises(glb.GlbError, match="^" + re.escape(message)):
        glb.unpack(_glb_of(chunks))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["nodes"][0].update(mesh=3), "node 0 (faces) names mesh 3, which doesn't exist"),
        (lambda d: d["meshes"][0].update(primitives=[]), "node 0 (faces): mesh 0 has no primitive"),
        (lambda d: d["nodes"][0].pop("mesh"), "node 0 (faces) has no mesh"),
        (
            lambda d: d["accessors"][0].update(count=100),
            "mesh 0 primitive 0: accessor 0 runs past its buffer view",
        ),
        (
            lambda d: d["bufferViews"][0].update(byteLength=24),
            "mesh 0 primitive 0: accessor 0 runs past its buffer view",
        ),
        (
            lambda d: d["bufferViews"][0].update(byteStride=16),
            "mesh 0 primitive 0: accessor 0 runs past its buffer view",
        ),
        (
            lambda d: d["bufferViews"][0].update(byteOffset=4),
            "mesh 0 primitive 0: accessor 0: its buffer view runs past the binary chunk",
        ),
        (
            lambda d: d["bufferViews"][0].pop("byteLength"),
            "mesh 0 primitive 0: accessor 0: its buffer view has no byte offset or no length",
        ),
    ],
)
def test_a_node_without_a_mesh_or_with_an_empty_or_broken_one_fails_the_node_check(
    change: Any, message: str
) -> None:
    document, binary = part_glb()
    change(document)

    with pytest.raises(glb.GlbError, match=message.replace("(", r"\(").replace(")", r"\)")):
        glb.check_nodes(document, len(binary))


def test_a_byte_stride_under_the_element_width_is_refused_though_the_overlapping_elements_fit() -> None:
    """Three float32 ``VEC3`` positions, 12 bytes each, with a stride of 4 span 20 bytes, which fit a 24-byte view
    and chunk. The elements overlap, so the stride is refused, by the node check and by the merge that copies it."""
    document, binary = part_glb()
    document["bufferViews"][0].update(byteLength=24, byteStride=4)
    document["buffers"][0]["byteLength"] = 24
    binary = binary[:24]
    root = {
        "key": "product",
        "label": "one",
        "hidden": False,
        "children": [{"occurrence": "one", "pn": "LMP-0001", "placement": IDENTITY, "role": "make"}],
    }

    with pytest.raises(
        glb.GlbError, match="accessor 0's elements overlap: its buffer view's byte stride is under 12"
    ):
        glb.check_nodes(document, len(binary))
    with pytest.raises(glb.GlbError, match="byte stride is under 12"):
        assembly_glb.assemble_glb(root, {"LMP-0001": (document, binary)})


def test_an_empty_group_node_passes_the_node_check_and_an_empty_part_node_does_not() -> None:
    document, binary = part_glb()
    document["nodes"].append({"name": "[Purchased]", "extras": {"benchhand": {"kind": "group"}}})
    glb.check_nodes(document, len(binary))

    del document["nodes"][1]["extras"]
    with pytest.raises(glb.GlbError, match="has no mesh"):
        glb.check_nodes(document, len(binary))


@pytest.mark.parametrize(
    ("leaf", "who"),
    [
        ({"pn": "LMP-0001", "occurrence": "arm"}, "LMP-0001@arm"),
        ({"pn": "LMP-0001", "occurrence": "lmp-0001"}, "LMP-0001"),
    ],
)
def test_an_explicit_occurrence_is_pn_at_occurrence_and_an_implicit_one_is_the_part_number(
    leaf: dict[str, str], who: str
) -> None:
    assert placement.identity(leaf) == who


@pytest.mark.parametrize(
    ("matrix", "message"),
    [
        ([2.0, *IDENTITY[1:]], "isn't a rotation: it scales or shears"),
        (
            [-1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
            "mirrors the part",
        ),
        ([*IDENTITY[:15], 2.0], "has a last row other than 0 0 0 1"),
        ([*IDENTITY[:3], math.inf, *IDENTITY[4:]], "isn't 16 finite numbers"),
    ],
)
def test_a_placement_that_is_not_a_rotation_and_a_translation_is_refused(
    matrix: list[float], message: str
) -> None:
    with pytest.raises(placement.PlacementError, match=message):
        placement.rigid(matrix, "X")


def test_a_quarter_turn_about_z_and_a_move_become_the_gltf_matrix_in_metres_with_y_up() -> None:
    rotation, translation = placement.rigid(
        [0.0, -1.0, 0.0, 10.0, 1.0, 0.0, 0.0, 20.0, 0.0, 0.0, 1.0, 30.0, 0.0, 0.0, 0.0, 1.0], "X"
    )

    assert assembly_glb.to_gltf(rotation, translation) == [
        0.0, 0.0, -1.0, 0.0,  # noqa: E501
        0.0, 1.0, 0.0, 0.0,
        1.0, 0.0, 0.0, 0.0,
        0.01, 0.03, -0.02, 1.0,
    ]  # fmt: skip


def test_a_tree_merges_its_parts_into_nodes_that_share_each_parts_mesh() -> None:
    root = {
        "key": "product",
        "label": "twice",
        "hidden": False,
        "children": [
            {"occurrence": "one", "pn": "LMP-0001", "placement": IDENTITY, "role": "make"},
            {
                "occurrence": "two",
                "pn": "LMP-0001",
                "placement": [*IDENTITY[:3], 10.0, *IDENTITY[4:]],
                "role": "existing",
            },
        ],
    }

    merged = glb.unpack(assembly_glb.assemble_glb(root, {"LMP-0001": part_glb()}))
    document, binary = merged

    glb.check_nodes(document, len(binary))
    assert [each["name"] for each in document["nodes"] if "mesh" not in each] == [
        "LMP-0001@one",
        "LMP-0001@two",
        "twice",
    ]
    assert len(document["meshes"]) == 1
    assert [each.get("mesh") for each in document["nodes"] if "mesh" in each] == [0, 0]
    assert "matrix" not in document["nodes"][1]
    assert document["nodes"][3]["matrix"][12] == 0.01
    assert [each["extras"]["benchhand"] for each in document["nodes"] if "mesh" not in each] == [
        {"kind": "occurrence", "pn": "LMP-0001", "occurrence": "one", "role": "make", "hidden": False},
        {"kind": "occurrence", "pn": "LMP-0001", "occurrence": "two", "role": "existing", "hidden": False},
        {"kind": "group", "key": "product", "hidden": False},
    ]


def test_a_leaf_with_no_role_is_refused_rather_than_given_a_mark_the_viewer_cant_read() -> None:
    root = {
        "key": "product",
        "label": "twice",
        "hidden": False,
        "children": [{"occurrence": "one", "pn": "LMP-0001", "placement": IDENTITY}],
    }

    with pytest.raises(glb.GlbError, match="occurrence node's mark is refused: role"):
        assembly_glb.assemble_glb(root, {"LMP-0001": part_glb()})


def test_a_mark_a_part_glb_carries_never_reaches_the_assembly_and_its_other_extras_do() -> None:
    """``extras.benchhand`` is the assembly writer's alone (PR #1443 review r1): a part GLB whose node carries an
    occurrence mark, as a part GLB copied from another assembly would, gives an assembly whose only occurrence mark
    is the leaf's own, so no viewer reads a phantom occurrence inside it."""
    document, binary = part_glb()
    stale = {"kind": "occurrence", "pn": "LMP-0002", "occurrence": "ghost", "role": "buy", "hidden": False}
    document["nodes"][0]["extras"] = {"benchhand": stale, "note": "kept"}
    root = {
        "key": "product",
        "label": "one",
        "hidden": False,
        "children": [{"occurrence": "one", "pn": "LMP-0001", "placement": IDENTITY, "role": "make"}],
    }

    merged, _ = glb.unpack(assembly_glb.assemble_glb(root, {"LMP-0001": (document, binary)}))

    marks = [each["extras"]["benchhand"] for each in merged["nodes"] if "benchhand" in each.get("extras", {})]
    assert [each["kind"] for each in marks] == ["occurrence", "group"]
    assert marks[0]["occurrence"] == "one"
    assert [each.get("extras") for each in merged["nodes"] if "mesh" in each] == [{"note": "kept"}]


def test_a_mark_on_a_part_glb_s_mesh_never_reaches_the_assembly_and_its_other_extras_do() -> None:
    """A viewer copies a mesh's extras to its object as it does a node's (PR #1443 review r2), so a part GLB whose
    mesh carries an occurrence mark gives an assembly whose meshes carry none, and keep every other key."""
    document, binary = part_glb()
    stale = {"kind": "occurrence", "pn": "LMP-0002", "occurrence": "ghost", "role": "buy", "hidden": False}
    document["meshes"][0]["extras"] = {"benchhand": stale, "note": "kept"}
    root = {
        "key": "product",
        "label": "one",
        "hidden": False,
        "children": [{"occurrence": "one", "pn": "LMP-0001", "placement": IDENTITY, "role": "make"}],
    }

    merged, _ = glb.unpack(assembly_glb.assemble_glb(root, {"LMP-0001": (document, binary)}))

    assert [each.get("extras") for each in merged["meshes"]] == [{"note": "kept"}]


def test_a_tree_with_no_leaf_gives_groups_and_declares_no_buffer() -> None:
    """glTF 2.0 allows no buffer of zero bytes, so a GLB of groups alone declares none and has no binary chunk."""
    root = {"key": "product", "label": "bare", "hidden": False, "children": []}

    data = assembly_glb.assemble_glb(root, {})
    document, binary = glb.unpack(data)

    assert binary == b""
    assert not {"buffers", "bufferViews", "accessors", "meshes"} & set(document)
    assert document["nodes"] == [
        {"name": "bare", "extras": {"benchhand": {"kind": "group", "key": "product", "hidden": False}}}
    ]
    glb.check_nodes(document, 0)


# Joint frames (design-v8.8 M6.3b)

QUARTER_ABOUT_Z_AT_10 = [0.0, -1.0, 0.0, 10.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
HINGE = {
    "joint": "j-001",
    "type": "revolute",
    "parent": "base",
    "child": "arm",
    "axis": [1.0, 0.0, 0.0],
    "origin": [5.0, 0.0, 0.0],
    "nominal": 0.0,
    "range": [-45.0, 90.0],
}
CAP = {**HINGE, "joint": "j-002", "type": "fixed", "parent": "arm", "child": "cap", "origin": [0.0, 0.0, 0.0]}


def _jointed() -> dict[str, Any]:
    return {
        "key": "scene",
        "label": "hinge",
        "hidden": False,
        "children": [
            {"occurrence": "base", "pn": "LMP-0001", "placement": QUARTER_ABOUT_Z_AT_10, "role": "make"},
            {"occurrence": "arm", "pn": "LMP-0001", "placement": IDENTITY, "role": "make"},
            {"occurrence": "cap", "pn": "LMP-0001", "placement": IDENTITY, "role": "buy"},
        ],
    }


def test_the_scene_s_joints_become_frames_at_their_origins_under_a_hidden_joints_group() -> None:
    document, binary = glb.unpack(
        assembly_glb.assemble_glb(_jointed(), {"LMP-0001": part_glb()}, [HINGE, CAP])
    )

    glb.check_nodes(document, len(binary))
    nodes = document["nodes"]
    top = nodes[document["scenes"][0]["nodes"][0]]
    group = nodes[top["children"][-1]]
    assert (group["name"], group["extras"]["benchhand"]) == (
        "[Joints]",
        {"kind": "group", "key": "joints", "hidden": True},
    )
    hinge, cap = (nodes[each] for each in group["children"])
    assert (hinge["name"], cap["name"]) == ("j-001 (revolute, -45 to 90 deg)", "j-002 (fixed)")
    assert hinge["extras"]["benchhand"] == {"kind": "joint", **HINGE, "hidden": True}
    assert cap["extras"]["benchhand"] == {"kind": "joint", **CAP, "hidden": True}
    # the origin (5, 0, 0) of the base, turned a quarter about Z and moved 10 along X: (10, 5, 0) mm
    assert hinge["matrix"][12:15] == [0.01, 0.0, -0.005]
    assert hinge["matrix"][:3] == [0.0, 0.0, -1.0]
    assert "matrix" not in cap
    assert not {"mesh", "children"} & (set(hinge) | set(cap))


def test_a_joint_whose_parent_is_no_leaf_of_the_tree_is_refused() -> None:
    with pytest.raises(glb.GlbError, match="the parent of joint j-001, lid, is no leaf of the scene"):
        assembly_glb.assemble_glb(_jointed(), {"LMP-0001": part_glb()}, [{**HINGE, "parent": "lid"}])


@pytest.mark.parametrize(
    ("joints", "message"),
    [
        (
            [{**HINGE, "child": "arm/ring"}],
            "the child of joint j-001, arm/ring, is no leaf of the scene of hinge",
        ),
        ([HINGE, HINGE], "a joint of hinge is given twice"),
    ],
    ids=["child-not-a-leaf", "twice"],
)
def test_the_assemble_stage_refuses_a_joint_it_cant_frame_before_it_reads_any_geometry(
    tmp_path: Path, joints: list[dict[str, Any]], message: str
) -> None:
    job = {
        "trees": [{"model": "hinge", "product": _jointed(), "scene": _jointed(), "joints": joints}],
        "geometry": [{"pn": "LMP-0001", "step": {"path": "/nowhere.step"}, "glb": {"path": "/nowhere.glb"}}],
        "outputs": [{"model": "hinge"}],
    }
    (tmp_path / "job.json").write_text(json.dumps(job), encoding="utf-8")

    result = assemble.assemble_models(
        {"file": str(tmp_path / "job.json"), "result": str(tmp_path / "out.json")}
    )

    assert result["error"] == {"code": "kernel.tree_refused", "message": message}
    assert not (tmp_path / "out.json").exists()
