# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``cad-app/document-export`` under the real FreeCAD 1.1.4 (design-v8.7 §22, M4.17; O26).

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
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import threading
import tomllib
import zipfile
from pathlib import Path
from typing import Any

import pytest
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
        "objects": [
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
        ("CUB-0001 Cube", "App::Part", None),
        ("CUB-0001 solid", "Part::Feature", "CUB-0001 Cube"),
    ]
