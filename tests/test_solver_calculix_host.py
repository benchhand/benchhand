# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The solver-calculix provider, started by the real provider host from its shipped manifest (bead bhn-ni4ib.30).

The provider's own suite starts the already-installed provider under the conformance kit, so it never reads the
manifest's lock. Here a user runs ``benchhand solver-calculix probe`` in a project of theirs, with this checkout's
``benchhand``: the CLI's edge (``Host.current()``, given no built-in folder) finds the manifest built-in, in
``benchhand_core``'s built-in folder at the path its ``CHECKOUT_PROVIDERS`` entry names, reads it and its lock as
shipped, builds the environment with the real ``uv`` (the provider
and benchhand's two packages it needs from wheels built from this checkout, the rest from the lock's hashed pins),
starts ``python -m benchhand_solver_calculix`` from it and calls its ``probe`` entry. Stand-in ``gmsh`` and ``ccx``
programs on PATH are the only fakes, except in the last test, which has none: it runs the real tools of a real
FreeCAD install.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import main
from benchhand_core.env.solvers import pinned_installs
from benchhand_core.freecad.host import Host
from freecad_real import bundled_tools, wanted_version


def _stand_in(folder: Path, name: str, output: str) -> None:
    path = folder / name
    path.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.write({output!r})\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _user(root: Path, monkeypatch: pytest.MonkeyPatch, freecad: Path) -> Path:
    """A project of the user's, the working folder, with their folders and the environment cache in ``root``, all
    fresh, and ``freecad`` as the folder of the FreeCAD installs. The user's file is left as it is, so nothing lists
    the manifest."""
    project = root / "project"
    project.mkdir(parents=True)
    (project / "benchhand.toml").write_text(
        '[project]\ntitle = "Lamp"\n', encoding="utf-8"
    )  # benchhand.toml marks a project (design-v8.7 §1)
    monkeypatch.setenv("HOME", str(root / "home"))
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(root / "home" / name.lower()))
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(root / "cache"))
    monkeypatch.setenv("BENCHHAND_FREECAD_ROOT", str(freecad))
    for name in ("BENCHHAND_STATE_DIR", "BENCHHAND_WHEELHOUSE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(project)
    return project


def _probe(capsys: pytest.CaptureFixture[str]) -> Any:
    """The JSON envelope of ``benchhand solver-calculix probe``, run through the CLI as the user runs it."""
    assert shutil.which("uv") is not None, "the host test needs uv on PATH"
    code = 0
    try:
        main(["solver-calculix", "probe", "--json"])
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    envelope = json.loads(capsys.readouterr().out)
    # Both tools run and report a version the provider accepts, so the probe is ready: coverage pass, exit 0.
    assert (code, envelope["status"], envelope["verdict"]) == (0, "ok", "pass"), envelope["findings"]
    assert envelope["payload"]["output"]["verdict"] == "ready"
    inputs = {(each.get("root"), each["path"]) for each in envelope["provenance"]["inputs"]}
    assert {
        ("package", "providers/builtin/solver-calculix/benchhand-provider.toml"),
        ("package", "providers/builtin/solver-calculix/requirements.txt"),
    } <= inputs
    return envelope


def test_the_checkout_cli_starts_the_provider_from_its_shipped_manifest_and_lock_and_probe_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tools = tmp_path / "tools"
    tools.mkdir()
    _stand_in(tools, "gmsh", "5.0.0\n")
    _stand_in(tools, "ccx", "\n  This is Version 2.24\n")
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    _user(tmp_path, monkeypatch, tmp_path / "freecad")
    envelope = _probe(capsys)
    needs = {need["name"]: need for need in envelope["payload"]["output"]["needs"]}
    assert {name: need["version"] for name, need in needs.items()} == {"gmsh": "5.0.0", "ccx": "2.24"}
    kept = {path.name.split("-")[0] for path in (tmp_path / "cache" / "workspace-wheels").rglob("*.whl")}
    assert kept == {"benchhand_contracts", "benchhand_provider", "benchhand_solver_calculix"}


@pytest.mark.wheel
@pytest.mark.skipif(
    not pinned_installs(Host.current())[0],
    reason="needs a managed FreeCAD install, which has gmsh and ccx",
)
def test_the_checkout_cli_starts_the_provider_and_it_runs_the_real_gmsh_and_ccx_of_the_managed_freecad(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The gmsh and ccx that the bundle of the FreeCAD ``FREECAD_VERSION`` names ships (``freecad_real.BUNDLED_TOOLS``):
    whatever PATH holds, the provider takes them first, from beside the install's ``freecadcmd``, with no library path set, since each finds the bundle's libraries through its
    RPATH. ``freecad-qualification.yml`` runs it on each platform, after it installs FreeCAD to the managed folder
    (the ``wheel`` mark keeps it out of the pull request)."""
    version = wanted_version()
    if not version:
        pytest.skip("needs FREECAD_VERSION, or a freecadcmd that reports a version the list pins")
    bundled = bundled_tools(version)
    managed = Host.current().managed_root  # before _user moves HOME
    home = Path.home()  # the home the provider's ~ stands for, before _user moves HOME
    _user(tmp_path, monkeypatch, managed)
    seen = {need["name"]: need for need in _probe(capsys)["payload"]["output"]["needs"]}
    assert {name: need["version"] for name, need in seen.items()} == {
        "gmsh": bundled["gmsh"],
        "ccx": bundled["ccx"],
    }
    # A location under the home folder is shown with ~: resolved against that home, each tool is the file of its
    # name inside the managed install, never a PATH candidate that happens to sit in a bin folder.
    located = {
        name: Path(need["location"].replace("~", str(home), 1)).resolve() for name, need in seen.items()
    }
    assert all(path.name == name for name, path in located.items())
    assert all(path.is_relative_to(managed.resolve()) for path in located.values()), located
