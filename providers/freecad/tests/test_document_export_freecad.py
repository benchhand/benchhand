# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``cad-app/document-export`` under the real FreeCAD 1.1.4 (design-v8.7 §22, M4.17 and M4.18a; O26).

A host without FreeCAD 1.1.4 skips it, as CI's runners do: it needs the ``freecadcmd`` that ``FREECADCMD`` names or
``PATH`` finds, such as the managed install. It builds the provider's ``freecad`` environment with spec 015's real
build, from wheels of the workspace, and runs the conformance kit's ``initialize`` and ``call`` cases against the
shipped manifest's provider under that FreeCAD: a one-part scene, a 10 mm cube STEP that FreeCAD itself writes. The
provider starts with the shipped manifest's command as it is, and the host's hand-off of the environment, the variable
``BENCHHAND_FREECAD_ENVIRONMENT``, which that command reads to import from the environment's ``site/`` and to pass the
folder to ``main``. It is marked ``wheel``, as the other tests that build wheels are.

``test_the_host_builds_the_shipped_lock_and_exports_a_read_back_document`` starts the provider the way the server does:
spec 010's real ``ProviderHost`` over the shipped manifest and its shipped lock, which builds the environment from the
lock with the source checkout's workspace wheels and hands it over in ``BENCHHAND_FREECAD_ENVIRONMENT``. It is the
document export and read-back case of the qualification workflow (``freecad-qualification.yml``). Its locator selects
this FreeCAD as ``supported``, since the case asks whether the hook passes under it: under the listed ``candidate``
status the host makes every verdict UNKNOWN, which the host's own tests cover.

The document builder's tests (M4.18a) export one scene of four parts, the STEPs of three of which the kernel provider
exported (``providers/kernel``'s conformance geometry and its mixed-kernel fixture) and one of two solids, with a
subassembly nested in another, one placed twice and one that nothing places. They read the saved document back, with
the hook's own readback and with a ``freecadcmd`` of their own for the STEPs' volumes and solid counts, each solid's
shape type and volume, and each solid's world matrix as FreeCAD composes it through the links. They compare the tree
with the one the core expects (``benchhand_core.freecad.document_tree``, built from that count of solids and each
solid's pose in its STEP), and the world matrices with the instances of M3.3a's ``build_scene`` composed with those
poses. Copies with a shape removed, a nested Assembly shifted, a solid dropped, and a solid translated or rotated
inside its App::Part must differ from both. A second scene holds the longest Labels and a subassembly defined under
one that it is placed in.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import threading
import tomllib
import zipfile
from pathlib import Path
from typing import Any

import pytest
from benchhand_cad_app_freecad.hooks import document_export
from benchhand_cad_app_freecad.hooks.document import STAGED_KEY, document_path
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.provider.protocol_schema import (
    CadAppDocumentExportInput,
    CadAppDocumentExportOutput,
    HookParamsBase,
)
from benchhand_core.freecad.document_input import document_input
from benchhand_core.freecad.document_joints import frame_matrix
from benchhand_core.freecad.document_tree import (
    BOUND_BOX_TOLERANCE_MM,
    DocumentTreeError,
    bound_boxes_agree,
    expected_document_tree,
    frame_turns_agree,
    frames_agree,
    placements_agree,
    tree_differences,
)
from benchhand_core.freecad.environment import FreecadEnvironment, build_freecad_environment
from benchhand_core.freecad.workspace import checkout_wheels
from benchhand_core.kernel.document_stage import DocumentRequest, exported
from benchhand_core.kernel.scene import build_scene
from benchhand_core.project.checks.loaded import load_project
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.environments.freecad import FREECAD_ENVIRONMENT_VARIABLE
from benchhand_provider import Context
from benchhand_provider.conformance import load_manifest, run_conformance
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment
from benchhand_provider.context import Request
from freecad_stand_in import (
    WAIT,
    FoundFreeCAD,
    host_over,
    make_stand_in,
    private_state,  # noqa: F401 - an autouse fixture: the host's state and cache stay in the test's folder
)
from repo_support import CHECKOUT

REPO = CHECKOUT
BUILTIN = REPO / "packages/benchhand-core/src/benchhand_core/providers/builtin/freecad"
SHIPPED = BUILTIN / "benchhand-provider.toml"
METHOD = "cad-app/document-export"
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
VERSION = "FreeCAD 1.1.4"
UV = shutil.which("uv")


def real_freecadcmd() -> Path | None:
    """The FreeCAD 1.1.4 ``freecadcmd`` of this host, or None."""
    named = os.environ.get("FREECADCMD") or shutil.which("freecadcmd")
    if not named:
        return None
    try:
        printed = subprocess.run(
            [named, "--version"], capture_output=True, text=True, timeout=60, check=False
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(named).resolve() if printed.startswith(VERSION) else None


FREECADCMD = real_freecadcmd()
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.skipif(FREECADCMD is None, reason="needs FreeCAD 1.1.4's freecadcmd"),
    pytest.mark.skipif(UV is None, reason="needs uv"),
]


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """The built ``freecad`` environment and a 10 mm cube STEP."""
    assert FREECADCMD is not None and UV is not None
    root = tmp_path_factory.mktemp("freecad")
    builder = EnvironmentBuilder(UV, root / "cache")
    sha256 = tomllib.loads(SHIPPED.read_text())["environment"]["lock"]["sha256"]
    lock = (BUILTIN / "requirements.lock").read_bytes()
    wheels = checkout_wheels(builder, lock, sha256, cancel=threading.Event(), checkout=REPO)
    environment = FreecadEnvironment("freecad", FREECADCMD, "1.1.4", lock, sha256, workspace_wheels=wheels)
    path = build_freecad_environment(builder, environment).path
    step = root / "cube.step"
    script = root / "cube.py"
    script.write_text(f"import Part\nPart.makeBox(10, 10, 10).exportStep({str(step)!r})\n")
    subprocess.run([FREECADCMD, str(script)], check=True, capture_output=True, cwd=root, timeout=120)
    return path, step


def group(label: str, *, visibility: bool = True) -> dict[str, Any]:
    """A group at the document's root, as the readback reports it (M4.20)."""
    return {
        "label": label,
        "typeId": "App::DocumentObjectGroup",
        "parent": None,
        "properties": {"Visibility": visibility},
    }


def scene(step: Path) -> dict[str, Any]:
    return {
        "project": "cube",
        "version": {"name": "0.1.0", "commit": "0" * 40},
        "parts": [{"pn": "CUB-0001", "title": "Cube", "supply": "make", "step": str(step)}],
        "subassemblies": [],
        "occurrences": [
            {
                "id": "cube",
                "pn": "CUB-0001",
                "at": [0, 0, 0],
                "rot": {"axis": [0, 0, 1], "deg": 0},
                "role": "product",
            }
        ],
        "joints": [],
    }


@pytest.fixture(autouse=True)
def handed_over(built: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """What the host sets for the provider: the built environment's folder in ``BENCHHAND_FREECAD_ENVIRONMENT``,
    which ``provider_environment`` passes on."""
    monkeypatch.setenv(FREECAD_ENVIRONMENT_VARIABLE, str(built[0]))


def command() -> list[str]:
    """The shipped manifest's command under the real FreeCAD, as the host starts it."""
    return [str(FREECADCMD), *tomllib.loads(SHIPPED.read_text())["command"][1:]]


def test_the_kit_passes_against_the_shipped_manifest_under_freecad_1_1_4(built: tuple[Path, Path]) -> None:
    """``call`` puts the one-part scene twice: each reply is a result whose output matches
    ``CadAppDocumentExportOutput`` and what ``expect`` says, and that lists only what the hook wrote."""
    _, step = built
    expected = {
        "coverage": "pass",
        "artifacts": [
            {"path": "${outDir}/cad/cube.FCStd", "role": "document", "mediaType": "application/zip"}
        ],
        "output": {"label": "cube"},
    }
    inputs = {METHOD: {"call": scene(step), "expect": expected}}
    report = run_conformance(
        command(),
        manifest=load_manifest(SHIPPED),
        inputs=inputs,
        pass_env=[FREECAD_ENVIRONMENT_VARIABLE],
        only=["initialize", "call"],
    )

    assert {result.name: result.status for result in report.results} == {"initialize": "pass", "call": "pass"}


def test_a_one_part_scene_gives_a_document_and_a_read_back_tree_with_one_app_part(
    built: tuple[Path, Path], tmp_path: Path
) -> None:
    _, step = built
    kit = Kit(
        command=command(),
        scratch=(tmp_path / "kit").resolve(),
        env=provider_environment([FREECAD_ENVIRONMENT_VARIABLE]),
        manifest=load_manifest(SHIPPED),
        inputs={METHOD: {"call": scene(step)}},
    )
    kit.scratch.mkdir()
    with kit.ready() as (session, _):
        params = kit.hook_params(session, METHOD)
        result = kit.checked_call(session, METHOD, params).message["result"]
        document = Path(params["outDir"]) / "cad" / "cube.FCStd"
        with zipfile.ZipFile(document) as archive:
            names = archive.namelist()
        published = hashlib.sha256(document.read_bytes()).hexdigest()

    assert result["coverage"] == {"status": "pass"}
    assert result["output"].pop("sha256") == result["artifacts"][0]["sha256"] == published
    assert result["nondeterministic"] is True
    assert [(each["path"], each["role"]) for each in result["artifacts"]] == [(str(document), "document")]
    assert "Document.xml" in names
    solid = next(each for each in result["output"]["objects"] if each["label"] == "CUB-0001 solid")
    assert solid["properties"].pop("BoundBox") == pytest.approx([0, 0, 0, 10, 10, 10], abs=1e-6)
    assert result["output"] == {
        "label": "cube",
        "meta": {
            "version": "0.1.0",
            "versionCommit": "0" * 40,
            "status": "DRAFT",
            "createdBy": "benchhand",
            "comment": "DRAFT, NOT APPROVED",
        },
        "objects": [
            {
                "label": "Assembly",
                "typeId": "Assembly::AssemblyObject",
                "parent": None,
                "properties": {"Visibility": True, "Placement": IDENTITY},
            },
            group("Buy"),
            {
                "label": "CUB-0001 Cube",
                "typeId": "App::Part",
                "parent": "Make",
                "properties": {"Visibility": False, "Placement": IDENTITY},
            },
            {
                "label": "CUB-0001 solid",
                "typeId": "Part::Feature",
                "parent": "CUB-0001 Cube",
                "properties": {"Visibility": True, "Placement": IDENTITY, "ShapeType": "Solid"},
            },
            group("Construction", visibility=False),
            group("Existing"),
            {
                "label": "Grounded cube",
                "typeId": "App::FeaturePython",
                "parent": "Joints",
                "properties": {"Visibility": True, "ObjectToGround": "cube"},
            },
            {
                "label": "Joints",
                "typeId": "Assembly::JointGroup",
                "parent": "Assembly",
                "properties": {"Visibility": True},
            },
            group("Make"),
            {
                "label": "cube",
                "typeId": "App::Link",
                "parent": "Assembly",
                "properties": {
                    "Visibility": True,
                    "LinkedObject": "CUB-0001 Cube",
                    "Placement": IDENTITY,
                },
            },
        ],
    }


def test_a_project_named_with_a_colon_keeps_its_name_as_the_label_and_the_file_stem(
    built: tuple[Path, Path], tmp_path: Path
) -> None:
    """``lamp:rev-b`` is a valid project basename (``store/location``): design §22 uses it verbatim for both."""
    _, step = built
    kit = Kit(
        command=command(),
        scratch=(tmp_path / "kit").resolve(),
        env=provider_environment([FREECAD_ENVIRONMENT_VARIABLE]),
        manifest=load_manifest(SHIPPED),
        inputs={METHOD: {"call": scene(step) | {"project": "lamp:rev-b"}}},
    )
    kit.scratch.mkdir()
    with kit.ready() as (session, _):
        params = kit.hook_params(session, METHOD)
        result = kit.checked_call(session, METHOD, params).message["result"]
        document = Path(params["outDir"]) / "cad" / "lamp:rev-b.FCStd"

    assert result["coverage"] == {"status": "pass"}
    assert [each["path"] for each in result["artifacts"]] == [str(document)]
    assert result["output"]["label"] == "lamp:rev-b"
    assert document.is_file()


def test_the_host_builds_the_shipped_lock_and_exports_a_read_back_document(
    built: tuple[Path, Path], tmp_path: Path
) -> None:
    """The shipped manifest and lock through the real host: the call passes, the host verified the one document it
    lists, and the read-back tree holds the part as an ``App::Part`` with its solid."""
    assert FREECADCMD is not None and UV is not None
    _, step = built
    stand_in = make_stand_in(tmp_path / "unused")  # host_over's default locator; this test gives its own
    world = host_over(
        tmp_path / "world",
        stand_in,
        manifest=SHIPPED,
        name="freecad",
        freecad=FoundFreeCAD(FREECADCMD),
        builder=EnvironmentBuilder(UV, tmp_path / "cache"),
    )
    try:
        out_dir = world.out_dir()
        lease = world.lease("freecad")
        outcome = lease.call(METHOD, world.params(out_dir, **scene(step))).result(WAIT * 10)
    finally:
        world.host.close()

    assert outcome.failure is None, outcome.reason
    assert outcome.coverage == "pass", outcome.reason
    assert [(each.name, each.role) for each in outcome.artifacts] == [("cad/cube.FCStd", "document")]
    with zipfile.ZipFile(io.BytesIO(outcome.artifacts[0].data)) as archive:
        assert "Document.xml" in archive.namelist()
    assert outcome.result is not None
    objects = [
        (each["label"], each["typeId"], each["parent"]) for each in outcome.result["output"]["objects"]
    ]
    assert objects == [
        ("Assembly", "Assembly::AssemblyObject", None),
        ("Buy", "App::DocumentObjectGroup", None),
        ("CUB-0001 Cube", "App::Part", "Make"),
        ("CUB-0001 solid", "Part::Feature", "CUB-0001 Cube"),
        ("Construction", "App::DocumentObjectGroup", None),
        ("Existing", "App::DocumentObjectGroup", None),
        ("Grounded cube", "App::FeaturePython", "Joints"),
        ("Joints", "Assembly::JointGroup", "Assembly"),
        ("Make", "App::DocumentObjectGroup", None),
        ("cube", "App::Link", "Assembly"),
    ]


# ---- the document builder (M4.18a) -------------------------------------------------------------------------------

KERNEL_STEPS = {
    "BOX-0001": REPO / "providers/kernel/conformance/geometry/box.step",
    "HOL-0001": REPO / "providers/kernel/conformance/geometry/holed.step",
    "BD-0001": REPO / "providers/kernel/tests/fixtures/mixed-kernel-ap242/parts/BD-0001.step",
}
"""STEPs that the kernel provider exported: a box, a plate with a hole and a part of the mixed-kernel fixture."""
COMMIT = "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2"
HALF_ROOT = math.sqrt(0.5)
TWIN = "TWN-0001"
OUTER, INNER = "o" * 64, "i" * 64
"""Subassembly ids of the longest length, which make Labels of 265 characters with titles of 200."""


@pytest.fixture(scope="module")
def twin_step(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A STEP of two separate 10 mm cubes, 20 mm apart, as FreeCAD writes it: one part with two solids."""
    assert FREECADCMD is not None
    root = tmp_path_factory.mktemp("twin")
    step, script = root / "twin.step", root / "twin.py"
    script.write_text(
        "import FreeCAD, Part\n"
        "one = Part.makeBox(10, 10, 10)\n"
        "two = Part.makeBox(10, 10, 10, FreeCAD.Vector(20, 0, 0))\n"
        f"Part.makeCompound([one, two]).exportStep({str(step)!r})\n"
    )
    subprocess.run([FREECADCMD, str(script)], check=True, capture_output=True, cwd=root, timeout=120)
    return step


def occurrence(id_: str, at: list[float], axis: list[float], deg: float, **fields: Any) -> dict[str, Any]:
    return {"id": id_, "at": at, "rot": {"axis": axis, "deg": deg}, "role": "product"} | fields


def lamp_scene(twin: Path) -> dict[str, Any]:
    """Four parts, one of two solids; an Arm subassembly placed twice with an Elbow placed in it and a Rail that
    nothing places, nested in it; and two parts at the top."""
    return {
        "project": "lamp-fdm",
        "version": {"name": "0.1.0", "commit": COMMIT},
        "parts": [
            {
                "pn": "BOX-0001",
                "title": "Base box",
                "supply": "make",
                "material": {"name": "PETG", "density_g_cm3": 1.27},
                "step": str(KERNEL_STEPS["BOX-0001"]),
            },
            {
                "pn": "HOL-0001",
                "title": "Holed plate",
                "supply": "buy",
                "step": str(KERNEL_STEPS["HOL-0001"]),
            },
            {
                "pn": "BD-0001",
                "title": "Pin",
                "supply": "make",
                "material": {"name": "Steel", "density_g_cm3": 7.85},
                "step": str(KERNEL_STEPS["BD-0001"]),
            },
            {
                "pn": TWIN,
                "title": "Twin cubes",
                "supply": "make",
                "material": {"name": "PLA", "density_g_cm3": 1.24},
                "step": str(twin),
            },
        ],
        "subassemblies": [
            {"id": "arm_sub", "title": "Arm"},
            {"id": "elbow_sub", "title": "Elbow", "parent": "arm_sub"},
            {"id": "rail_sub", "title": "Rail", "parent": "arm_sub"},
        ],
        "occurrences": [
            occurrence("base", [0, 0, 0], [0, 0, 1], 0, pn="BOX-0001"),
            occurrence("arm", [160, -11.005, 40], [1, 0, 0], 90, sub="arm_sub"),
            occurrence("arm2", [0, 100, 0], [0, 0, 1], 30, sub="arm_sub"),
            occurrence("plate", [1, 2, 3], [0, 0, 1], 0, pn="HOL-0001", parent="arm_sub"),
            occurrence("elbow", [10, 0, 0], [0, 2, 0], 45, sub="elbow_sub", parent="arm_sub"),
            occurrence("pin", [0, 0, 5], [0, 0, 1], 0, pn="BD-0001", parent="elbow_sub"),
            occurrence("rail", [0, 5, 0], [1, 1, 0], 20, pn="HOL-0001", parent="rail_sub"),
            occurrence("twin", [5, 6, 7], [1, 1, 0], 30, pn=TWIN),
        ],
        "joints": [],
    }


def edge_scene() -> dict[str, Any]:
    """The two cases that a Label or an expansion could get wrong: ``a`` defined under ``b``, placed at the top, with
    ``b`` placed inside it; and a subassembly of the longest Label, placed, with another of it nested in it."""
    return {
        "project": "edge",
        "version": {"name": "0.1.0", "commit": COMMIT},
        "parts": [
            {"pn": "BOX-0001", "title": "Base box", "supply": "make", "step": str(KERNEL_STEPS["BOX-0001"])}
        ],
        "subassemblies": [
            {"id": "a", "title": "A", "parent": "b"},
            {"id": "b", "title": "B"},
            {"id": OUTER, "title": "T" * 200},
            {"id": INNER, "title": "U" * 200, "parent": OUTER},
        ],
        "occurrences": [
            occurrence("top-a", [1, 0, 0], [0, 0, 1], 0, sub="a"),
            occurrence("in-a", [0, 2, 0], [0, 0, 1], 90, sub="b", parent="a"),
            occurrence("pin", [0, 0, 3], [0, 0, 1], 0, pn="BOX-0001", parent="b"),
            occurrence("hold", [5, 5, 5], [1, 0, 0], 45, sub=OUTER),
            occurrence("inside", [0, 0, 1], [0, 0, 1], 0, pn="BOX-0001", parent=INNER),
        ],
        "joints": [],
    }


def export(tmp_path: Path, input_: dict[str, Any]) -> tuple[dict[str, Any], Path]:
    """The hook's result for ``input_`` and a copy of the document it saved."""
    kit = Kit(
        command=command(),
        scratch=(tmp_path / "kit").resolve(),
        env=provider_environment([FREECAD_ENVIRONMENT_VARIABLE]),
        manifest=load_manifest(SHIPPED),
        inputs={METHOD: {"call": input_}},
    )
    kit.scratch.mkdir(parents=True)
    with kit.ready() as (session, _):
        params = kit.hook_params(session, METHOD)
        result = kit.checked_call(session, METHOD, params).message["result"]
        copy = (
            tmp_path / f"{input_['project']}.FCStd"
        )  # FreeCAD labels an opened document with its file's stem
        shutil.copy(Path(params["outDir"]) / "cad" / copy.name, copy)
    return result, copy


MEASURE = """\
import json
import os
import sys

sys.path.insert(0, {site!r})
import FreeCAD
import Part
from benchhand_cad_app_freecad.hooks.document_readback_job import read_document


def by_label(document, label):
    return next(each for each in document.Objects if each.Label == label)


def world(document):
    '''Each solid's matrix, by its instance path and its Label, as FreeCAD composes it through the links and the
    Assemblies: the path is the Labels of the links on the way, and the matrix is FreeCAD's own getSubObject's.'''
    root = by_label(document, "Assembly")
    found = {{}}
    stack = [(root, "", "")]
    while stack:
        holder, subname, prefix = stack.pop()
        for child in holder.Group:
            below = subname + child.Name + "."
            if child.TypeId == "App::Link":
                stack.append((child.LinkedObject, below, prefix + "/" + child.Label if prefix else child.Label))
            elif child.TypeId == "Assembly::AssemblyObject":
                stack.append((child, below, prefix))
            elif child.TypeId == "Part::Feature":
                found[prefix + "|" + child.Label] = list(root.getSubObject(below, 2)[1].A)
    return found


def bounds(shape):
    '''The box of the shape's geometry alone: no triangulation, no shape tolerance.'''
    box = shape.optimalBoundingBox(False, False)
    return [box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax]


def plain_bounds(shape):
    '''What Shape.BoundBox says: it follows the nodes of a triangulation when the shape has one.'''
    box = shape.BoundBox
    return [box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax]


def joint_placements(document):
    '''Each joint's Placement1 and Placement2 as FreeCAD holds them, in the frame of its reference's object.'''
    return {{
        each.Label: [list(each.Placement1.toMatrix().A), list(each.Placement2.toMatrix().A)]
        for each in document.Objects
        if "JointType" in each.PropertiesList
    }}


def holders(document):
    '''Each object's Label with the Labels of every object whose own Group list has it in: FreeCAD's Group lists
    themselves, not the one parent the reader reports.'''
    return {{
        each.Label: sorted(
            holder.Label for holder in document.Objects if "Group" in holder.PropertiesList and each in holder.Group
        )
        for each in document.Objects
    }}


def measure(document):
    solid = {{}}
    for each in document.Objects:
        if each.TypeId == "Part::Feature":
            empty = each.Shape.isNull()
            solid[each.Label] = {{
                "type": "Null" if empty else each.Shape.ShapeType,
                "volume": 0.0 if empty else each.Shape.Volume,
                "plain_box": None if empty else plain_bounds(each.Shape),
            }}
    return {{
        "label": document.Label,
        "solid": solid,
        "world": world(document),
        "joints": joint_placements(document),
        "holders": holders(document),
    }}


def drop_shape(document):
    by_label(document, "BOX-0001 solid").Shape = Part.Shape()


def shift_rail(document):
    by_label(document, "rail_sub Rail").Placement = FreeCAD.Placement(FreeCAD.Vector(0, 0, 50), FreeCAD.Rotation())


def drop_twin_solid(document):
    document.removeObject(by_label(document, "TWN-0001 solid 2").Name)


def shift_twin_solid(document):
    by_label(document, "TWN-0001 solid 2").Placement = FreeCAD.Placement(FreeCAD.Vector(0, 0, 5), FreeCAD.Rotation())


def turn_twin_solid(document):
    turn = FreeCAD.Rotation(FreeCAD.Vector(0, 0, 1), 90)
    by_label(document, "TWN-0001 solid 1").Placement = FreeCAD.Placement(FreeCAD.Vector(), turn)


def bake_twin_solid(document):
    '''Move the second solid 5 mm up by changing its geometry, not its Placement, which stays at the identity.'''
    solid = by_label(document, "TWN-0001 solid 2")
    solid.Shape = solid.Shape.transformGeometry(
        FreeCAD.Matrix(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 5, 0, 0, 0, 1)
    )


def suppress_revolute(document):
    by_label(document, "j-003 revolute").Suppressed = True


def attach_revolute_frame(document):
    '''Attach j-003's second frame to its reference's geometry, and keep the Placement2 it was saved with.'''
    joint = by_label(document, "j-003 revolute")
    held = joint.Placement2
    joint.Detach2 = False
    joint.Placement2 = held


def bake(document, label, delta):
    '''Move a solid by ``delta`` mm along z by changing its geometry, not its Placement.'''
    solid = by_label(document, label)
    solid.Shape = solid.Shape.transformGeometry(
        FreeCAD.Matrix(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, delta, 0, 0, 0, 1)
    )


def coarsen_curved_solid(document):
    '''Raise the tolerance of the curved solid's shape to 0.01 mm, which it keeps: the same shape, a coarser one.'''
    solid = by_label(document, "CRV-0001 solid 1")
    shape = solid.Shape.copy()
    shape.fixTolerance(0.01)
    solid.Shape = shape


def triangulate_curved_solid(document):
    '''Give the curved solid's shape a triangulation of 0.5 mm deflection: the same shape, with a mesh on it.'''
    solid = by_label(document, "CRV-0001 solid 1")
    shape = solid.Shape.copy()
    shape.tessellate(0.5)
    solid.Shape = shape


def bake_curved_solid_just_past_the_tolerance(document):
    bake(document, "CRV-0001 solid 1", {just_past!r})


def bake_curved_solid_just_under_the_tolerance(document):
    bake(document, "CRV-0001 solid 1", {just_under!r})


MUTATIONS = {{
    "coarsen_curved_solid": coarsen_curved_solid,
    "triangulate_curved_solid": triangulate_curved_solid,
    "bake_curved_solid_just_past_the_tolerance": bake_curved_solid_just_past_the_tolerance,
    "bake_curved_solid_just_under_the_tolerance": bake_curved_solid_just_under_the_tolerance,
    "bake_twin_solid": bake_twin_solid,
    "drop_shape": drop_shape,
    "shift_rail": shift_rail,
    "drop_twin_solid": drop_twin_solid,
    "shift_twin_solid": shift_twin_solid,
    "turn_twin_solid": turn_twin_solid,
    "suppress_revolute": suppress_revolute,
    "attach_revolute_frame": attach_revolute_frame,
}}
steps = {steps!r}
found = {{"step": {{}}}}
for pn, path in steps.items():
    solids = Part.read(path).Solids
    found["step"][pn] = {{
        "volume": sum(solid.Volume for solid in solids),
        "solids": len(solids),
        "poses": [list(solid.Placement.toMatrix().A) for solid in solids],
        "bounds": [bounds(solid) for solid in solids],
    }}
document = FreeCAD.openDocument({document!r})
found["document"] = measure(document)
FreeCAD.closeDocument(document.Name)
found["mutated"] = {{}}
for name in {mutations!r}:
    copy = os.path.join({scratch!r}, name, os.path.basename({document!r}))
    os.makedirs(os.path.dirname(copy))
    document = FreeCAD.openDocument({document!r})
    MUTATIONS[name](document)
    measured = measure(document)
    document.saveAs(copy)
    FreeCAD.closeDocument(document.Name)
    measured["output"] = read_document(copy)
    saved = FreeCAD.openDocument(copy)
    measured["saved_tolerance"] = {{
        each.Label: each.Shape.getTolerance(1) for each in saved.Objects if each.TypeId == "Part::Feature"
    }}
    FreeCAD.closeDocument(saved.Name)
    found["mutated"][name] = measured
with open({out!r}, "w") as handle:
    json.dump(found, handle)
"""
JUST_PAST_MM = 1.1 * BOUND_BOX_TOLERANCE_MM
JUST_UNDER_MM = 0.25 * BOUND_BOX_TOLERANCE_MM
"""A move that is baked into the geometry of a curved solid, 10% past the tolerance for a box and a quarter of it."""
MUTATIONS = [
    "drop_shape",
    "shift_rail",
    "drop_twin_solid",
    "shift_twin_solid",
    "turn_twin_solid",
    "bake_twin_solid",
]


def measured_by_freecad(
    root: Path, environment: Path, document: Path, steps: dict[str, Path], mutations: list[str]
) -> dict[str, Any]:
    """What a ``freecadcmd`` of its own finds in ``document``: each STEP's volume, solid count and solid poses, each solid's shape
    type and volume, each solid's world matrix as FreeCAD composes it, and the same, with the read-back, of copies
    of the document with each of ``mutations`` made. It shares nothing with the hook's two jobs but the reader."""
    assert FREECADCMD is not None
    script, out = root / "measure.py", root / "measure.json"
    script.write_text(
        MEASURE.format(
            site=str(environment / "site"),
            steps={pn: str(path) for pn, path in steps.items()},
            document=str(document),
            scratch=str(root / "mutated"),
            mutations=mutations,
            just_past=JUST_PAST_MM,
            just_under=JUST_UNDER_MM,
            out=str(out),
        )
    )
    subprocess.run([FREECADCMD, str(script)], check=True, capture_output=True, cwd=root, timeout=300)
    return json.loads(out.read_text())


def kernel_instances(body: dict[str, Any]) -> dict[str, tuple[str, list[float]]]:
    """The instances that M3.3a's ``build_scene`` gives the scene: its instance paths, part numbers and world
    placements, composed by the kernel and not by FreeCAD."""
    assembly = AssemblyFile.model_validate(
        {
            "subassembly": {
                each["id"]: {"title": each["title"]}
                | ({"parent": each["parent"]} if "parent" in each else {})
                for each in body["subassemblies"]
            },
            "occurrence": {
                each["id"]: {"at": each["at"], "rot": each["rot"]}
                | {key: each[key] for key in ("pn", "sub", "parent") if key in each}
                for each in body["occurrences"]
            },
        }
    )
    parts = {
        each["pn"]: PartFile.model_validate({"title": each["title"], "supply": "make", "process": "fdm"})
        for each in body["parts"]
    }
    return {
        each.path: (each.pn, list(each.placement)) for each in build_scene("lamp", assembly, parts).instances
    }


def solid_counts(measured: dict[str, Any]) -> dict[str, int]:
    """Each part number's solid count, as the independent probe counts the solids of its STEP."""
    return {pn: step["solids"] for pn, step in measured["step"].items()}


def solid_poses(measured: dict[str, Any]) -> dict[str, list[list[float]]]:
    """Each part number's solids' poses, as the independent probe reads them of its STEP."""
    return {pn: step["poses"] for pn, step in measured["step"].items() if "poses" in step}


def solid_bounds(measured: dict[str, Any]) -> dict[str, list[list[float]]]:
    """Each part number's solids' bounding boxes, as the independent probe reads them of its STEP."""
    return {pn: step["bounds"] for pn, step in measured["step"].items() if "bounds" in step}


def expected_of(body: dict[str, Any], measured: dict[str, Any]) -> dict[str, Any]:
    """The core's expected tree for ``body``, with the solids that the probe counted in each STEP at their poses and
    in their bounding boxes."""
    scene = CadAppDocumentExportInput.model_validate(body)
    tree = expected_document_tree(
        scene, solid_counts(measured), solid_poses(measured), solid_bounds(measured)
    )
    return tree.model_dump(mode="json", by_alias=True, exclude_unset=True)


def matrix_product(outer: list[float], inner: list[float]) -> list[float]:
    return [
        sum(outer[4 * row + k] * inner[4 * k + col] for k in range(4)) for row in range(4) for col in range(4)
    ]


def solid_labels(pn: str, count: int) -> list[str]:
    """§22's Labels of a part's solids, in its STEP's order: ``<PN> solid`` for one, ``<PN> solid <n>`` for several."""
    return [f"{pn} solid"] if count == 1 else [f"{pn} solid {number}" for number in range(1, count + 1)]


def kernel_worlds(body: dict[str, Any], measured: dict[str, Any]) -> dict[str, list[float]]:
    """Each solid's world placement by ``<instance path>|<solid Label>``: the kernel's placement of each instance
    of the solid's part composed with the solid's pose in its STEP, as the probe read it, by the solid's Label."""
    poses = solid_poses(measured)
    solids = {pn: dict(zip(solid_labels(pn, len(pose)), pose, strict=True)) for pn, pose in poses.items()}
    return {
        f"{path}|{solid}": matrix_product(placement, pose)
        for path, (pn, placement) in kernel_instances(body).items()
        for solid, pose in solids[pn].items()
    }


def differing(expected: Any, actual: Any) -> list[str]:
    """The Labels of the objects of two trees that differ: one that only one tree has, or whose properties,
    parent or type differ, numbers by 1e-9, as the design's tolerance for a placement, all else exactly."""
    left = {each["label"]: each for each in expected["objects"]}
    right = {each["label"]: each for each in actual["objects"]}
    return sorted(
        label
        for label in left.keys() | right.keys()
        if label not in left or label not in right or differences(left[label], right[label])
    )


@pytest.fixture(scope="module")
def lamp(
    built: tuple[Path, Path], twin_step: Path, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, Any]:
    """Two exports of ``lamp_scene`` through the shipped provider: each result, the scene, and the measures of the
    first document, which a ``freecadcmd`` of its own opened, with copies of it changed three ways."""
    root = tmp_path_factory.mktemp("lamp")
    body = lamp_scene(twin_step)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(FREECAD_ENVIRONMENT_VARIABLE, str(built[0]))
        results = [export(root / name, body) for name in ("first", "second")]
    steps = {part["pn"]: Path(part["step"]) for part in body["parts"]}
    measured = measured_by_freecad(root, built[0], results[0][1], steps, MUTATIONS)
    return {
        "results": [result for result, _ in results],
        "measured": measured,
        "scene": body,
        "expected": expected_of(body, measured),
    }


@pytest.fixture(scope="module")
def edge(built: tuple[Path, Path], tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """One export of ``edge_scene``, and the measures of its document."""
    root = tmp_path_factory.mktemp("edge")
    body = edge_scene()
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(FREECAD_ENVIRONMENT_VARIABLE, str(built[0]))
        result, copy = export(root / "export", body)
    steps = {part["pn"]: Path(part["step"]) for part in body["parts"]}
    measured = measured_by_freecad(root, built[0], copy, steps, [])
    return {"result": result, "measured": measured, "scene": body, "expected": expected_of(body, measured)}


def flat(value: Any, path: str = "") -> dict[str, Any]:
    """``value``'s leaves by their path in it, a list's by position."""
    if isinstance(value, dict):
        return {
            key: leaf for name, each in value.items() for key, leaf in flat(each, f"{path}/{name}").items()
        }
    if isinstance(value, list):
        return {
            key: leaf
            for index, each in enumerate(value)
            for key, leaf in flat(each, f"{path}/{index}").items()
        }
    return {path: value}


def differences(expected: Any, actual: Any) -> list[str]:
    """The paths where two trees differ: numbers by 1e-9, as the design's tolerance for a placement, and the numbers of
    a ``BoundBox`` by the core's tolerance for a box, all else exactly."""
    left, right = flat(expected), flat(actual)
    found = sorted(set(left) ^ set(right))
    for path in sorted(set(left) & set(right)):
        a, b = left[path], right[path]
        if isinstance(a, float) and isinstance(b, float):
            same = (
                abs(a - b) < BOUND_BOX_TOLERANCE_MM
                if "/BoundBox/" in path
                else math.isclose(a, b, rel_tol=0, abs_tol=1e-9)
            )
        else:
            same = a == b
        if not same:
            found.append(path)
    return found


def tree_of(output: dict[str, Any]) -> dict[str, Any]:
    """A read-back output without its ``sha256``: the tree alone, which the core's expected tree is, and which two
    exports of one scene share while FreeCAD stamps each save with other bytes."""
    return {key: value for key, value in output.items() if key != "sha256"}


def objects_of(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {each["label"]: each for each in result["output"]["objects"]}


def moved_from_kernel(scene: dict[str, Any], steps: dict[str, Any], measured: dict[str, Any]) -> list[str]:
    """The ``<path>|<solid>`` keys where FreeCAD's world matrix isn't the kernel's within 1e-9, or only one has."""
    kernel = kernel_worlds(scene, steps)
    return sorted(
        key
        for key in kernel.keys() | measured["world"].keys()
        if key not in kernel
        or key not in measured["world"]
        or differences(kernel[key], measured["world"][key])
    )


def test_the_document_is_labelled_with_the_project_and_its_root_holds_one_assembly(
    lamp: dict[str, Any],
) -> None:
    found = objects_of(lamp["results"][0])
    roots = [(label, each["typeId"]) for label, each in found.items() if each["parent"] is None]

    assert lamp["results"][0]["output"]["label"] == "lamp-fdm"
    assert lamp["measured"]["document"]["label"] == "lamp-fdm"
    assert sorted(roots) == [
        ("Assembly", "Assembly::AssemblyObject"),
        ("Buy", "App::DocumentObjectGroup"),
        ("Construction", "App::DocumentObjectGroup"),
        ("Existing", "App::DocumentObjectGroup"),
        ("Make", "App::DocumentObjectGroup"),
        ("arm_sub Arm", "Assembly::AssemblyObject"),
        ("elbow_sub Elbow", "Assembly::AssemblyObject"),
    ]


def test_each_part_number_has_one_app_part_labelled_with_its_title_that_holds_a_solid_for_each_of_its_steps(
    lamp: dict[str, Any],
) -> None:
    found = objects_of(lamp["results"][0])

    assert {
        label: (each["typeId"], each["parent"])
        for label, each in found.items()
        if "solid" in label or each["typeId"] == "App::Part"
    } == {
        "BD-0001 Pin": ("App::Part", "Make"),
        "BD-0001 solid": ("Part::Feature", "BD-0001 Pin"),
        "BOX-0001 Base box": ("App::Part", "Make"),
        "BOX-0001 solid": ("Part::Feature", "BOX-0001 Base box"),
        "HOL-0001 Holed plate": ("App::Part", "Buy"),
        "HOL-0001 solid": ("Part::Feature", "HOL-0001 Holed plate"),
        "TWN-0001 Twin cubes": ("App::Part", "Make"),
        "TWN-0001 solid 1": ("Part::Feature", "TWN-0001 Twin cubes"),
        "TWN-0001 solid 2": ("Part::Feature", "TWN-0001 Twin cubes"),
    }
    assert [
        found[label]["properties"]["Visibility"] for label in ("BOX-0001 Base box", "BOX-0001 solid")
    ] == [False, True]


def test_each_solid_holds_a_solid_and_each_part_has_the_volume_of_its_step_within_one_thousandth_of_a_percent(
    lamp: dict[str, Any],
) -> None:
    measured = lamp["measured"]
    held = measured["document"]["solid"]

    assert solid_counts(measured) == {"BD-0001": 1, "BOX-0001": 1, "HOL-0001": 1, TWIN: 2}
    assert {each["type"] for each in held.values()} == {"Solid"}
    assert all(each["volume"] > 0 for each in held.values())
    assert {
        pn: sum(each["volume"] for label, each in held.items() if label.startswith(f"{pn} solid"))
        / step["volume"]
        - 1
        for pn, step in measured["step"].items()
    } == pytest.approx(dict.fromkeys(measured["step"], 0), abs=1e-5)
    assert measured["step"]["BOX-0001"]["volume"] > 0


def test_a_solid_reads_back_the_name_and_density_of_its_parts_material_and_each_solid_of_a_part_has_it(
    lamp: dict[str, Any],
) -> None:
    found = objects_of(lamp["results"][0])

    assert found["BOX-0001 solid"]["properties"]["Material"]["name"] == "PETG"
    assert found["BOX-0001 solid"]["properties"]["Material"]["density_g_cm3"] == pytest.approx(
        1.27, abs=1e-12
    )
    assert found["BD-0001 solid"]["properties"]["Material"]["name"] == "Steel"
    assert found["BD-0001 solid"]["properties"]["Material"]["density_g_cm3"] == pytest.approx(7.85, abs=1e-12)
    assert [found[f"TWN-0001 solid {n}"]["properties"]["Material"]["name"] for n in (1, 2)] == ["PLA", "PLA"]
    assert "Material" not in found["HOL-0001 solid"]["properties"]


def test_each_occurrence_has_a_link_labelled_with_its_id_in_the_assembly_of_its_subassembly(
    lamp: dict[str, Any],
) -> None:
    found = objects_of(lamp["results"][0])

    assert {
        label: (each["parent"], each["properties"]["LinkedObject"])
        for label, each in found.items()
        if each["typeId"] == "App::Link"
    } == {
        "base": ("Assembly", "BOX-0001 Base box"),
        "arm": ("Assembly", "arm_sub Arm"),
        "arm2": ("Assembly", "arm_sub Arm"),
        "plate": ("arm_sub Arm", "HOL-0001 Holed plate"),
        "elbow": ("arm_sub Arm", "elbow_sub Elbow"),
        "pin": ("elbow_sub Elbow", "BD-0001 Pin"),
        "rail": ("rail_sub Rail", "HOL-0001 Holed plate"),
        "twin": ("Assembly", "TWN-0001 Twin cubes"),
    }


def test_a_links_placement_is_its_at_and_rot_within_1e_9(lamp: dict[str, Any]) -> None:
    found = objects_of(lamp["results"][0])
    placed = {
        label: each["properties"]["Placement"]
        for label, each in found.items()
        if each["typeId"] == "App::Link"
    }

    assert placed["base"] == pytest.approx(IDENTITY, abs=1e-9)
    assert placed["arm"] == pytest.approx(
        [1, 0, 0, 160, 0, 0, -1, -11.005, 0, 1, 0, 40, 0, 0, 0, 1], abs=1e-9
    )
    assert placed["arm2"] == pytest.approx(
        [math.sqrt(3) / 2, -0.5, 0, 0, 0.5, math.sqrt(3) / 2, 0, 100, 0, 0, 1, 0, 0, 0, 0, 1], abs=1e-9
    )
    assert placed["plate"] == pytest.approx([1, 0, 0, 1, 0, 1, 0, 2, 0, 0, 1, 3, 0, 0, 0, 1], abs=1e-9)
    assert placed["elbow"] == pytest.approx(
        [HALF_ROOT, 0, HALF_ROOT, 10, 0, 1, 0, 0, -HALF_ROOT, 0, HALF_ROOT, 0, 0, 0, 0, 1], abs=1e-9
    )
    assert placed["pin"] == pytest.approx([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 5, 0, 0, 0, 1], abs=1e-9)


def test_a_subassembly_that_an_occurrence_places_is_a_hidden_definition_and_one_that_none_places_is_shown(
    lamp: dict[str, Any],
) -> None:
    found = objects_of(lamp["results"][0])

    assert {
        label: (each["parent"], each["properties"]["Visibility"])
        for label, each in found.items()
        if "_sub" in label and each["typeId"] != "App::Link"
    } == {
        "arm_sub Arm": (None, False),
        "elbow_sub Elbow": (None, False),
        "rail_sub Rail": ("arm_sub Arm", True),
    }


def test_meta_holds_the_version_name_and_commit_and_draft_and_no_field_claims_approval(
    lamp: dict[str, Any],
) -> None:
    meta = lamp["results"][0]["output"]["meta"]

    assert meta == {
        "version": "0.1.0",
        "versionCommit": COMMIT,
        "status": "DRAFT",
        "createdBy": "benchhand",
        "comment": "DRAFT, NOT APPROVED",
    }
    assert [value for key, value in meta.items() if key != "comment" and "approv" in value.lower()] == []
    assert "approv" not in meta["comment"].replace("NOT APPROVED", "").lower()


def test_the_read_back_tree_equals_the_cores_expected_tree_built_from_the_measured_solid_counts(
    lamp: dict[str, Any],
) -> None:
    output = tree_of(lamp["results"][0]["output"])
    assert differences(lamp["expected"], output) == []
    assert differing(lamp["expected"], output) == []


def test_each_solid_is_at_the_world_placement_that_the_kernel_composes_for_its_instance(
    lamp: dict[str, Any],
) -> None:
    """FreeCAD's own composition through links and Assemblies against M3.3a's instances: the paths are exactly the
    kernel's, so the Arm placed twice is two instances, and the Rail that nothing places is in both."""
    assert sorted(kernel_instances(lamp["scene"])) == [
        "arm/elbow/pin",
        "arm/plate",
        "arm/rail",
        "arm2/elbow/pin",
        "arm2/plate",
        "arm2/rail",
        "base",
        "twin",
    ]
    assert moved_from_kernel(lamp["scene"], lamp["measured"], lamp["measured"]["document"]) == []
    assert len(lamp["measured"]["document"]["world"]) == 9


def test_a_document_that_has_lost_a_shape_reads_back_a_tree_that_differs_in_that_solid_alone(
    lamp: dict[str, Any],
) -> None:
    changed = lamp["measured"]["mutated"]["drop_shape"]

    assert changed["solid"]["BOX-0001 solid"]["type"] == "Null"
    assert objects_of({"output": changed["output"]})["BOX-0001 solid"]["properties"]["ShapeType"] == "Null"
    assert differing(lamp["expected"], changed["output"]) == ["BOX-0001 solid"]


def test_a_document_with_a_nested_assembly_shifted_and_its_links_unchanged_differs_in_the_tree_and_in_the_world(
    lamp: dict[str, Any],
) -> None:
    changed = lamp["measured"]["mutated"]["shift_rail"]

    assert differing(lamp["expected"], changed["output"]) == ["rail_sub Rail"]
    assert moved_from_kernel(lamp["scene"], lamp["measured"], changed) == [
        "arm/rail|HOL-0001 solid",
        "arm2/rail|HOL-0001 solid",
    ]


def test_a_document_that_has_dropped_one_solid_of_a_part_of_two_differs_in_that_solid(
    lamp: dict[str, Any],
) -> None:
    changed = lamp["measured"]["mutated"]["drop_twin_solid"]

    assert differing(lamp["expected"], changed["output"]) == ["TWN-0001 solid 2"]


def test_each_solid_reads_back_its_pose_in_its_steps_frame(lamp: dict[str, Any]) -> None:
    """Each solid's ``Placement`` in its App::Part is the pose that the probe read of the solid in its STEP."""
    found = objects_of(lamp["results"][0])
    poses = {
        label: pose
        for pn, step in lamp["measured"]["step"].items()
        for label, pose in zip(solid_labels(pn, step["solids"]), step["poses"], strict=True)
    }

    assert sorted(poses) == sorted(
        label for label, each in found.items() if each["typeId"] == "Part::Feature"
    )
    assert {
        label: differences(pose, found[label]["properties"]["Placement"]) for label, pose in poses.items()
    } == {label: [] for label in poses}


@pytest.mark.parametrize(
    ("mutation", "solid"), [("shift_twin_solid", "TWN-0001 solid 2"), ("turn_twin_solid", "TWN-0001 solid 1")]
)
def test_a_document_with_a_solid_moved_inside_its_part_and_its_link_and_volume_unchanged_differs_in_that_solid(
    lamp: dict[str, Any], mutation: str, solid: str
) -> None:
    """A writer that moves one solid of its App::Part, translated or turned, leaves its Label, parent, shape type,
    material, volume and the part's link as they were: only the solid's own Placement and its world pose show it."""
    changed = lamp["measured"]["mutated"][mutation]
    held = lamp["measured"]["document"]["solid"]

    assert changed["solid"][solid]["type"] == held[solid]["type"] == "Solid"
    assert changed["solid"][solid]["volume"] == pytest.approx(held[solid]["volume"], abs=1e-9)
    assert differing(lamp["expected"], changed["output"]) == [solid]
    assert (
        differences(objects_of({"output": changed["output"]})["twin"], objects_of(lamp["results"][0])["twin"])
        == []
    )
    assert moved_from_kernel(lamp["scene"], lamp["measured"], changed) == [f"twin|{solid}"]


def test_each_solid_reads_back_the_bounding_box_that_the_probe_measured_of_it_in_its_step(
    lamp: dict[str, Any],
) -> None:
    """The box of each solid's shape in the document is the box of the same solid in its STEP, within the core's
    tolerance for a box."""
    found = objects_of(lamp["results"][0])
    boxes = {
        label: box
        for pn, step in lamp["measured"]["step"].items()
        for label, box in zip(solid_labels(pn, step["solids"]), step["bounds"], strict=True)
    }

    assert sorted(boxes) == sorted(
        label for label, each in found.items() if each["typeId"] == "Part::Feature"
    )
    assert {
        label: bound_boxes_agree(box, found[label]["properties"]["BoundBox"]) for label, box in boxes.items()
    } == dict.fromkeys(boxes, True)
    assert boxes["TWN-0001 solid 2"] == pytest.approx([20.0, 0.0, 0.0, 30.0, 10.0, 10.0], abs=1e-6)


def test_a_document_with_a_solid_moved_by_its_geometry_and_its_placement_at_the_identity_differs_in_that_solid(
    lamp: dict[str, Any],
) -> None:
    """The move that a builder bug could bake into a solid's shape leaves everything else the readback checked as it
    was: the solid's Placement, shape type, volume and its part's link. Only its bounding box shows it, and it
    shows by the 5 mm that the shape was moved."""
    changed = lamp["measured"]["mutated"]["bake_twin_solid"]
    held = lamp["measured"]["document"]["solid"]
    solid = "TWN-0001 solid 2"
    read = objects_of({"output": changed["output"]})[solid]["properties"]
    expected = objects_of({"output": lamp["expected"]})[solid]["properties"]

    assert changed["solid"][solid]["type"] == held[solid]["type"] == "Solid"
    assert changed["solid"][solid]["volume"] == pytest.approx(held[solid]["volume"], abs=1e-9)
    assert differences(expected["Placement"], read["Placement"]) == []
    assert differing(lamp["expected"], changed["output"]) == [solid]
    assert differences(expected, read) == ["/BoundBox/2", "/BoundBox/5"]
    assert read["BoundBox"] == pytest.approx([20.0, 0.0, 5.0, 30.0, 10.0, 15.0], abs=1e-6)


def without_box(output: dict[str, Any], labels: set[str]) -> dict[str, Any]:
    """``output`` with the ``BoundBox`` of the objects labelled ``labels`` left out, as an older reply has none."""
    found = json.loads(json.dumps(output))
    for each in found["objects"]:
        if each["label"] in labels:
            each["properties"].pop("BoundBox")
    return found


@pytest.mark.parametrize(
    ("withheld", "mentions"),
    [
        ("every box", "needs the box of each solid"),
        ("every part's but the twin's", f"the part {TWIN} has no measured boxes"),
    ],
)
def test_a_tree_expected_without_the_boxes_of_every_part_cannot_be_built_to_meet_a_readback_with_none(
    lamp: dict[str, Any], withheld: str, mentions: str
) -> None:
    """The omission on both sides that matched: a readback with no box for the moved solid, against an expectation
    that is given none for the part, or for any part. Neither expectation can be built."""
    measured = lamp["measured"]
    bounds = (
        None
        if withheld == "every box"
        else {pn: boxes for pn, boxes in solid_bounds(measured).items() if pn != TWIN}
    )
    scene = CadAppDocumentExportInput.model_validate(lamp["scene"])

    with pytest.raises(DocumentTreeError, match=mentions):
        expected_document_tree(scene, solid_counts(measured), solid_poses(measured), bounds)


def test_a_readback_with_no_box_for_the_moved_solid_is_not_the_expected_tree_and_differs_in_that_solid(
    lamp: dict[str, Any],
) -> None:
    """The expectation has a box for every solid. The moved solid's readback has none, its Placement at the identity
    and everything else as it was: it mismatches on that solid, by its box alone."""
    moved = "TWN-0001 solid 2"
    changed = lamp["measured"]["mutated"]["bake_twin_solid"]["output"]
    read = without_box(changed, {moved})

    assert "BoundBox" not in objects_of({"output": read})[moved]["properties"]
    assert differing(lamp["expected"], read) == [moved]
    paths = differences(objects_of({"output": lamp["expected"]})[moved], objects_of({"output": read})[moved])
    assert {path.split("/")[2] for path in paths} == {"BoundBox"}


@pytest.fixture(scope="module")
def curved_step(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A STEP of one part with two curved solids: a cylinder whose axis is tilted 30° about x and offset from the
    origin, so that its box is that of a placed curved solid and no 'nice' number, and a sphere."""
    assert FREECADCMD is not None
    root = tmp_path_factory.mktemp("curved")
    step, script = root / "curved.step", root / "curved.py"
    script.write_text(
        "import FreeCAD, Part\n"
        "cylinder = Part.makeCylinder(5, 10)\n"
        "cylinder.Placement = FreeCAD.Placement(FreeCAD.Vector(20, 3, 1), FreeCAD.Rotation(FreeCAD.Vector(1, 0, 0), 30))\n"
        "sphere = Part.makeSphere(4, FreeCAD.Vector(-20, 0, 0))\n"
        f"Part.makeCompound([cylinder, sphere]).exportStep({str(step)!r})\n"
    )
    subprocess.run([FREECADCMD, str(script)], check=True, capture_output=True, cwd=root, timeout=120)
    return step


CURVED_MUTATIONS = [
    "coarsen_curved_solid",
    "triangulate_curved_solid",
    "bake_curved_solid_just_past_the_tolerance",
    "bake_curved_solid_just_under_the_tolerance",
]
CURVED = "CRV-0001 solid 1"


@pytest.fixture(scope="module")
def curved(
    built: tuple[Path, Path], curved_step: Path, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, Any]:
    """One export of a part of two curved solids, and the measures of its document and of copies of it changed in the
    ways of ``CURVED_MUTATIONS``."""
    root = tmp_path_factory.mktemp("curvedscene")
    body = {
        "project": "curved",
        "version": {"name": "0.1.0", "commit": COMMIT},
        "parts": [{"pn": "CRV-0001", "title": "Curved pair", "supply": "make", "step": str(curved_step)}],
        "subassemblies": [],
        "occurrences": [occurrence("crv", [0, 0, 0], [0, 0, 1], 0, pn="CRV-0001")],
        "joints": [],
    }
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(FREECAD_ENVIRONMENT_VARIABLE, str(built[0]))
        result, copy = export(root / "export", body)
    measured = measured_by_freecad(root, built[0], copy, {"CRV-0001": curved_step}, CURVED_MUTATIONS)
    return {"result": result, "measured": measured, "scene": body, "expected": expected_of(body, measured)}


def test_a_curved_solid_at_a_tilt_and_an_offset_in_its_step_reads_back_the_box_it_has_there(
    curved: dict[str, Any],
) -> None:
    """The clean round trip: the box that the probe measures of each solid in the STEP, and the box the document's
    readback reports, agree within the tolerance, and the cylinder's box is the tilted one (not axis-aligned)."""
    cylinder, sphere = curved["measured"]["step"]["CRV-0001"]["bounds"]
    found = objects_of(curved["result"])

    assert cylinder == pytest.approx([15.0, -6.330127, -1.5, 25.0, 7.330127, 12.160254], abs=1e-6)
    assert sphere == pytest.approx([-24.0, -4.0, -4.0, -16.0, 4.0, 4.0], abs=1e-6)
    assert bound_boxes_agree(cylinder, found[CURVED]["properties"]["BoundBox"])
    assert bound_boxes_agree(sphere, found["CRV-0001 solid 2"]["properties"]["BoundBox"])
    assert differing(curved["expected"], curved["result"]["output"]) == []


@pytest.mark.parametrize("change", ["coarsen_curved_solid", "triangulate_curved_solid"])
def test_an_unmoved_solid_with_a_coarser_tolerance_or_a_triangulation_still_has_its_box(
    curved: dict[str, Any], change: str
) -> None:
    """The same shape, with its tolerance raised to 0.01 mm or a mesh of 0.5 mm deflection on it, is not a move."""
    changed = curved["measured"]["mutated"][change]

    assert differing(curved["expected"], changed["output"]) == []
    if change == "coarsen_curved_solid":  # the saved document still holds the coarser shape
        assert changed["saved_tolerance"][CURVED] == pytest.approx(0.01)


def test_a_triangulation_moves_the_box_that_shape_boundbox_reports_and_not_the_one_that_is_read_back(
    curved: dict[str, Any],
) -> None:
    """The premise of the geometry-only box: ``Shape.BoundBox`` of the triangulated cylinder is not its STEP's box by
    far more than the tolerance, and the read-back box is."""
    changed = curved["measured"]["mutated"]["triangulate_curved_solid"]
    cylinder = curved["measured"]["step"]["CRV-0001"]["bounds"][0]

    assert not bound_boxes_agree(cylinder, changed["solid"][CURVED]["plain_box"])
    assert (
        max(abs(a - b) for a, b in zip(cylinder, changed["solid"][CURVED]["plain_box"], strict=True)) > 1e-3
    )
    assert bound_boxes_agree(
        cylinder, objects_of({"output": changed["output"]})[CURVED]["properties"]["BoundBox"]
    )


def test_a_move_baked_into_a_curved_solid_just_past_the_tolerance_differs_in_its_box_and_one_just_under_does_not(
    curved: dict[str, Any],
) -> None:
    past = curved["measured"]["mutated"]["bake_curved_solid_just_past_the_tolerance"]["output"]
    under = curved["measured"]["mutated"]["bake_curved_solid_just_under_the_tolerance"]["output"]
    moved = objects_of({"output": past})[CURVED]["properties"]
    held = objects_of({"output": curved["expected"]})[CURVED]["properties"]

    assert differing(curved["expected"], past) == [CURVED]
    assert differing(curved["expected"], under) == []
    assert {path.split("/")[1] for path in differences(held, moved)} == {"BoundBox"}
    assert differences(held["Placement"], moved["Placement"]) == []


def test_a_tree_expected_of_one_solid_for_the_part_of_two_is_not_the_documents(lamp: dict[str, Any]) -> None:
    """The expectation that the core held before it was given the measured count: one solid for every part."""
    steps = lamp["measured"]["step"]
    one = expected_of(
        lamp["scene"],
        {"step": {pn: {"solids": 1, "bounds": step["bounds"][:1]} for pn, step in steps.items()}},
    )

    assert differing(one, lamp["results"][0]["output"]) == [
        "TWN-0001 solid",
        "TWN-0001 solid 1",
        "TWN-0001 solid 2",
    ]


def test_two_exports_of_one_scene_give_equal_trees(lamp: dict[str, Any]) -> None:
    first, second = (tree_of(result["output"]) for result in lamp["results"])

    assert differences(first, second) == []
    assert first["objects"]


def test_labels_of_265_characters_and_a_subassembly_under_one_it_is_placed_in_are_exported(
    edge: dict[str, Any],
) -> None:
    output = edge["result"]["output"]
    longest = max(len(each["label"]) for each in output["objects"])

    assert edge["result"]["coverage"] == {"status": "pass"}
    assert longest == 265
    assert differences(edge["expected"], tree_of(output)) == []
    assert sorted(kernel_instances(edge["scene"])) == ["hold/inside", "top-a/in-a/pin"]
    assert moved_from_kernel(edge["scene"], edge["measured"], edge["measured"]["document"]) == []


OTHER_LABEL = """\
import FreeCAD

document = FreeCAD.newDocument("benchhand")
document.Label = "not-cube"
document.saveAs({path!r})
"""


BORE = """\
import FreeCAD
import Part

document = FreeCAD.openDocument({path!r})
(solid,) = document.getObjectsByLabel("CUB-0001 solid")
solid.Shape = solid.Shape.cut(Part.makeCylinder(2, 10, FreeCAD.Vector(5, 5, 0))).Solids[0]
document.save()
FreeCAD.closeDocument(document.Name)
"""
"""A bore through the cube's centre, along its z axis: the solid's ``ShapeType``, ``Placement`` and box stay as they
were, so the read-back tree is the export's, and only the bytes and the volume differ."""


def exported_by_hook(
    environment: Path, step: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, Path]:
    """One call of the hook's own ``exported`` on the one-part scene with the real jobs: its answer and the
    destination. The hook runs in this process, so its jobs find FreeCAD as the provider's do, in ``FREECADCMD``,
    which the host sets for the provider and ``private_state`` clears: set to this host's FreeCAD 1.1.4, not left to
    whatever ``PATH`` holds."""
    assert FREECADCMD is not None
    monkeypatch.setenv("FREECADCMD", str(FREECADCMD))
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    params = HookParamsBase.model_validate(
        {"projectRoot": str(tmp_path), "outDir": str(out_dir), "input": scene(step)}
    )
    ctx = Context(
        Request(1, out_dir, frozenset({"artifacts"}), threading.Event()), lambda _method, _params: None
    )
    target = document_path(out_dir, "cube")
    stage = document_export.new_stage(target, "cube")
    try:
        return document_export.exported(params, ctx, environment, target, stage / target.name), target
    finally:
        document_export.discard(stage, target.parent, made_folder=True)


def test_a_staged_document_replaced_after_the_readback_is_never_listed(
    built: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1211 review r1 (P1): the real second job reads the right FCStd back, then the staged file is replaced with
    a valid FCStd of another document Label just before the publish. Its bytes aren't the ones the export job saved,
    so the hook is ``unknown``, lists no artifact and leaves no document at the destination."""
    environment, step = built
    other = tmp_path / "other" / "cube.FCStd"
    other.parent.mkdir()
    script = tmp_path / "other.py"
    script.write_text(OTHER_LABEL.format(path=str(other)))
    assert FREECADCMD is not None
    subprocess.run([FREECADCMD, str(script)], check=True, capture_output=True, cwd=tmp_path, timeout=120)
    real = document_export.publish
    swapped: list[str] = []

    def replaced_then_published(staged: Path, destination: Path, *rest: Any) -> str | None:
        swapped.append(hashlib.sha256(staged.read_bytes()).hexdigest())
        shutil.copy(other, staged.with_name("swap.FCStd"))
        os.replace(staged.with_name("swap.FCStd"), staged)
        return real(staged, destination, *rest)

    monkeypatch.setattr(document_export, "publish", replaced_then_published)
    answer, target = exported_by_hook(environment, step, tmp_path, monkeypatch)

    assert swapped, "the hook never reached its publish"
    assert answer.coverage.status.value == "unknown"
    assert "isn't the file the export job saved" in (answer.coverage.reason or "")
    assert answer.artifacts == []
    assert not target.exists()


def test_a_staged_document_given_a_bore_between_the_export_and_the_readback_is_never_read_back_or_listed(
    built: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1237 final review (P0): another program bores a hole through the cube in the staged FCStd after the export
    job saved it and before the readback job reads it. The tree would read back as the export's, since the solid's
    type, placement and box are unchanged, but its bytes aren't the ones the export job saved: the readback refuses
    them, so the hook is ``unknown``, lists no artifact and publishes nothing."""
    environment, step = built
    assert FREECADCMD is not None
    real = document_export.run_job
    bored: list[str] = []

    def bored_after_the_save(hook: str, script: Path, params: Any, *rest: Any) -> Any:
        found = real(hook, script, params, *rest)
        if script == document_export.EXPORT_JOB:
            staged = Path(params.input[STAGED_KEY])
            copy = tmp_path / "bore" / staged.name
            copy.parent.mkdir()
            shutil.copy(staged, copy)
            bore = tmp_path / "bore.py"
            bore.write_text(BORE.format(path=str(copy)))
            subprocess.run(
                [FREECADCMD, str(bore)], check=True, capture_output=True, cwd=tmp_path, timeout=120
            )
            os.replace(copy, staged)
            bored.append(hashlib.sha256(staged.read_bytes()).hexdigest())
        return found

    monkeypatch.setattr(document_export, "run_job", bored_after_the_save)
    answer, target = exported_by_hook(environment, step, tmp_path, monkeypatch)

    assert bored, "the export job never ran"
    assert answer.coverage.status.value == "unknown"
    assert "isn't the file the export job saved" in (answer.coverage.reason or "")
    assert answer.artifacts == []
    assert not target.exists()


# ---- The joints (design-v8.7 §22, M4.19, bead bhn-hdcaj.19) -----------------------------------------------------

FIXTURES = REPO / "tests/fixtures"


def fixture_scene(source: Path, step: Path) -> dict[str, Any]:
    """The scene of a fixture as the build derives it (``document_input``), each part's STEP the cube's."""
    pns = sorted(path.name for path in (source / "parts").iterdir() if path.is_dir())
    found = document_input(load_project(source), source.name, ("0.1.0", COMMIT), dict.fromkeys(pns, step))
    assert isinstance(found, CadAppDocumentExportInput), found
    return found.model_dump(mode="json", by_alias=True, exclude_none=True)


def off_nominal(root: Path) -> Path:
    """A copy of ``lamp-fdm`` whose ``j-003`` has ``nominal = 10``."""
    source = Path(shutil.copytree(FIXTURES / "lamp-fdm", root / "lamp-fdm"))
    head, joint, rest = (source / "assembly.toml").read_text().partition("[joint.j-003]")
    (source / "assembly.toml").write_text(head + joint + rest.replace("nominal = 0", "nominal = 10", 1))
    return source


def moved_parent(root: Path) -> Path:
    """A copy of ``lamp-fdm`` whose ``upper-link``, ``j-003``'s parent, is at [10, 20, 30] turned +90° about +Z."""
    source = Path(shutil.copytree(FIXTURES / "lamp-fdm", root / "moved" / "lamp-fdm"))
    text = (source / "assembly.toml").read_text()
    placed = '[occurrence.upper-link]\npn = "LMP-0003"\nparent = "arm_sub"\n'
    assert placed in text
    (source / "assembly.toml").write_text(
        text.replace(placed, placed + "at = [10, 20, 30]\nrot = { axis = [0, 0, 1], deg = 90 }\n")
    )
    return source


JOINT = {"axis": [0, 0, 1], "origin": [0, 0, 0], "nominal": 0, "range": [0, 0]}


def nested_joints(twin: Path) -> dict[str, Any]:
    """``lamp_scene`` with a ``slide`` at the top and joints from its placed and turned subassemblies, one through
    the Rail that nothing places, to occurrences at the top."""
    body = lamp_scene(twin)
    body["occurrences"].append(occurrence("slide", [200, 0, 0], [0, 0, 1], 0, pn="HOL-0001"))
    body["joints"] = [
        JOINT
        | {"id": "j-001", "type": "revolute", "parent": "arm/elbow/pin", "child": "twin"}
        | {"axis": [1, 2, 3], "origin": [10, 20, 30], "nominal": 5, "range": [-30, 60]},
        JOINT
        | {"id": "j-002", "type": "prismatic", "parent": "arm/rail", "child": "slide"}
        | {"axis": [0, -1, 0], "origin": [160, 0, 45], "nominal": 2, "range": [0, 10]},
        JOINT | {"id": "j-003", "type": "fixed", "parent": "arm2/plate", "child": "base"},
    ]
    return body


def inside_one_part(twin: Path) -> dict[str, Any]:
    """``lamp_scene`` with the joints of 8be01da4's nested scene: ``j-002``, the slider, runs from ``arm/plate`` to
    ``arm/rail``, both in ``arm``, and ``j-001`` and ``j-003`` move ``arm/elbow/pin`` and ``arm2/plate``."""
    body = lamp_scene(twin)
    body["joints"] = [
        JOINT
        | {"id": "j-001", "type": "revolute", "parent": "base", "child": "arm/elbow/pin"}
        | {"axis": [1, 2, 3], "origin": [10, 20, 30], "nominal": 5, "range": [-30, 60]},
        JOINT
        | {"id": "j-002", "type": "prismatic", "parent": "arm/plate", "child": "arm/rail"}
        | {"axis": [0, -1, 0], "origin": [160, 0, 45], "nominal": 2, "range": [0, 10]},
        JOINT | {"id": "j-003", "type": "fixed", "parent": "twin", "child": "arm2/plate"},
    ]
    return body


JOINT_MUTATIONS = ["suppress_revolute", "attach_revolute_frame"]
"""The copies of the lamp's document that the probe saves and reads back: ``j-003`` suppressed, and its second frame
attached with the Placement2 it had."""


@pytest.fixture(scope="module")
def jointed(
    built: tuple[Path, Path], twin_step: Path, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, dict[str, Any]]:
    """One export of each jointed scene through the shipped provider: ``lamp-fdm``, ``lamp-cnc-link``, whose upper
    link is made, ``lamp-fdm``'s copy off its nominal, its
    copy with ``j-003``'s parent moved and turned, the slider of M3.19 and ``nested_joints``, each with its result,
    its scene, the probe's measures, the core's expected tree, the copy of its document and the folder of the
    probe's changed copies."""
    root = tmp_path_factory.mktemp("jointed")
    bodies = {
        "lamp-fdm": fixture_scene(FIXTURES / "lamp-fdm", built[1]),
        "lamp-cnc-link": fixture_scene(FIXTURES / "lamp-cnc-link", built[1]),
        "off-nominal": fixture_scene(off_nominal(root), built[1]),
        "moved-parent": fixture_scene(moved_parent(root), built[1]),
        "slider-sweep": fixture_scene(FIXTURES / "slider-sweep", built[1]),
        "nested": nested_joints(twin_step),
    }
    found: dict[str, dict[str, Any]] = {}
    for name, body in bodies.items():
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv(FREECAD_ENVIRONMENT_VARIABLE, str(built[0]))
            result, copy = export(root / name / "export", body)
        steps = {part["pn"]: Path(part["step"]) for part in body["parts"]}
        mutations = JOINT_MUTATIONS if name == "lamp-fdm" else []
        measured = measured_by_freecad(root / name, built[0], copy, steps, mutations)
        found[name] = {
            "result": result,
            "scene": body,
            "measured": measured,
            "expected": expected_of(body, measured),
            "copy": copy,
            "mutated": root / name / "mutated",
        }
    return found


def credited(expected: dict[str, Any], output: dict[str, Any], data: bytes) -> Any:
    """What the core's document stage credits of a ``pass`` whose read-back tree is ``output`` and whose one
    artifact, the document, holds ``data``: the artifact, or the finding that says why not."""
    role = f"cad/{output['label']}.FCStd"
    artifact = VerifiedArtifact(
        role, "application/zip", "document", len(data), hashlib.sha256(data).hexdigest(), data
    )
    request = DocumentRequest(
        role, Path("/out/document"), CadAppDocumentExportOutput.model_validate(expected)
    )
    return exported(request, HookOutcome("pass", result={"output": output}, artifacts=(artifact,)))


def joint_of(jointed: dict[str, dict[str, Any]], scene: str, label: str) -> dict[str, Any]:
    return objects_of(jointed[scene]["result"])[label]["properties"]


NO_LIMITS = {
    "EnableAngleMin": False,
    "EnableAngleMax": False,
    "EnableLengthMin": False,
    "EnableLengthMax": False,
    "AngleMin": 0.0,
    "AngleMax": 0.0,
    "LengthMin": 0.0,
    "LengthMax": 0.0,
}


@pytest.mark.parametrize(
    "scene", ["lamp-fdm", "lamp-cnc-link", "off-nominal", "moved-parent", "slider-sweep", "nested"]
)
def test_a_jointed_scene_reads_back_as_the_cores_expected_tree(
    jointed: dict[str, dict[str, Any]], scene: str
) -> None:
    found = jointed[scene]
    expected = CadAppDocumentExportOutput.model_validate(found["expected"])
    output = CadAppDocumentExportOutput.model_validate(tree_of(found["result"]["output"]))

    assert found["result"]["coverage"] == {"status": "pass"}
    assert tree_differences(expected, output) == []


def test_the_lamps_joints_hold_a_joint_per_joint_of_its_assembly_and_its_grounded_joints_and_nothing_else(
    jointed: dict[str, dict[str, Any]],
) -> None:
    objects = objects_of(jointed["lamp-fdm"]["result"])
    joints = tomllib.loads((FIXTURES / "lamp-fdm/assembly.toml").read_text())["joint"]

    assert objects["Joints"]["typeId"] == "Assembly::JointGroup"
    assert objects["Joints"]["parent"] == "Assembly"
    assert sorted(label for label, each in objects.items() if each["parent"] == "Joints") == sorted(
        [f"{ident} {joint['type']}" for ident, joint in joints.items()]
        + ["Grounded base", "Grounded upper-link"]
    )


def test_the_lamps_revolute_joint_joins_lmp_0003_to_lmp_0004_at_its_origin_about_its_axis_in_world_coordinates(
    jointed: dict[str, dict[str, Any]],
) -> None:
    """Each frame within 1e-9 mm and 1e-9 rad of the joint at ``origin`` with +Z along ``axis``: as the readback
    reports it, and as the kernel's world placement of each reference's instance composed with the document's own
    ``Placement1`` and ``Placement2``."""
    found = jointed["lamp-fdm"]
    objects = objects_of(found["result"])
    joint = objects["j-003 revolute"]["properties"]
    want = frame_matrix([360, 0, 40], [0, 1, 0], "j-003")
    worlds = kernel_instances(found["scene"])
    held = found["measured"]["document"]["joints"]["j-003 revolute"]

    assert objects["upper-link"]["properties"]["LinkedObject"].startswith("LMP-0003 ")
    assert objects["head"]["properties"]["LinkedObject"].startswith("LMP-0004 ")
    assert (joint["JointType"], joint["Reference1"], joint["Reference2"]) == (
        "Revolute",
        ["upper-link"],
        ["head"],
    )
    assert {name: joint[name] for name in NO_LIMITS} == NO_LIMITS | {
        "EnableAngleMin": True,
        "EnableAngleMax": True,
        "AngleMin": -45.0,
        "AngleMax": 45.0,
    }
    assert (joint["Suppressed"], joint["Detach1"], joint["Detach2"]) == (False, True, True)
    assert frames_agree(want, joint["Frame1"])
    assert frames_agree(want, joint["Frame2"])
    assert frames_agree(want, matrix_product(worlds["upper-link"][1], held[0]))
    assert frames_agree(want, matrix_product(worlds["head"][1], held[1]))


def test_a_joint_of_a_moved_and_turned_parent_has_both_frames_at_its_origin_and_axis_in_the_parents_frame(
    jointed: dict[str, dict[str, Any]],
) -> None:
    """PR #1263 review r1 (P0): ``upper-link`` at [10, 20, 30] turned +90° about +Z puts ``j-003``'s [360, 0, 40]
    about [0, 1, 0], in its frame, at [10, 380, 70] about [-1, 0, 0]: as the readback reports both frames, and as the
    kernel's world placements compose the reopened document's ``Placement1`` and ``Placement2``. A readback of the
    frames at the raw [360, 0, 40] about [0, 1, 0], of the very bytes published, gets no credit."""
    found = jointed["moved-parent"]
    joint = joint_of(jointed, "moved-parent", "j-003 revolute")
    want = frame_matrix([10, 380, 70], [-1, 0, 0], "j-003")
    worlds = kernel_instances(found["scene"])
    held = found["measured"]["document"]["joints"]["j-003 revolute"]
    composed = [
        matrix_product(worlds[path][1], frame)
        for path, frame in zip(("upper-link", "head"), held, strict=True)
    ]
    raw = frame_matrix([360, 0, 40], [0, 1, 0], "j-003")
    output = found["result"]["output"]
    at_raw = {
        **output,
        "objects": [
            each | {"properties": each["properties"] | {"Frame1": raw, "Frame2": raw}}
            if each["label"] == "j-003 revolute"
            else each
            for each in output["objects"]
        ],
    }
    data = found["copy"].read_bytes()

    assert all(frames_agree(want, frame) for frame in (joint["Frame1"], joint["Frame2"], *composed))
    assert frame_turns_agree((want, want), (composed[0], composed[1]))
    assert isinstance(credited(found["expected"], output, data), VerifiedArtifact)
    refused = credited(found["expected"], at_raw, data)
    assert refused.code == "build.document_mismatch"
    assert "j-003 revolute differ" in refused.message


@pytest.mark.parametrize(
    ("mutation", "changed"),
    [("suppress_revolute", {"Suppressed": False}), ("attach_revolute_frame", {"Detach2": True})],
    ids=["suppressed", "frame-2-attached"],
)
def test_a_saved_lamp_whose_revolute_joint_is_suppressed_or_attached_reads_back_as_it_and_gets_no_credit(
    jointed: dict[str, dict[str, Any]], mutation: str, changed: dict[str, bool]
) -> None:
    """PR #1263 review r1 (P1): a real ``lamp-fdm`` FCStd saved and reopened with ``j-003`` suppressed, or its
    second frame attached with the Placement2 it was saved with, keeps every other field of the joint, and the
    core's document stage credits no document of those bytes, though the readback's sha256 is theirs."""
    found = jointed["lamp-fdm"]
    data = (found["mutated"] / mutation / found["copy"].name).read_bytes()
    output = found["measured"]["mutated"][mutation]["output"] | {"sha256": hashlib.sha256(data).hexdigest()}
    expected = CadAppDocumentExportOutput.model_validate(found["expected"])
    restored = {
        **output,
        "objects": [
            each | {"properties": each["properties"] | changed} if each["label"] == "j-003 revolute" else each
            for each in output["objects"]
        ],
    }

    assert tree_differences(expected, CadAppDocumentExportOutput.model_validate(output)) == ["j-003 revolute"]
    assert tree_differences(expected, CadAppDocumentExportOutput.model_validate(restored)) == []
    refused = credited(found["expected"], output, data)
    assert refused.code == "build.document_mismatch"
    assert "j-003 revolute differ" in refused.message


def test_each_fixed_joint_of_the_lamp_is_fixed_and_enables_no_limit(
    jointed: dict[str, dict[str, Any]],
) -> None:
    for label in ("j-007 fixed", "j-008 fixed", "j-009 fixed"):
        joint = joint_of(jointed, "lamp-fdm", label)
        assert joint["JointType"] == "Fixed"
        assert {name: joint[name] for name in NO_LIMITS} == NO_LIMITS


def test_each_occurrence_of_the_lamp_that_no_joint_moves_and_no_other_has_one_grounded_joint(
    jointed: dict[str, dict[str, Any]],
) -> None:
    objects = objects_of(jointed["lamp-fdm"]["result"])
    grounded = sorted(
        each["properties"]["ObjectToGround"]
        for each in objects.values()
        if "ObjectToGround" in each["properties"]
    )

    assert grounded == ["base", "upper-link"]
    assert objects["base"]["properties"]["LinkedObject"].startswith("LMP-0001 ")
    assert objects["upper-link"]["properties"]["LinkedObject"].startswith("LMP-0003 ")


def test_the_lamps_revolute_joint_off_its_nominal_takes_its_range_less_the_nominal(
    jointed: dict[str, dict[str, Any]],
) -> None:
    joint = joint_of(jointed, "off-nominal", "j-003 revolute")

    assert (joint["AngleMin"], joint["AngleMax"]) == (-55.0, 35.0)
    assert (joint["EnableAngleMin"], joint["EnableAngleMax"]) == (True, True)


def test_the_sliders_prismatic_joint_is_a_slider_whose_lengths_are_its_range_less_its_nominal(
    jointed: dict[str, dict[str, Any]],
) -> None:
    joint = joint_of(jointed, "slider-sweep", "j-001 prismatic")

    assert (joint["JointType"], joint["Reference1"], joint["Reference2"]) == (
        "Slider",
        ["rail"],
        ["carriage"],
    )
    assert {name: joint[name] for name in NO_LIMITS} == NO_LIMITS | {
        "EnableLengthMin": True,
        "EnableLengthMax": True,
        "LengthMin": -20.0,
        "LengthMax": 30.0,
    }
    want = frame_matrix(
        [10, -20, 5], [1, 0, 0], "j-001"
    )  # the origin in the frame of the rail, at [10, -20, 5]
    assert frames_agree(want, joint["Frame1"])
    assert frames_agree(want, joint["Frame2"])


@pytest.mark.parametrize("scene", ["lamp-fdm", "slider-sweep", "nested"])
def test_no_link_moves_from_the_pose_of_m4_18_so_the_document_is_not_solved(
    jointed: dict[str, dict[str, Any]], scene: str
) -> None:
    """Each link's Placement is its ``at`` and ``rot``, and each solid's world placement the kernel's, within 1e-9."""
    found = jointed[scene]
    occurrences = {each["id"]: each for each in found["scene"]["occurrences"]}
    expected = {each["label"]: each for each in found["expected"]["objects"]}
    links = {
        label: each for label, each in objects_of(found["result"]).items() if each["typeId"] == "App::Link"
    }

    assert sorted(links) == sorted(occurrences)
    assert all(
        placements_agree(expected[label]["properties"]["Placement"], each["properties"]["Placement"])
        for label, each in links.items()
    )
    assert moved_from_kernel(found["scene"], found["measured"], found["measured"]["document"]) == []


def test_a_joint_from_placed_and_turned_subassemblies_has_its_frames_at_its_origin_about_its_axis_in_its_parent(
    jointed: dict[str, dict[str, Any]],
) -> None:
    """The kernel's world placement of each reference's instance, composed with the document's own ``Placement1``
    and ``Placement2``, puts each joint at its origin about its axis in the frame of its parent instance, composed
    with the kernel's world placement of that instance, and the two frames coincide, though no link sits at the
    identity."""
    found = jointed["nested"]
    worlds = kernel_instances(found["scene"])
    held = found["measured"]["document"]["joints"]
    references = {}
    for joint in found["scene"]["joints"]:
        label = f"{joint['id']} {joint['type']}"
        want = matrix_product(
            worlds[joint["parent"]][1], frame_matrix(joint["origin"], joint["axis"], joint["id"])
        )
        properties = joint_of(jointed, "nested", label)
        references[label] = (properties["Reference1"], properties["Reference2"])
        first = matrix_product(worlds[joint["parent"]][1], held[label][0])
        second = matrix_product(worlds[joint["child"]][1], held[label][1])
        assert frames_agree(want, first), label
        assert frames_agree(want, second), label
        assert frame_turns_agree((want, want), (first, second)), label
        assert frames_agree(want, properties["Frame1"]), label

    assert references == {
        "j-001 revolute": (["arm", "elbow", "pin"], ["twin"]),
        "j-002 prismatic": (["arm", "rail_sub Rail", "rail"], ["slide"]),
        "j-003 fixed": (["arm2", "plate"], ["base"]),
    }
    assert (
        joint_of(jointed, "nested", "j-001 revolute")["AngleMin"],
        joint_of(jointed, "nested", "j-001 revolute")["AngleMax"],
    ) == (-35.0, 55.0)
    assert (
        joint_of(jointed, "nested", "j-002 prismatic")["LengthMin"],
        joint_of(jointed, "nested", "j-002 prismatic")["LengthMax"],
    ) == (-2.0, 8.0)


def refused_by_provider(tmp_path: Path, body: dict[str, Any]) -> tuple[dict[str, Any], Path]:
    """The shipped provider's result for ``body`` and the document's destination below the call's ``outDir``."""
    kit = Kit(
        command=command(),
        scratch=(tmp_path / "kit").resolve(),
        env=provider_environment([FREECAD_ENVIRONMENT_VARIABLE]),
        manifest=load_manifest(SHIPPED),
        inputs={METHOD: {"call": body}},
    )
    kit.scratch.mkdir(parents=True)
    with kit.ready() as (session, _):
        params = kit.hook_params(session, METHOD)
        result = kit.checked_call(session, METHOD, params).message["result"]
        target = document_path(params["outDir"], body["project"])
        published = target.exists()
    assert not published
    return result, target


def test_the_nested_slider_whose_two_ends_are_in_one_moving_part_is_refused_by_the_provider(
    twin_step: Path, tmp_path: Path
) -> None:
    """PR #1263 review r1 (P0): 8be01da4's nested scene. FreeCAD 1.1.4 takes a reference's first object as the part
    it moves, ``arm`` for both ``arm/plate`` and ``arm/rail``, so ``j-002`` would join ``arm`` to itself: the
    provider is ``unknown`` naming it, lists no artifact and publishes no FCStd."""
    result, _ = refused_by_provider(tmp_path, inside_one_part(twin_step))

    assert result["coverage"] == {
        "status": "unknown",
        "reason": "the joint j-002 joins arm/plate to arm/rail, both in arm, the one part FreeCAD would move for "
        "each end",
    }
    assert result.get("artifacts", []) == []
    assert "output" not in result


def test_a_joint_that_moves_one_instance_of_a_definition_placed_twice_is_refused_by_the_provider(
    twin_step: Path, tmp_path: Path
) -> None:
    """PR #1263 review r1 (P0): ``arm_sub`` is placed by ``arm`` and ``arm2``, and only ``arm/pin`` is named as a
    child. ``arm2/pin`` would have no grounding of its own, so the provider refuses the export."""
    body = lamp_scene(twin_step)
    body["joints"] = [JOINT | {"id": "j-001", "type": "fixed", "parent": "base", "child": "arm/elbow/pin"}]

    result, _ = refused_by_provider(tmp_path, body)

    assert result["coverage"]["status"] == "unknown"
    assert result["coverage"]["reason"].startswith(
        "the joint j-001 moves arm/elbow/pin, inside arm, which FreeCAD"
    )
    assert result.get("artifacts", []) == []


def held_by(objects: dict[str, dict[str, Any]], holder: str) -> list[str]:
    return sorted(label for label, each in objects.items() if each["parent"] == holder)


def test_the_lamps_make_buy_and_existing_groups_hold_its_hidden_app_parts_by_supply(
    jointed: dict[str, dict[str, Any]],
) -> None:
    """M4.20 under FreeCAD 1.1.4: each App::Part of ``lamp-fdm`` is in exactly one group and hidden."""
    objects = objects_of(jointed["lamp-fdm"]["result"])
    parts = {label: each for label, each in objects.items() if each["typeId"] == "App::Part"}

    assert {label: held_by(objects, label) for label in ("Make", "Buy", "Existing")} == {
        "Make": ["LMP-0001 Base plate and pivot boss", "LMP-0004 Lamp head housing"],
        "Buy": [
            "LMP-0008 Bushing SPIROL CMPL 4 X 8 EK CL8000",
            "LMP-0009 Bushing SPIROL CMPL 4 X 6 EK CL8100",
            "LMP-0010 Heat-set insert M10x1 x 12.7 OD 12.6",
        ],
        "Existing": ["LMP-0003 Upper link"],
    }
    assert {each["parent"] for each in parts.values()} == {"Make", "Buy", "Existing"}
    assert [each["properties"]["Visibility"] for each in parts.values()] == [False] * 6
    # the independent probe's own enumeration of every Group list: the reader reports one parent and could not name
    # a second holder, so the reader's ``parent`` alone cannot show that there is only one
    holders = jointed["lamp-fdm"]["measured"]["document"]["holders"]
    assert {label: holders[label] for label in parts} == {
        label: [each["parent"]] for label, each in parts.items()
    }
    assert all(len(held) == 1 for label, held in holders.items() if label in parts)
    # FreeCAD's JointGroup also lists each of its joints under the Assembly (M4.19); no other object has two holders
    twice = {label: held for label, held in holders.items() if len(held) > 1}
    assert twice.keys() == set(held_by(objects, "Joints"))
    assert all(held == ["Assembly", "Joints"] for held in twice.values())


def test_the_cnc_lamps_upper_link_is_in_make_and_its_existing_group_is_present_and_empty(
    jointed: dict[str, dict[str, Any]],
) -> None:
    objects = objects_of(jointed["lamp-cnc-link"]["result"])

    assert objects["LMP-0003 Upper link"]["parent"] == "Make"
    assert objects["Existing"]["typeId"] == "App::DocumentObjectGroup"
    assert held_by(objects, "Existing") == []


def test_the_lamps_construction_holds_a_hidden_frame_per_joint_at_the_joints_frame_and_nothing_else(
    jointed: dict[str, dict[str, Any]],
) -> None:
    objects = objects_of(jointed["lamp-fdm"]["result"])
    frames = held_by(objects, "Construction")

    assert objects["Construction"]["properties"] == {"Visibility": False}
    assert frames == ["j-003 frame", "j-007 frame", "j-008 frame", "j-009 frame"]
    assert {objects[label]["typeId"] for label in frames} == {"App::Placement"}
    assert [objects[label]["properties"]["Visibility"] for label in frames] == [False] * 4
    holders = jointed["lamp-fdm"]["measured"]["document"]["holders"]
    assert {label: holders[label] for label in frames} == {label: ["Construction"] for label in frames}
    assert frames_agree(
        frame_matrix([360, 0, 40], [0, 1, 0], "j-003"), objects["j-003 frame"]["properties"]["Placement"]
    )
    for frame, joint in zip(
        frames, ["j-003 revolute", "j-007 fixed", "j-008 fixed", "j-009 fixed"], strict=True
    ):
        assert frames_agree(objects[joint]["properties"]["Frame1"], objects[frame]["properties"]["Placement"])


@pytest.mark.parametrize("scene", ["lamp-fdm", "lamp-cnc-link", "nested"])
def test_every_label_of_the_saved_document_is_its_own_and_none_carries_a_suffix_freecad_added(
    jointed: dict[str, dict[str, Any]], scene: str
) -> None:
    """The readback's Labels are the core's expected ones, each once: none is a Label FreeCAD renamed."""
    labels = [each["label"] for each in jointed[scene]["result"]["output"]["objects"]]

    assert len(labels) == len(set(labels))
    assert labels == [each["label"] for each in jointed[scene]["expected"]["objects"]]


def test_a_part_titled_so_that_its_app_part_has_its_solids_label_is_refused_by_the_provider(
    built: tuple[Path, Path], tmp_path: Path
) -> None:
    """C-46: FreeCAD 1.1.4 renames the second ``LMP-0004 solid`` to ``LMP-0004 solid001``, so the provider is
    ``unknown`` and publishes nothing, as the core refuses the same scene before any request."""
    body = fixture_scene(FIXTURES / "lamp-fdm", built[1])
    body["parts"] = [
        part | {"title": "solid"} if part["pn"] == "LMP-0004" else part for part in body["parts"]
    ]

    result, _ = refused_by_provider(tmp_path, body)

    assert result["coverage"] == {
        "status": "unknown",
        "reason": "'LMP-0004 solid' can't be the Label of its object, because FreeCAD gave it "
        "'LMP-0004 solid001': another object has it",
    }
    assert result.get("artifacts", []) == []
