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

The document builder's tests (M4.18a) export one scene of three parts, whose STEPs the kernel provider exported
(``providers/kernel``'s conformance geometry and its mixed-kernel fixture), with a subassembly nested in another and
placed twice. They read the saved document back, with the hook's own readback and with a ``freecadcmd`` of their own for
the solids' volumes, and compare the tree with the one the core expects (``benchhand_core.freecad.document_tree``).
"""

from __future__ import annotations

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
from benchhand_contracts.models.provider.protocol_schema import CadAppDocumentExportInput
from benchhand_core.freecad.document_tree import expected_document_tree
from benchhand_core.freecad.environment import FreecadEnvironment, build_freecad_environment
from benchhand_core.freecad.workspace import checkout_wheels
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.environments.freecad import FREECAD_ENVIRONMENT_VARIABLE
from benchhand_provider.conformance import load_manifest, run_conformance
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment
from freecad_stand_in import (
    WAIT,
    FoundFreeCAD,
    host_over,
    make_stand_in,
    private_state,  # noqa: F401 - an autouse fixture: the host's state and cache stay in the test's folder
)

REPO = Path(__file__).resolve().parents[3]
BUILTIN = REPO / "packages/benchhand-core/src/benchhand_core/providers/builtin/freecad"
SHIPPED = BUILTIN / "benchhand-provider.toml"
METHOD = "cad-app/document-export"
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

    assert result["coverage"] == {"status": "pass"}
    assert result["nondeterministic"] is True
    assert [(each["path"], each["role"]) for each in result["artifacts"]] == [(str(document), "document")]
    assert "Document.xml" in names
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
                "properties": {"Visibility": True},
            },
            {
                "label": "CUB-0001 Cube",
                "typeId": "App::Part",
                "parent": None,
                "properties": {"Visibility": False},
            },
            {
                "label": "CUB-0001 solid",
                "typeId": "Part::Feature",
                "parent": "CUB-0001 Cube",
                "properties": {"Visibility": True},
            },
            {
                "label": "cube",
                "typeId": "App::Link",
                "parent": "Assembly",
                "properties": {
                    "Visibility": True,
                    "LinkedObject": "CUB-0001 Cube",
                    "Placement": [
                        1.0,
                        0.0,
                        0.0,
                        0.0,
                        0.0,
                        1.0,
                        0.0,
                        0.0,
                        0.0,
                        0.0,
                        1.0,
                        0.0,
                        0.0,
                        0.0,
                        0.0,
                        1.0,
                    ],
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
        ("CUB-0001 Cube", "App::Part", None),
        ("CUB-0001 solid", "Part::Feature", "CUB-0001 Cube"),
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


def occurrence(id_: str, at: list[float], axis: list[float], deg: float, **fields: Any) -> dict[str, Any]:
    return {"id": id_, "at": at, "rot": {"axis": axis, "deg": deg}, "role": "product"} | fields


def lamp_scene() -> dict[str, Any]:
    """Three parts, an Arm subassembly placed twice with an Elbow nested in it, and a part at the top."""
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
        ],
        "subassemblies": [
            {"id": "arm_sub", "title": "Arm"},
            {"id": "elbow_sub", "title": "Elbow", "parent": "arm_sub"},
        ],
        "occurrences": [
            occurrence("base", [0, 0, 0], [0, 0, 1], 0, pn="BOX-0001"),
            occurrence("arm", [160, -11.005, 40], [1, 0, 0], 90, sub="arm_sub"),
            occurrence("arm2", [0, 100, 0], [0, 0, 1], 30, sub="arm_sub"),
            occurrence("plate", [1, 2, 3], [0, 0, 1], 0, pn="HOL-0001", parent="arm_sub"),
            occurrence("elbow", [10, 0, 0], [0, 2, 0], 45, sub="elbow_sub", parent="arm_sub"),
            occurrence("pin", [0, 0, 5], [0, 0, 1], 0, pn="BD-0001", parent="elbow_sub"),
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
import FreeCAD
import Part

steps = {steps!r}
document = FreeCAD.openDocument({document!r})
found = {{"label": document.Label}}
found["step"] = {{pn: sum(solid.Volume for solid in Part.read(path).Solids) for pn, path in steps.items()}}
found["solid"] = {{
    each.Label: each.Shape.Volume for each in document.Objects if each.TypeId == "Part::Feature"
}}
with open({out!r}, "w") as handle:
    json.dump(found, handle)
"""


@pytest.fixture(scope="module")
def lamp(built: tuple[Path, Path], tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Two exports of ``lamp_scene`` through the shipped provider: each result, and the measures of the first
    document, which a ``freecadcmd`` of its own opened."""
    assert FREECADCMD is not None
    root = tmp_path_factory.mktemp("lamp")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(FREECAD_ENVIRONMENT_VARIABLE, str(built[0]))
        results = [export(root / name, lamp_scene()) for name in ("first", "second")]
    script, out = root / "measure.py", root / "measure.json"
    script.write_text(
        MEASURE.format(
            steps={pn: str(path) for pn, path in KERNEL_STEPS.items()},
            document=str(results[0][1]),
            out=str(out),
        )
    )
    subprocess.run([FREECADCMD, str(script)], check=True, capture_output=True, cwd=root, timeout=120)
    return {"results": [result for result, _ in results], "measured": json.loads(out.read_text())}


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
    """The paths where two trees differ: numbers by 1e-9, as the design's tolerance for a placement, all else exactly."""
    left, right = flat(expected), flat(actual)
    found = sorted(set(left) ^ set(right))
    for path in sorted(set(left) & set(right)):
        a, b = left[path], right[path]
        same = (
            math.isclose(a, b, rel_tol=0, abs_tol=1e-9)
            if isinstance(a, float) and isinstance(b, float)
            else a == b
        )
        if not same:
            found.append(path)
    return found


def objects_of(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {each["label"]: each for each in result["output"]["objects"]}


def test_the_document_is_labelled_with_the_project_and_its_root_holds_one_assembly(
    lamp: dict[str, Any],
) -> None:
    found = objects_of(lamp["results"][0])
    roots = [(label, each["typeId"]) for label, each in found.items() if each["parent"] is None]

    assert lamp["results"][0]["output"]["label"] == "lamp-fdm"
    assert lamp["measured"]["label"] == "lamp-fdm"
    assert sorted(roots) == [
        ("Assembly", "Assembly::AssemblyObject"),
        ("BD-0001 Pin", "App::Part"),
        ("BOX-0001 Base box", "App::Part"),
        ("HOL-0001 Holed plate", "App::Part"),
    ]


def test_each_part_number_has_one_app_part_labelled_with_its_title_that_holds_its_solid(
    lamp: dict[str, Any],
) -> None:
    found = objects_of(lamp["results"][0])

    assert {
        label: (each["typeId"], each["parent"])
        for label, each in found.items()
        if "solid" in label or each["typeId"] == "App::Part"
    } == {
        "BD-0001 Pin": ("App::Part", None),
        "BD-0001 solid": ("Part::Feature", "BD-0001 Pin"),
        "BOX-0001 Base box": ("App::Part", None),
        "BOX-0001 solid": ("Part::Feature", "BOX-0001 Base box"),
        "HOL-0001 Holed plate": ("App::Part", None),
        "HOL-0001 solid": ("Part::Feature", "HOL-0001 Holed plate"),
    }
    assert [
        found[label]["properties"]["Visibility"] for label in ("BOX-0001 Base box", "BOX-0001 solid")
    ] == [False, True]


def test_a_solid_has_the_volume_of_its_step_within_one_thousandth_of_a_percent(lamp: dict[str, Any]) -> None:
    measured = lamp["measured"]

    assert {
        pn: measured["solid"][f"{pn} solid"] / volume - 1 for pn, volume in measured["step"].items()
    } == pytest.approx({"BD-0001": 0, "BOX-0001": 0, "HOL-0001": 0}, abs=1e-5)
    assert measured["step"]["BOX-0001"] > 0


def test_a_solid_reads_back_the_name_and_density_of_its_parts_material(lamp: dict[str, Any]) -> None:
    found = objects_of(lamp["results"][0])

    assert found["BOX-0001 solid"]["properties"]["Material"]["name"] == "PETG"
    assert found["BOX-0001 solid"]["properties"]["Material"]["density_g_cm3"] == pytest.approx(
        1.27, abs=1e-12
    )
    assert found["BD-0001 solid"]["properties"]["Material"]["name"] == "Steel"
    assert found["BD-0001 solid"]["properties"]["Material"]["density_g_cm3"] == pytest.approx(7.85, abs=1e-12)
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
    }


def test_a_links_placement_is_its_at_and_rot_within_1e_9(lamp: dict[str, Any]) -> None:
    found = objects_of(lamp["results"][0])
    placed = {
        label: each["properties"]["Placement"]
        for label, each in found.items()
        if each["typeId"] == "App::Link"
    }

    assert placed == {
        "base": pytest.approx([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1], abs=1e-9),
        "arm": pytest.approx([1, 0, 0, 160, 0, 0, -1, -11.005, 0, 1, 0, 40, 0, 0, 0, 1], abs=1e-9),
        "arm2": pytest.approx(
            [math.sqrt(3) / 2, -0.5, 0, 0, 0.5, math.sqrt(3) / 2, 0, 100, 0, 0, 1, 0, 0, 0, 0, 1], abs=1e-9
        ),
        "plate": pytest.approx([1, 0, 0, 1, 0, 1, 0, 2, 0, 0, 1, 3, 0, 0, 0, 1], abs=1e-9),
        "elbow": pytest.approx(
            [HALF_ROOT, 0, HALF_ROOT, 10, 0, 1, 0, 0, -HALF_ROOT, 0, HALF_ROOT, 0, 0, 0, 0, 1], abs=1e-9
        ),
        "pin": pytest.approx([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 5, 0, 0, 0, 1], abs=1e-9),
    }


def test_each_subassembly_is_an_assembly_labelled_with_its_id_and_title_inside_its_parents(
    lamp: dict[str, Any],
) -> None:
    found = objects_of(lamp["results"][0])

    assert {
        label: (each["typeId"], each["parent"])
        for label, each in found.items()
        if "_sub" in label and each["typeId"] != "App::Link"
    } == {
        "arm_sub Arm": ("Assembly::AssemblyObject", "Assembly"),
        "elbow_sub Elbow": ("Assembly::AssemblyObject", "arm_sub Arm"),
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


def test_the_read_back_tree_equals_the_cores_expected_tree(lamp: dict[str, Any]) -> None:
    expected = expected_document_tree(CadAppDocumentExportInput.model_validate(lamp_scene()))

    assert (
        differences(
            expected.model_dump(mode="json", by_alias=True, exclude_unset=True), lamp["results"][0]["output"]
        )
        == []
    )


def test_two_exports_of_one_scene_give_equal_trees(lamp: dict[str, Any]) -> None:
    first, second = (result["output"] for result in lamp["results"])

    assert differences(first, second) == []
    assert first["objects"]
