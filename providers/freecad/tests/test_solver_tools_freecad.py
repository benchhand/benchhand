# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The gmsh and CalculiX that FreeCAD 1.1.4 ships, on a real FreeCAD (design-v8.7 §6 Install, OA-19; bead bhn-u9dh5).

FEA takes gmsh and CalculiX from the pinned FreeCAD install, since upstream's own Linux programs need system libraries
that a stock host lacks. These cases check, on each platform that ``freecad-qualification.yml`` installs, that the
bundle holds both beside ``freecadcmd``, that each starts on a host with nothing but ``PATH`` and reports a version the
solver provider accepts, and that ``benchhand setup`` finds both in the managed install. A host without FreeCAD 1.1.4
skips them, as CI's pull request runners do. They are marked ``wheel``, as the other real-FreeCAD tests are.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from benchhand_core.env.setup import SetupPlanner
from benchhand_core.env.solvers import SOLVER_STEP, TOOLS, SolverSource, pinned_installs, reported_version
from benchhand_core.freecad.host import Host
from repo_support import CHECKOUT

VERSION = "1.1.4"
SHIPPED = {"gmsh": "4.15.0", "ccx": "2.23"}
"""The version of each tool in FreeCAD 1.1.4's bundle, on every platform it ships for."""
BEAM = CHECKOUT / "tests" / "fixtures" / "fea-beam"
BARE = {"PATH": "/usr/bin:/bin"}
"""An environment that holds nothing a bundle could borrow: no ``LD_LIBRARY_PATH``, and no tool on ``PATH``."""


def real_bin() -> Path | None:
    """The folder of the FreeCAD 1.1.4 ``freecadcmd`` of this host, or None."""
    named = os.environ.get("FREECADCMD") or shutil.which("freecadcmd")
    if not named:
        return None
    try:
        printed = subprocess.run(
            [named, "--version"], capture_output=True, text=True, timeout=60, check=False
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(named).resolve().parent if printed.startswith(f"FreeCAD {VERSION}") else None


BIN = real_bin()
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.skipif(BIN is None, reason=f"needs FreeCAD {VERSION}'s freecadcmd"),
]


@pytest.mark.parametrize("name", sorted(SHIPPED))
def test_the_bundle_holds_the_tool_beside_freecadcmd_and_it_starts_with_nothing_but_path(name: str) -> None:
    assert BIN is not None
    assert (BIN / name).is_file()
    assert reported_version(name, BIN / name, BARE) == SHIPPED[name]


@pytest.mark.parametrize("name", sorted(SHIPPED))
def test_the_tool_loads_the_bundles_libraries_through_its_own_rpath_with_no_library_path_set(
    name: str, tmp_path: Path
) -> None:
    """Neither setup nor the provider sets a library path, since one would reach their Python helpers too: the tool
    starts only if its RPATH finds the bundle's ``lib`` folder. ``ldd`` (Linux) names each library it resolves, and
    none is outside the bundle but the C library's own."""
    assert BIN is not None
    assert "LD_LIBRARY_PATH" not in BARE
    assert not any(key.startswith("DYLD_") for key in BARE)
    assert reported_version(name, BIN / name, BARE) == SHIPPED[name]
    ldd = shutil.which("ldd")
    if ldd is None:
        return
    listed = subprocess.run(
        [ldd, str(BIN / name)], capture_output=True, text=True, env=BARE, check=True
    ).stdout
    assert "not found" not in listed
    resolved = [
        Path(line.split("=>")[1].split(" (")[0].strip()).resolve()
        for line in listed.splitlines()
        if "=>" in line
    ]
    assert any(path.is_relative_to(BIN.parent / "lib") for path in resolved)


def test_each_shipped_version_is_one_that_setup_and_the_provider_accept() -> None:
    assert {tool.name: SHIPPED[tool.name] in tool.versions for tool in TOOLS} == {"gmsh": True, "ccx": True}


@pytest.mark.skipif(not pinned_installs(Host.current())[0], reason="needs a managed FreeCAD install")
def test_setup_finds_both_tools_in_the_managed_install_and_plans_no_step(tmp_path: Path) -> None:
    project = tmp_path / "project"
    shutil.copytree(BEAM, project)
    host = Host.current()
    bare = Host(
        host.system,
        host.machine,
        host.home,
        {**BARE, **{"BENCHHAND_FREECAD_ROOT": str(host.managed_root)}},
        host.data_dir,
    )
    planned = SetupPlanner([SolverSource(bare)], tmp_path).plan(project)
    assert [step.id for step in planned.result.steps if step.id == SOLVER_STEP] == []
    (note,) = planned.findings
    assert "gmsh 4.15.0 in the FreeCAD install; CalculiX 2.23 in the FreeCAD install" in note.message
