# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD provider from a release candidate's own artifacts, installed outside this checkout, under the real
FreeCAD 1.1.4 (spec 015, FR-060; bead bhn-rz58t; docs/release/candidates.md, Install a candidate).

A copy of the checkout is stamped and built as release-candidate.yml does it: ``release_gate stamp`` and ``uv build
--all-packages``. The stamp pins benchhand-contracts, benchhand-freecad and benchhand-provider in the FreeCAD lock at
the candidate's version and the sha256 of each wheel, and no index has them. The host wheels go into a fresh venv
outside the checkout, with fresh uv and benchhand caches, so ``source_checkout()`` is None and no checkout wheel
stands in for a pin. The installed host's edge then builds the ``freecad`` environment, which skips the uv sync and
installs the lock into ``site/`` with FreeCAD's own installer, and calls ``cad-app/document-export`` on a box STEP:

- without ``BENCHHAND_WHEELHOUSE`` the build can't find the stamped pins, so the call fails as
  ``provider-environment-failed`` and the cache holds no finished environment;
- with it naming the downloaded wheel folder, the installer takes the pins from there by their sha256, the hook
  passes and its document is a readable ``.FCStd`` that FreeCAD read back.

It needs FreeCAD 1.1.4's ``freecadcmd``, which ``FREECADCMD`` or ``PATH`` names, and skips without it, as the other
real-FreeCAD tests do; freecad-qualification.yml runs it on each platform. The builds and the installs make it a
``wheel`` test.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any

import pytest
from _rc_wheels import UV, copy_sources, install_host, ok_in, outside_env, stamp_and_build
from release_gate.dist import FREECAD_PINS, check_freecad_dist

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.3.0rc1"
FREECAD_VERSION = "FreeCAD 1.1.4"
BOX = ROOT / "providers" / "kernel" / "conformance" / "geometry" / "box.step"
"""A box STEP the kernel provider exported: the one part of the scene the hook exports."""
MARKER = "benchhand-environment.json"
"""The marker a finished environment holds (``providers/environments/store.py``, ``MARKER_FILE``)."""
EXPORT = """
import json, sys
from pathlib import Path
from benchhand.cli.edge import Host, build_edge
from benchhand_core.freecad.workspace import source_checkout
from benchhand_core.middleware.step import ToolReport

project = Path.cwd()
out = project / "out"
scene = {
    "project": "box",
    "version": {"name": "0.1.0", "commit": "0" * 40},
    "parts": [{"pn": "BOX-0001", "title": "Box", "supply": "make", "step": str(project / "box.step")}],
    "subassemblies": [],
    "occurrences": [
        {"id": "box", "pn": "BOX-0001", "at": [0, 0, 0], "rot": {"axis": [0, 0, 1], "deg": 0}, "role": "product"}
    ],
    "joints": [],
}
edge = build_edge(None, Host.current())
host = edge.providers
report = ToolReport(edge.context())
inputs = host.open_inputs(report, ["freecad"])
params = {"projectRoot": str(project), "outDir": str(out), "input": scene}
try:
    with host.lease("freecad", report=report, inputs=inputs) as lease:
        outcome = lease.call("cad-app/document-export", params).result(1800)
finally:
    host.close()
failure = outcome.failure
saved = []
for each in outcome.artifacts:
    copy = Path(sys.argv[1]) / Path(each.name).name
    copy.write_bytes(each.data)
    saved.append(str(copy))
print(json.dumps({
    "checkout": None if source_checkout() is None else str(source_checkout()),
    "failure": None if failure is None else [failure.diagnostic, failure.code, str(failure)],
    "coverage": outcome.coverage,
    "objects": None if outcome.result is None else [
        [each["label"], each["typeId"], each["parent"]] for each in outcome.result["output"]["objects"]
    ],
    "artifacts": [[each.name, each.role] for each in outcome.artifacts],
    "saved": saved,
}))
"""
"""What the installed host runs from the project folder: the edge's own provider host, a lease on freecad over the
call's opened inputs, and one document export, printed as JSON, with each artifact's bytes saved in ``argv[1]``."""


def real_freecadcmd() -> Path | None:
    """The FreeCAD 1.1.4 ``freecadcmd`` that ``FREECADCMD`` or ``PATH`` names, or None."""
    named = os.environ.get("FREECADCMD") or shutil.which("freecadcmd")
    if not named:
        return None
    try:
        printed = subprocess.run(
            [named, "--version"], capture_output=True, text=True, timeout=60, check=False
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(named).resolve() if printed.startswith(FREECAD_VERSION) else None


FREECADCMD = real_freecadcmd()
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.skipif(FREECADCMD is None, reason="needs FreeCAD 1.1.4's freecadcmd"),
    pytest.mark.skipif(UV is None, reason="needs uv"),
]


def _export(venv: Path, env: dict[str, str], project: Path, saved: Path) -> dict[str, Any]:
    """The installed host's document export from ``project``, with ``env`` as its whole environment."""
    saved.mkdir()
    script = project.parent / "script" / "export.py"
    script.parent.mkdir(exist_ok=True)
    script.write_text(EXPORT, encoding="utf-8")
    printed = ok_in(project, env, venv / "bin" / "python", script, saved)
    return json.loads(printed.strip().splitlines()[-1])


def _finished(cache: Path) -> list[Path]:
    """The finished environments of the benchhand cache ``cache``: each folder of ``envs`` with its marker."""
    return sorted(path.parent for path in (cache / "envs").glob(f"*/{MARKER}"))


def test_an_installed_candidate_builds_freecad_from_the_downloaded_wheelhouse_and_exports_a_document(
    tmp_path: Path,
) -> None:
    assert UV is not None and FREECADCMD is not None
    assert not tmp_path.resolve().is_relative_to(ROOT)
    root, dist = tmp_path / "root", tmp_path / "wheels"
    root.mkdir()
    copy_sources(root)
    stamp_and_build(root, dist, VERSION)
    assert check_freecad_dist(dist, VERSION) == []

    folders = ("uv-cache", "benchhand-cache", "config", "state", "data", "freecad-root")
    caches = {name: tmp_path / name for name in folders}
    without = {
        **outside_env(),
        "UV_CACHE_DIR": str(caches["uv-cache"]),
        "UV_NO_CONFIG": "1",
        "XDG_CONFIG_HOME": str(caches["config"]),
        "XDG_DATA_HOME": str(caches["data"]),
        "BENCHHAND_CACHE_DIR": str(caches["benchhand-cache"]),
        "BENCHHAND_STATE_DIR": str(caches["state"]),
        # An empty managed folder: FREECADCMD names the FreeCAD.
        "BENCHHAND_FREECAD_ROOT": str(caches["freecad-root"]),
        "FREECADCMD": str(FREECADCMD),
    }
    venv = install_host(tmp_path, without, dist)
    project = tmp_path / "project"
    (project / "design").mkdir(parents=True)
    (project / "out").mkdir()
    shutil.copyfile(BOX, project / "box.step")

    refused = _export(venv, without, project, tmp_path / "refused")
    assert refused["checkout"] is None
    assert refused["failure"] is not None
    assert refused["failure"][:2] == ["provider-environment-failed", "infra.provider.environment_failed"]
    assert (refused["artifacts"], _finished(caches["benchhand-cache"])) == ([], [])

    found = _export(venv, {**without, "BENCHHAND_WHEELHOUSE": str(dist)}, project, tmp_path / "saved")
    assert found["checkout"] is None
    assert found["failure"] is None, found["failure"]
    assert found["coverage"] == "pass"
    assert found["artifacts"] == [["cad/box.FCStd", "document"]]
    assert found["objects"] == [
        ["Assembly", "Assembly::AssemblyObject", None],
        ["BOX-0001 Box", "App::Part", "Make"],
        ["BOX-0001 solid", "Part::Feature", "BOX-0001 Box"],
        ["Buy", "App::DocumentObjectGroup", None],
        ["Construction", "App::DocumentObjectGroup", None],
        ["Existing", "App::DocumentObjectGroup", None],
        ["Grounded box", "App::FeaturePython", "Joints"],
        ["Joints", "Assembly::JointGroup", "Assembly"],
        ["Make", "App::DocumentObjectGroup", None],
        ["box", "App::Link", "Assembly"],
    ]
    (document,) = found["saved"]
    with zipfile.ZipFile(document) as archive:
        assert "Document.xml" in archive.namelist()
    (environment,) = _finished(caches["benchhand-cache"])
    installed = {path.name for path in environment.glob("site/*.dist-info")}
    assert {f"{name.replace('-', '_')}-{VERSION}.dist-info" for name in FREECAD_PINS} <= installed
    # No checkout wheel took a pin's place.
    assert not (caches["benchhand-cache"] / "workspace-wheels").exists()
