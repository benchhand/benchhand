# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assemble`` stage of ``kernel/build`` (spec 016, FR-021, FR-022, FR-058, FR-070, FR-073; bead bhn-cpd):
the product and scene files of a model, from the trees of the request and the verified geometry of every part a
leaf names, driven over the protocol against the real provider and the real kernel (``provider_driver.py``).

The trees are those of spec 006's synthetic lamp, as ``benchhand_core.kernel.trees`` gives them
(``packages/benchhand-core/tests/kernel/test_trees.py``): one made part moved 10 mm, one bought fastener, the
customer's desk, a tool and a kit item. The parts come from both kernels: this suite's kernel builds four of them,
and the fifth is the committed STEP file of the other kernel (``fixtures/mixed-kernel-ap242/parts``). A part's GLB
is a one-triangle stand-in, because the assembly only places it. ``test_the_mixed_kernel_fixture_matches_its_expected_tree``
checks the committed file of FR-073, and ``BENCHHAND_WRITE_FIXTURE=1`` writes it again from the same request."""

from __future__ import annotations

import hashlib
import json
import os
import re
import struct
from pathlib import Path
from typing import Any

import pytest
from benchhand_kernel import adapters, assemble, assembly_glb, assembly_step, glb, inputs, quiet, step
from provider_driver import Result, provider

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
quiet.install()  # the parts these tests write in this process print no OCCT banner
OTHER = next(kernel for kernel in adapters.KERNELS if kernel != SUITE)
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "mixed-kernel-ap242"
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
MOVED = [1.0, 0.0, 0.0, 10.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
MADE, BOUGHT, EXISTING, TOOL, KIT = "LMP-0001", "LMP-0002", "LMP-0003", "LMP-0004", "LMP-0005"
NAMES = {
    MADE: "LMP-0001 Arm A",
    BOUGHT: {"cadquery": "BD-0001 Post A", "build123d": "CQ-0001 Plate A"}[
        SUITE
    ],  # the other kernel's own file
    EXISTING: "LMP-0003 Desk A",
    TOOL: "LMP-0004 Jig A",
    KIT: "LMP-0005 Spare A",
}
SIZES = {MADE: (30, 12, 6), EXISTING: (200, 100, 18), TOOL: (20, 20, 20), KIT: (14, 14, 4)}


def node(key: str, label: str, children: list[dict[str, Any]], hidden: bool = False) -> dict[str, Any]:
    return {"key": key, "label": label, "hidden": hidden, "children": children}


ROLES = {MADE: "make", BOUGHT: "buy", EXISTING: "existing", TOOL: "tooling", KIT: "make"}
"""What each part is to a viewer, as the host gives it in its leaf's ``role``."""


def leaf(occurrence: str, pn: str, placement: list[float] = IDENTITY) -> dict[str, Any]:
    return {"occurrence": occurrence, "pn": pn, "placement": placement, "role": ROLES[pn]}


PRODUCT_BASE = node(
    "base",
    "Base",
    [
        node("group-made", "[Made]", [leaf("arm", MADE, MOVED)]),
        node(
            "group-purchased",
            "[Purchased]",
            [node("group-fasteners", "[Fasteners]", [leaf("screw", BOUGHT)])],
        ),
    ],
)
KIT_GROUP = node(
    "group-kit",
    "[Kit]",
    [node("group-made", "[Made]", [leaf("spare", KIT)]), node("group-purchased", "[Purchased]", [])],
    hidden=True,
)
LAMP = {
    "model": "lamp",
    "product": node("product", "lamp", [PRODUCT_BASE, KIT_GROUP]),
    "scene": node(
        "scene",
        "lamp",
        [
            node("group-product", "[Product]", [PRODUCT_BASE, KIT_GROUP]),
            node(
                "group-context", "[Context]", [node("group-existing", "[Existing]", [leaf("desk", EXISTING)])]
            ),
            node("group-tooling", "[Tooling]", [leaf("jig", TOOL)], hidden=True),
        ],
    ),
}


def placed(name: str, pn: str, hidden: bool = False, placement: list[float] = IDENTITY) -> dict[str, Any]:
    return {"name": name, "definition": NAMES[pn], "placement": placement, "hidden": hidden}


def group(name: str, children: list[dict[str, Any]], hidden: bool = False) -> dict[str, Any]:
    return {"name": name, "hidden": hidden, "children": children}


READ_PRODUCT_BASE = group(
    "Base",
    [
        group("[Made]", [placed("LMP-0001@arm", MADE, placement=MOVED)]),
        group("[Purchased]", [group("[Fasteners]", [placed("LMP-0002@screw", BOUGHT)])]),
    ],
)
READ_KIT = group(
    "[Kit]", [group("[Made]", [placed("LMP-0005@spare", KIT, True)], True), group("[Purchased]", [])], True
)
PRODUCT_TREE = group("lamp", [READ_PRODUCT_BASE, READ_KIT])
SCENE_TREE = group(
    "lamp",
    [
        group("[Product]", [READ_PRODUCT_BASE, READ_KIT]),
        group("[Context]", [group("[Existing]", [placed("LMP-0003@desk", EXISTING)])]),
        group("[Tooling]", [placed("LMP-0004@jig", TOOL, True)], True),
    ],
)


def _box(size: tuple[int, int, int]) -> Any:
    if SUITE == "cadquery":
        import cadquery as cq  # noqa: PLC0415

        return cq.Workplane("XY").box(*size).val()
    import build123d as bd  # noqa: PLC0415

    return bd.Box(*size)


def tiny_glb() -> bytes:
    """A GLB of one triangle in a node of its own, which is all an assembly needs of a part's GLB."""
    points = struct.pack("<9f", 0, 0, 0, 0.001, 0, 0, 0, 0.001, 0)
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "faces", "mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [0, 0, 0],
                "max": [0.001, 0.001, 0],
            }
        ],
        "bufferViews": [{"buffer": 0, "byteLength": 36}],
        "buffers": [{"byteLength": 36}],
    }
    return glb.pack(document, points)


def geometry(entries: dict[str, Path], folder: Path) -> list[dict[str, Any]]:
    """The ``PartGeometry`` of each STEP in ``entries``, with a one-triangle GLB beside it."""
    found = []
    for pn, path in entries.items():
        glb_path = folder / f"{pn}.glb"
        glb_path.write_bytes(tiny_glb())
        found.append(
            {
                "pn": pn,
                "step": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
                "glb": {"path": str(glb_path), "sha256": hashlib.sha256(glb_path.read_bytes()).hexdigest()},
                "source": "built",
            }
        )
    return found


def lamp_parts(folder: Path) -> dict[str, Path]:
    """The five parts of the lamp: four written by this suite's kernel, and the bought screw, a committed STEP
    file of the other kernel."""
    folder.mkdir(parents=True, exist_ok=True)
    found = {}
    for pn, size in SIZES.items():
        found[pn] = folder / f"{pn}.step"
        step.write_step(_box(size), NAMES[pn], found[pn])
    other = folder / f"{BOUGHT}.step"
    other.write_bytes((FIXTURE / "parts" / OTHER_PART).read_bytes())
    found[BOUGHT] = other
    return found


OTHER_PART = {"cadquery": "BD-0001.step", "build123d": "CQ-0001.step"}[SUITE]


def outputs(out: Path, model: str) -> dict[str, Any]:
    folder = out / "models" / model
    folder.mkdir(parents=True, exist_ok=True)
    return {
        "model": model,
        "productStep": str(folder / "product.step"),
        "sceneStep": str(folder / "scene.step"),
        "productGlb": str(folder / "product.glb"),
        "sceneGlb": str(folder / "scene.glb"),
    }


def run(
    base: Path, trees: list[dict[str, Any]], entries: list[dict[str, Any]], names: list[str]
) -> tuple[Path, Result]:
    """One assemble request in a provider of its own, with the outputs of each model in ``names``."""
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True, exist_ok=True)
    with provider(project, scratch) as host:
        result = host.assemble(out, trees, entries, [outputs(out, name) for name in names])
    return out, result


def entry(entries: list[dict[str, Any]], pn: str) -> dict[str, Any]:
    return next(each for each in entries if each["pn"] == pn)


def lamp_request(base: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    return [LAMP], geometry(lamp_parts(base / "parts"), base / "parts")


def test_a_tree_of_parts_from_both_kernels_assembles_on_one_provider(tmp_path: Path) -> None:
    trees, entries = lamp_request(tmp_path)

    out, result = run(tmp_path, trees, entries, ["lamp"])

    assert result.result["coverage"]["status"] == "pass", result.result
    folder = out / "models" / "lamp"
    assert assembly_step.read_tree(folder / "product.step") == PRODUCT_TREE
    assert assembly_step.read_tree(folder / "scene.step") == SCENE_TREE
    assert sorted((each["role"], each["path"]) for each in result.result["artifacts"]) == sorted(
        [
            ("product-step", str(folder / "product.step")),
            ("scene-step", str(folder / "scene.step")),
            ("product-glb", str(folder / "product.glb")),
            ("scene-glb", str(folder / "scene.glb")),
        ]
    )
    assert result.result["output"]["models"][0]["model"] == "lamp"
    assert [each["path"] for each in result.result["output"]["models"][0]["files"]] == [
        str(folder / name) for name in ("product.step", "scene.step", "product.glb", "scene.glb")
    ]


def test_the_product_file_leaves_out_the_context_part_and_the_tool_and_the_scene_holds_them(
    tmp_path: Path,
) -> None:
    trees, entries = lamp_request(tmp_path)

    out, _ = run(tmp_path, trees, entries, ["lamp"])
    folder = out / "models" / "lamp"
    product, scene = (assembly_step.read_tree(folder / f"{name}.step") for name in ("product", "scene"))

    def occurrences(tree: dict[str, Any]) -> list[str]:
        return [
            name
            for child in tree["children"]
            for name in (occurrences(child) if "children" in child else [child["name"]])
        ]

    assert occurrences(product) == ["LMP-0001@arm", "LMP-0002@screw", "LMP-0005@spare"]
    assert occurrences(scene) == [
        "LMP-0001@arm",
        "LMP-0002@screw",
        "LMP-0005@spare",
        "LMP-0003@desk",
        "LMP-0004@jig",
    ]


def test_the_glb_files_hold_the_same_occurrences_as_the_step_files(tmp_path: Path) -> None:
    trees, entries = lamp_request(tmp_path)

    out, _ = run(tmp_path, trees, entries, ["lamp"])
    folder = out / "models" / "lamp"

    def occurrences(name: str) -> dict[str, bool]:
        document, binary = glb.unpack((folder / name).read_bytes())
        glb.check_nodes(document, len(binary))
        return {
            each["name"]: each["extras"]["benchhand"]["hidden"]
            for each in document["nodes"]
            if each.get("extras", {}).get("benchhand", {}).get("kind") == "occurrence"
        }

    assert occurrences("product.glb") == {
        "LMP-0001@arm": False,
        "LMP-0002@screw": False,
        "LMP-0005@spare": True,
    }
    assert occurrences("scene.glb") == {
        "LMP-0001@arm": False,
        "LMP-0002@screw": False,
        "LMP-0005@spare": True,
        "LMP-0003@desk": False,
        "LMP-0004@jig": True,
    }
    document, _ = glb.unpack((folder / "product.glb").read_bytes())
    arm = next(each for each in document["nodes"] if each.get("name") == "LMP-0001@arm")
    assert arm["matrix"] == [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.01, 0.0, 0.0, 1.0]


def test_a_part_placed_twice_is_one_definition_and_one_mesh(tmp_path: Path) -> None:
    parts = lamp_parts(tmp_path / "parts")
    twice = node("product", "twice", [leaf("one", MADE), leaf("two", MADE, MOVED)])
    tree = {"model": "twice", "product": twice, "scene": twice}

    out, result = run(tmp_path, [tree], geometry({MADE: parts[MADE]}, tmp_path / "parts"), ["twice"])

    assert result.result["coverage"]["status"] == "pass", result.result
    read = assembly_step.read_tree(out / "models" / "twice" / "product.step")
    assert [(each["name"], each["definition"]) for each in read["children"]] == [
        ("LMP-0001@one", NAMES[MADE]),
        ("LMP-0001@two", NAMES[MADE]),
    ]
    document, _ = glb.unpack((out / "models" / "twice" / "product.glb").read_bytes())
    assert len(document["meshes"]) == 1


def test_a_single_part_gets_its_own_product_file_and_scene_file(tmp_path: Path) -> None:
    parts = lamp_parts(tmp_path / "parts")
    body = node("product", MADE, [node("group-made", "[Made]", [leaf(MADE.lower(), MADE)])])
    tree = {"model": MADE, "product": body, "scene": body}

    out, result = run(tmp_path, [tree], geometry({MADE: parts[MADE]}, tmp_path / "parts"), [MADE])

    assert result.result["coverage"]["status"] == "pass", result.result
    read = assembly_step.read_tree(out / "models" / MADE / "scene.step")
    assert read == group(MADE, [group("[Made]", [placed(MADE, MADE)])])


def test_two_runs_of_one_request_give_byte_identical_product_and_scene_files(tmp_path: Path) -> None:
    trees, entries = lamp_request(tmp_path)

    first, _ = run(tmp_path / "first", trees, entries, ["lamp"])
    second, _ = run(tmp_path / "second", trees, entries, ["lamp"])

    for name in ("product.step", "scene.step", "product.glb", "scene.glb"):
        assert (first / "models" / "lamp" / name).read_bytes() == (
            second / "models" / "lamp" / name
        ).read_bytes()


def test_a_geometry_file_whose_sha256_differs_fails_the_request(tmp_path: Path) -> None:
    trees, entries = lamp_request(tmp_path)
    entry(entries, BOUGHT)["step"]["sha256"] = "0" * 64

    out, result = run(tmp_path, trees, entries, ["lamp"])

    coverage = result.result["coverage"]
    assert coverage["status"] == "fail"
    assert coverage["reason"].startswith("kernel.geometry_mismatch: the STEP of LMP-0002 hashes to ")
    assert result.result["artifacts"] == []
    assert not (out / "models" / "lamp" / "product.step").exists()


def test_a_geometry_file_replaced_after_its_hash_is_not_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trees, entries = lamp_request(tmp_path)
    request = {"trees": trees, "geometry": entries, "outputs": [outputs(tmp_path / "out", "lamp")]}
    file = tmp_path / "request.json"
    file.write_text(json.dumps(request), encoding="utf-8")
    original = inputs._digest  # noqa: SLF001
    swapped: list[str] = []

    def digest_then_replace(data: bytes) -> str:
        found = original(data)
        target = Path(entry(entries, MADE)["step"]["path"])
        if not swapped and target.read_bytes() == data:
            swapped.append(found)
            step.write_step(
                _box((99, 99, 99)), "LMP-0001 Replaced", target
            )  # an editor saves just after the check
        return found

    monkeypatch.setattr(inputs, "_digest", digest_then_replace)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "scratch").mkdir()

    done = assemble.assemble_models({"file": str(file), "result": str(tmp_path / "result.json")})
    monkeypatch.undo()

    assert done["ok"], done
    assert swapped == [entry(entries, MADE)["step"]["sha256"]]
    assert (
        Path(entries[0]["step"]["path"]).read_bytes() != (tmp_path / "steps" / "LMP-0001.step").read_bytes()
    )
    read = assembly_step.read_tree(Path(request["outputs"][0]["productStep"]))
    arm = read["children"][0]["children"][0]["children"][0]
    assert (arm["name"], arm["definition"]) == ("LMP-0001@arm", "LMP-0001 Arm A")


def _fifo(path: Path) -> None:
    os.mkfifo(path)


def _sparse(path: Path) -> None:
    with path.open("wb") as stream:
        stream.truncate(inputs.MAX_BYTES + 1)


def _directory(path: Path) -> None:
    path.mkdir()


def _absent(path: Path) -> None:
    del path


@pytest.mark.parametrize(
    ("make", "code", "status"),
    [
        (_fifo, "kernel.input_unreadable", "fail"),
        (_directory, "kernel.input_unreadable", "fail"),
        (_sparse, "kernel.input_too_large", "fail"),
        (_absent, "kernel.input_missing", "unknown"),
    ],
)
def test_a_non_regular_or_oversized_geometry_input_gives_its_named_finding(
    tmp_path: Path, make: Any, code: str, status: str
) -> None:
    trees, entries = lamp_request(tmp_path)
    broken = tmp_path / "broken.step"
    make(broken)
    entry(entries, EXISTING)["step"]["path"] = str(broken)

    out, result = run(tmp_path, trees, entries, ["lamp"])

    coverage = result.result["coverage"]
    assert (coverage["status"], coverage["reason"].split(":")[0]) == (status, code)
    assert "LMP-0003" in coverage["reason"]
    assert not (out / "models" / "lamp" / "scene.step").exists()


def test_a_glb_node_that_points_at_a_missing_mesh_fails_the_request(tmp_path: Path) -> None:
    trees, entries = lamp_request(tmp_path)
    document, binary = glb.unpack(Path(entry(entries, MADE)["glb"]["path"]).read_bytes())
    document["nodes"][0]["mesh"] = 7
    broken = tmp_path / "broken.glb"
    broken.write_bytes(glb.pack(document, binary))
    entry(entries, MADE)["glb"] = {
        "path": str(broken),
        "sha256": hashlib.sha256(broken.read_bytes()).hexdigest(),
    }

    _, result = run(tmp_path, trees, entries, ["lamp"])

    coverage = result.result["coverage"]
    assert coverage["status"] == "fail"
    assert coverage["reason"] == "kernel.glb_invalid: node 0 (faces) names mesh 7, which doesn't exist"


def test_a_leaf_with_no_geometry_is_refused_by_part_number(tmp_path: Path) -> None:
    trees, entries = lamp_request(tmp_path)

    _, result = run(tmp_path, trees, [each for each in entries if each["pn"] != KIT], ["lamp"])

    assert (
        result.result["coverage"]["reason"]
        == "kernel.tree_refused: no geometry for LMP-0005, which a leaf names"
    )


def test_a_leaf_with_no_role_is_refused_by_occurrence(tmp_path: Path) -> None:
    trees, entries = lamp_request(tmp_path)
    bare = json.loads(json.dumps(trees))
    del bare[0]["product"]["children"][0]["children"][0]["children"][0]["role"]

    _, result = run(tmp_path, bare, entries, ["lamp"])

    reason = result.result["coverage"]["reason"]
    assert reason == "kernel.tree_refused: the leaves arm have no role, which the viewer reads from the GLB"


def test_each_occurrence_node_of_the_scene_glb_marks_its_role_and_hidden_flag(tmp_path: Path) -> None:
    trees, entries = lamp_request(tmp_path)

    out, result = run(tmp_path, trees, entries, ["lamp"])

    assert result.result["coverage"]["status"] == "pass", result.result
    document, _ = glb.unpack((out / "models" / "lamp" / "scene.glb").read_bytes())
    marks = [
        each["extras"]["benchhand"]
        for each in document["nodes"]
        if each.get("extras", {}).get("benchhand", {}).get("kind") == "occurrence"
    ]
    assert sorted((each["occurrence"], each["role"], each["hidden"]) for each in marks) == [
        ("arm", "make", False),
        ("desk", "existing", False),
        ("jig", "tooling", True),
        ("screw", "buy", False),
        ("spare", "make", True),
    ]


def test_a_placement_that_scales_is_refused(tmp_path: Path) -> None:
    trees, entries = lamp_request(tmp_path)
    squashed = json.loads(json.dumps(trees))
    squashed[0]["product"]["children"][0]["children"][0]["children"][0]["placement"][0] = 2.0

    _, result = run(tmp_path, squashed, entries, ["lamp"])

    reason = result.result["coverage"]["reason"]
    assert (
        reason == "kernel.tree_refused: the placement of LMP-0001@arm isn't a rotation: it scales or shears"
    )


def test_the_mixed_kernel_fixture_matches_its_expected_tree(tmp_path: Path) -> None:
    """The committed product file of FR-073, with one part from each kernel, reads back as its ``expected.json``:
    the hierarchy, the product names and the placements. Spec 015's compatibility suite reads the same file in
    FreeCAD. With ``BENCHHAND_WRITE_FIXTURE=1`` the build123d suite writes the file again from the committed
    parts, and the check then runs on what it wrote."""
    expected = json.loads((FIXTURE / "expected.json").read_text(encoding="utf-8"))
    if os.environ.get("BENCHHAND_WRITE_FIXTURE") == "1" and SUITE == "build123d":
        entries = geometry({pn: FIXTURE / "parts" / f"{pn}.step" for pn in ("BD-0001", "CQ-0001")}, tmp_path)
        out, result = run(tmp_path, [expected["request"]], entries, [expected["request"]["model"]])
        assert result.result["coverage"]["status"] == "pass", result.result
        (FIXTURE / "product.step").write_bytes(
            (out / "models" / expected["request"]["model"] / "product.step").read_bytes()
        )

    assert assembly_step.read_tree(FIXTURE / "product.step") == expected["tree"]
    assert expected["kernels"] == {"BD-0001": "build123d", "CQ-0001": "cadquery"}


def test_an_empty_product_root_beside_a_scene_with_geometry_gives_a_glb_with_no_buffer(
    tmp_path: Path,
) -> None:
    """The contract asks for geometry across the request, not a leaf under each root, so a product tree can be empty.
    Its GLB holds groups alone, and glTF 2.0 allows no buffer of zero bytes: it declares none, and has no binary
    chunk."""
    parts = lamp_parts(tmp_path / "parts")
    tree = {
        "model": "bare",
        "product": node("product", "bare", []),
        "scene": node("scene", "bare", [node("group-tooling", "[Tooling]", [leaf("jig", TOOL)])]),
    }

    out, result = run(tmp_path, [tree], geometry({TOOL: parts[TOOL]}, tmp_path / "parts"), ["bare"])

    assert result.result["coverage"]["status"] == "pass", result.result
    data = (out / "models" / "bare" / "product.glb").read_bytes()
    document, binary = glb.unpack(data)
    assert binary == b""
    assert not {"buffers", "bufferViews", "accessors", "meshes"} & set(document)
    assert len(data) == glb.HEADER.size + glb.CHUNK.size + glb.CHUNK.unpack_from(data, glb.HEADER.size)[0]
    glb.check_nodes(document, 0)
    scene, scene_binary = glb.unpack((out / "models" / "bare" / "scene.glb").read_bytes())
    assert scene["buffers"] == [{"byteLength": len(scene_binary)}]


def test_an_accessor_that_overruns_its_own_buffer_view_is_refused(tmp_path: Path) -> None:
    """The accessor's three points need 36 bytes, its view declares 24 and the binary chunk holds 36: inside the
    chunk, past its view."""
    trees, entries = lamp_request(tmp_path)
    document, binary = glb.unpack(Path(entry(entries, MADE)["glb"]["path"]).read_bytes())
    document["bufferViews"][0]["byteLength"] = 24
    short = tmp_path / "short.glb"
    short.write_bytes(glb.pack(document, binary))
    entry(entries, MADE)["glb"] = {
        "path": str(short),
        "sha256": hashlib.sha256(short.read_bytes()).hexdigest(),
    }

    out, result = run(tmp_path, trees, entries, ["lamp"])

    coverage = result.result["coverage"]
    assert (coverage["status"], coverage["reason"]) == (
        "fail",
        "kernel.glb_invalid: mesh 0 primitive 0: accessor 0 runs past its buffer view",
    )
    assert not (out / "models" / "lamp" / "product.glb").exists()


def test_two_thousand_models_assemble_and_answer_every_file_with_its_sha256(tmp_path: Path) -> None:
    """The contract allows 8,000 models. The worker's answer is bounded to half a frame, and 2,000 models' paths and
    hashes alone are over it: the hashes come back in a file of the request's own scratch folder instead."""
    parts = lamp_parts(tmp_path / "parts")
    names = [f"m-{index:04d}" for index in range(2000)]
    body = node("product", "one", [leaf("arm", MADE)])
    trees = [{"model": name, "product": body, "scene": body} for name in names]

    out, result = run(tmp_path, trees, geometry({MADE: parts[MADE]}, tmp_path / "parts"), names)

    assert result.result["coverage"]["status"] == "pass", result.result["coverage"]
    models = result.result["output"]["models"]
    assert [each["model"] for each in models] == names
    for model in models:
        folder = out / "models" / model["model"]
        assert [(each["path"], each["sha256"]) for each in model["files"]] == [
            (str(folder / name), hashlib.sha256((folder / name).read_bytes()).hexdigest())
            for name in ("product.step", "scene.step", "product.glb", "scene.glb")
        ]
    assert len(result.result["artifacts"]) == 4 * len(names)
    assert not (out / "scratch").exists()


def test_nothing_refers_to_the_presentation_entities_that_canonical_reorders(tmp_path: Path) -> None:
    """``assembly_step.canonical`` gives the bodies of the presentation entities each other's ids. That keeps the
    file's meaning only if no entity refers to one of those ids, which this checks in the scene file, whose hidden
    kit and tooling give it several."""
    trees, entries = lamp_request(tmp_path)
    out, _ = run(tmp_path, trees, entries, ["lamp"])
    data = (out / "models" / "lamp" / "scene.step").read_bytes()

    swapped = {match.group(1) for match in assembly_step.PRESENTATION.finditer(data)}
    referred = {match.group(0) for match in re.finditer(rb"#\d+(?!\d)(?! =)", data)}

    assert len(swapped) >= 2
    assert swapped.isdisjoint(referred)


# ---- bhn-excga (PR #1171 final review): another writer at the request's destinations ---------------------------


def test_a_file_already_at_a_destination_is_never_written_over(tmp_path: Path) -> None:
    """A file stands at the product GLB's destination before the request runs: the provider publishes each file
    new, so the request fails with kernel.assembly_failed, credits no artifact and leaves that file's bytes."""
    trees, entries = lamp_request(tmp_path)
    taken = tmp_path / "out" / "models" / "lamp" / "product.glb"
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"copied in first\n")

    _, result = run(tmp_path, trees, entries, ["lamp"])

    coverage = result.result["coverage"]
    assert coverage["status"] == "fail"
    assert coverage["reason"].startswith("kernel.assembly_failed: ")
    assert result.result["artifacts"] == []
    assert taken.read_bytes() == b"copied in first\n"


def _in_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, Any], dict[str, Any]]:
    """The lamp's request run by the worker's work function in this process, and the worker's result file read."""
    trees, entries = lamp_request(tmp_path)
    request = {"trees": trees, "geometry": entries, "outputs": [outputs(tmp_path / "out", "lamp")]}
    file = tmp_path / "request.json"
    file.write_text(json.dumps(request), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    done = assemble.assemble_models({"file": str(file), "result": str(tmp_path / "result.json")})
    monkeypatch.undo()
    assert done["ok"], done
    (model,) = json.loads((tmp_path / "result.json").read_bytes())["models"]
    return request["outputs"][0], model


def test_the_step_sha256_is_of_the_bytes_read_back_even_when_its_file_is_replaced_after_the_read_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each file the read-back opens is replaced just after it read back as its tree: each STEP's sha256 is still
    the digest of the bytes read back, and those bytes are what stands at its destination."""
    original = assembly_step.read_tree
    read_back: list[str] = []

    def read_then_replace(path: Path) -> dict[str, Any]:
        tree = original(path)
        read_back.append(hashlib.sha256(path.read_bytes()).hexdigest())
        path.write_bytes(b"another writer's bytes\n")
        return tree

    monkeypatch.setattr(assembly_step, "read_tree", read_then_replace)

    asked, model = _in_process(tmp_path, monkeypatch)

    assert model["sha256"][:2] == read_back
    for key, sha256 in zip(("productStep", "sceneStep"), read_back, strict=True):
        assert hashlib.sha256(Path(asked[key]).read_bytes()).hexdigest() == sha256


def test_the_glb_sha256_is_of_the_bytes_the_generator_made(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The product GLB's destination is written over by another process while the scene GLB is made: its sha256 is
    still the digest of the bytes the generator gave, as the scene GLB's is, so the host's verified copy of the
    other bytes never matches it."""
    original = assembly_glb.assemble_glb
    made: list[str] = []
    asked: dict[str, Any] = {}

    def made_then_overwrite(root: Any, parts: Any, joints: Any = ()) -> bytes:
        data = original(root, parts, joints)
        made.append(hashlib.sha256(data).hexdigest())
        if len(made) == 2:
            Path(asked["productGlb"]).write_bytes(b"another writer's bytes\n")
        return data

    monkeypatch.setattr(assembly_glb, "assemble_glb", made_then_overwrite)
    asked.update(outputs(tmp_path / "out", "lamp"))

    _, model = _in_process(tmp_path, monkeypatch)

    assert model["sha256"][2:] == made
