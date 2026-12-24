# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Shared setup: stand-in ``gmsh`` and ``ccx`` programs, the provider as the host starts it, and the fea-beam's
STEP and ``features.json`` as the kernel writes them (``fixtures/fea-beam``)."""

from __future__ import annotations

import json
import platform
import stat
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance import load_manifest
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment
from benchhand_solver_calculix.catalogue import BUNDLES, host_platform
from lock import MANIFEST

FOLDER = Path(__file__).resolve().parents[1]

GMSH_VERSION_OUTPUT = "5.0.0\n"
CCX_VERSION_OUTPUT = "\n  This is Version 2.24\n"


def launch_command(manifest: dict[str, Any]) -> list[str]:
    """The manifest's own ``command``, with this interpreter, which has the provider installed, for ``python``."""
    command = list(manifest["command"])
    if command[0] == "python":
        command[0] = sys.executable
    return command


COMMAND = launch_command(load_manifest(MANIFEST))


def stand_in(folder: Path, name: str, body: str) -> Path:
    """An executable ``name`` in ``folder`` that runs the Python ``body`` under this interpreter."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(f"#!{sys.executable}\n{textwrap.dedent(body)}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def printing(output: str) -> str:
    """The body of a stand-in that prints ``output`` whatever it is asked."""
    return f"import sys\nsys.stdout.write({output!r})\n"


def put_tools(folder: Path, *, gmsh: str = GMSH_VERSION_OUTPUT, ccx: str = CCX_VERSION_OUTPUT) -> None:
    """Stand-in ``gmsh`` and ``ccx`` in ``folder`` that print the given version text."""
    stand_in(folder, "gmsh", printing(gmsh))
    stand_in(folder, "ccx", printing(ccx))


def pinned_record(version: str = "1.1.4") -> dict[str, str]:
    """The ``install.json`` that the download step writes for the pinned ``version`` on this machine's platform."""
    here = host_platform(sys.platform, platform.machine())
    bundle = next(b for b in BUNDLES if (b.version, b.platform) == (version, here))
    return {
        "version": bundle.version,
        "platform": bundle.platform,
        "kind": bundle.kind,
        "url": bundle.url,
        "sha256": bundle.sha256,
        "freecadcmd": "usr/bin/freecadcmd",
        "installed_at": "2026-12-23T12:00:00Z",
    }


def put_install(
    root: Path,
    folder_name: str = "1.1.4",
    *,
    gmsh: str = "4.15.0\n",
    ccx: str = "\n  This is Version 2.23\n",
    record: dict[str, Any] | None = None,
) -> Path:
    """A managed FreeCAD install under ``root``, laid out as FreeCAD's AppImage is: ``freecadcmd``, ``gmsh`` and
    ``ccx`` in ``usr/bin``, a ``usr/lib`` folder and the ``install.json`` that the download step writes for the pinned
    FreeCAD on this machine's platform, or ``record`` in its place. Returns its ``usr/bin``."""
    folder = root / folder_name
    bin_folder = folder / "usr" / "bin"
    stand_in(bin_folder, "freecadcmd", printing("FreeCAD 1.1.4\n"))
    put_tools(bin_folder, gmsh=gmsh, ccx=ccx)
    (folder / "usr" / "lib").mkdir()
    written = pinned_record() if record is None else record
    (folder / "install.json").write_text(json.dumps(written), encoding="utf-8")
    return bin_folder


def environment(path: Path, root: Path) -> dict[str, str]:
    """The environment of a lookup: ``path`` as the whole of PATH, ``root`` as the folder of FreeCAD installs."""
    return {"PATH": str(path), "BENCHHAND_FREECAD_ROOT": str(root)}


@pytest.fixture
def folders(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A PATH folder, an empty folder of FreeCAD installs and a working folder."""
    path, root, work = tmp_path / "bin", tmp_path / "freecad", tmp_path / "work"
    for folder in (path, root, work):
        folder.mkdir()
    return path, root, work


def provider_kit(tmp_path: Path, path: Path, root: Path) -> Kit:
    """A kit that starts the provider with ``path`` as its PATH and ``root`` as its folder of FreeCAD installs."""
    scratch = tmp_path / "kit"
    scratch.mkdir()
    env = {**provider_environment([]), **environment(path, root), "HOME": str(tmp_path)}
    return Kit(command=COMMAND, scratch=scratch, env=env, manifest=load_manifest(MANIFEST))


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "fea-beam"
STEP = FIXTURE / "part.step"
FEATURES = FIXTURE / "features.json"
LEVELS_MM = (5.0498, 3.3665, 2.2443, 1.4962, 0.9975)
"""The fea-beam's five convergence levels: its bounding box's diagonal, 100.995 mm, over 20, then each over 1.5."""
GROUPS = [
    {"id": 1, "role": "held", "feature": "fixed_end"},
    {"id": 2, "role": "loaded", "feature": "load_end"},
]


def mesh_input(
    out_dir: str, groups: list[dict[str, Any]] = GROUPS, features: Path = FEATURES, **fields: Any
) -> dict[str, Any]:
    """A ``SolverMeshInput`` for the fea-beam fixture, writing its mesh and group map in ``out_dir``."""
    return {
        "step": str(STEP),
        "features": str(features),
        "sizeMm": 5.0,
        "order": 1,
        "groups": groups,
        "mesh": f"{out_dir}/beam.msh",
        "groupMap": f"{out_dir}/beam.groups.json",
        **fields,
    }


@pytest.fixture
def setup(tmp_path: Path, folders: tuple[Path, Path, Path]) -> tuple[Kit, Path, Path]:
    """The provider with only ``PATH``'s folder for tools, the folder for a test's mesh, and that ``PATH``."""
    path, root, work = folders
    return provider_kit(tmp_path, path, root), work, path
