# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet-flatmat provider through the real provider host, from its shipped manifest and lock (design-v8.7 §6 Sheet
metal, C-15; M3.24).

The host discovers the built-in manifest, opens its lock through the step interface, builds the ``uv`` environment
with the real builder from the lock's exact, hashed pins, replaces the unpublished pins of benchhand's own three
distributions with wheels built from this checkout (``freecad/workspace.py``, ``uv_lock_with_workspace_wheels``),
starts ``python -m benchhand_sheet_flatmat`` from it and unfolds ``sheet-bracket``'s BRK-0001. The build installs flatmat and
OCP, so the module is a ``wheel`` test: the ``wheels`` job and the macOS workflow run it, never the pull request's
default tests.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.providers import builtin
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.host import ProviderHost
from benchhand_core.providers.inputs import InputRoots
from repo_support import CHECKOUT

from api.host_support import call_lease

UV = shutil.which("uv")
pytestmark = [pytest.mark.wheel, pytest.mark.skipif(UV is None, reason="needs uv")]

REPO = CHECKOUT
BUILTIN = Path(builtin.__file__).resolve().parent
BRACKET = REPO / "providers" / "sheet-flatmat" / "tests" / "fixtures" / "BRK-0001.step"
"""sheet-bracket's BRK-0001 as CadQuery builds it from its model.py: a 40 mm U of 2 mm DC01 with two 90 degree bends
of 2 mm inner radius and 16 mm flanges beyond them, 30 mm deep. At the coupon row's K of 0.42 its flat length is
32 + 2 * 16 + 2 * (pi / 2) * (2 + 0.42 * 2) = 72.922123 mm."""


def test_the_host_builds_sheet_flatmat_from_its_shipped_lock_and_unfolds_sheet_bracket(
    tmp_path: Path,
) -> None:
    project, out = tmp_path / "project", tmp_path / "project" / "out"
    out.mkdir(parents=True)
    step = project / "BRK-0001.step"
    shutil.copyfile(BRACKET, step)
    paths = ConfigPaths(
        user_file=tmp_path / "user" / "benchhand.toml", project_file=project / "benchhand.toml", home=tmp_path
    )
    assert UV is not None
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    host = ProviderHost(
        load_config(paths),
        project_root=project,
        builtin_root=BUILTIN,
        roots=[],
        builder=builder,
        input_roots=InputRoots(project=project, package=(BUILTIN,)),
    )
    unfold_input = {"step": str(step), "kFactor": 0.42, "dxf": str(out / "BRK-0001.dxf")}
    params = {"projectRoot": str(project), "outDir": str(out), "input": unfold_input}
    try:
        outcome = call_lease(host, "sheet-flatmat").call("cad-app/unfold", params).result(900)
    finally:
        host.close()

    assert outcome.failure is None, outcome.failure
    assert outcome.coverage == "pass"
    assert outcome.result is not None
    output = outcome.result["output"]
    assert (output["flatSize"], len(output["bends"]), output["warnings"]) == (
        {"x": 72.922123, "y": 30.0},
        2,
        [],
    )
    assert output["readback"] == {"agrees": True, "problems": []}
    assert [(each.name, each.role) for each in outcome.artifacts] == [("BRK-0001.dxf", "dxf")]
    installed = sorted(
        path.name for path in (tmp_path / "cache").glob("envs/*/lib/python*/site-packages/*.dist-info")
    )
    assert "benchhand_flatmat-1.1.0.dist-info" in installed
    assert "flatmat-0.2.1.dist-info" in installed
