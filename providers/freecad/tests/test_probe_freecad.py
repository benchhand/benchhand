# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand freecad probe`` on a real FreeCAD of the version ``FREECAD_VERSION`` names (``tools/ci/freecad_real.py``;
spec 015, FR-037; bead bhn-3ed7c).

A host without that FreeCAD, or without ``uv``, skips them, as CI's pull request runners do. The probe runs its one job
in the built ``freecad`` environment, as the document export does, and answers with an ``env/freecad-probe`` report that
holds the version, the Python, each module the export imports and a document round trip that was saved, closed, opened
again and read back. They are marked ``wheel``, as the other real-FreeCAD tests are.
"""

from __future__ import annotations

import shutil
import threading
import tomllib
from pathlib import Path
from typing import Any

import pytest
from benchhand_cad_app_freecad.probe import PLACE_VARIABLE, STATUS_VARIABLE, VERSION_VARIABLE, probe
from benchhand_contracts import violations
from benchhand_contracts.models.provider.protocol_schema import CliRunParams, Status
from benchhand_contracts.schema_ids import contract_id
from benchhand_core.freecad.environment import FreecadEnvironment, build_freecad_environment
from benchhand_core.freecad.workspace import checkout_wheels
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_provider import Context
from benchhand_provider.context import Request
from freecad_real import real_freecadcmd, wanted_version
from freecad_stand_in import private_state  # noqa: F401 - an autouse fixture
from repo_support import CHECKOUT

BUILTIN = CHECKOUT / "packages/benchhand-core/src/benchhand_core/providers/builtin/freecad"
SHIPPED = BUILTIN / "benchhand-provider.toml"
REPORT = contract_id("env/freecad-probe.schema.json")
VERSION = wanted_version()
UV = shutil.which("uv")
_FOUND = real_freecadcmd(VERSION)
FREECADCMD = _FOUND.resolve() if _FOUND else None
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.skipif(
        FREECADCMD is None, reason=f"needs the freecadcmd of FreeCAD {VERSION or 'FREECAD_VERSION'}"
    ),
    pytest.mark.skipif(UV is None, reason="needs uv"),
]


@pytest.fixture(scope="module")
def environment(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The built ``freecad`` environment of the shipped manifest, as the host builds it."""
    assert FREECADCMD is not None and UV is not None
    root = tmp_path_factory.mktemp("freecad")
    builder = EnvironmentBuilder(UV, root / "cache")
    sha256 = tomllib.loads(SHIPPED.read_text())["environment"]["lock"]["sha256"]
    lock = (BUILTIN / "requirements.lock").read_bytes()
    wheels = checkout_wheels(builder, lock, sha256, cancel=threading.Event(), checkout=CHECKOUT)
    request = FreecadEnvironment("freecad", FREECADCMD, VERSION, lock, sha256, workspace_wheels=wheels)
    return build_freecad_environment(builder, request).path


@pytest.fixture(autouse=True)
def freecadcmd_named(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Name the real ``freecadcmd`` as the host does for its provider, after ``private_state`` cleared the variable:
    the job runner reads ``FREECADCMD`` from the provider's own environment."""
    request.getfixturevalue("private_state")  # first, so its clearing of FREECADCMD comes before this
    assert FREECADCMD is not None
    monkeypatch.setenv("FREECADCMD", str(FREECADCMD))


def probed(environment: Path, tmp_path: Path, status: str | None) -> tuple[Status, dict[str, Any]]:
    """One probe call under the selection the host would hand over, with ``status`` for the version."""
    assert FREECADCMD is not None
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    held = {"FREECADCMD": str(FREECADCMD), PLACE_VARIABLE: "environment", VERSION_VARIABLE: str(VERSION)} | (
        {} if status is None else {STATUS_VARIABLE: status}
    )
    params = CliRunParams.model_validate(
        {"projectRoot": str(tmp_path), "outDir": str(out_dir), "input": {"command": "probe", "args": []}}
    )
    ctx = Context(Request(1, out_dir, frozenset(), threading.Event()), lambda _method, _params: None)
    answer = probe(environment, held)(params, ctx)
    assert isinstance(answer.output, dict)
    assert list(out_dir.iterdir()) == []  # FR-038: the probe leaves nothing in the request's outDir
    return answer.coverage.status, answer.output


def test_a_supported_freecad_is_supported_with_its_version_python_modules_and_round_trip(
    environment: Path, tmp_path: Path
) -> None:
    status, report = probed(environment, tmp_path, "supported")

    assert violations(REPORT, report) == []
    assert status is Status.pass_
    assert report["verdict"] == "supported"
    assert report["version"] == VERSION
    assert report["python"].count(".") == 2
    assert report["modules"] == dict.fromkeys(
        ("Part", "TechDraw", "Assembly", "JointObject", "UtilsAssembly"), True
    )
    assert report["round_trip"] is True
    assert report["found_via"] == "environment"
    assert {"version", "python", "location"} <= {fact["name"] for fact in report["facts"]}


def test_an_unlisted_freecad_is_unknown_whatever_the_job_found(environment: Path, tmp_path: Path) -> None:
    status, report = probed(environment, tmp_path, "unlisted")

    assert violations(REPORT, report) == []
    assert status is Status.unknown
    assert report["verdict"] == "unknown"
    assert (
        report["round_trip"] is True
    )  # the job ran and found everything, and the verdict still isn't a pass


def test_a_selection_with_no_status_fails_closed_as_unlisted(environment: Path, tmp_path: Path) -> None:
    _status, report = probed(environment, tmp_path, None)

    assert report["verdict"] == "unknown"
    assert report["version_status"] == "unlisted"
