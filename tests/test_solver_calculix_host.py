# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The solver-calculix provider, started by the real provider host from its shipped manifest (bead bhn-ni4ib.30).

The provider's own suite starts the already-installed provider under the conformance kit, so it never reads the
manifest's lock. Here the host does what it does for a user: it reads ``providers/solver-calculix/benchhand-provider.toml``
and its lock as shipped, builds the environment with the real ``uv`` (the provider and benchhand's two packages it needs
from wheels built from this checkout, the rest from the lock's hashed pins), starts ``python -m benchhand_solver_calculix``
from it and calls its ``probe`` entry. Stand-in ``gmsh`` and ``ccx`` programs on PATH are the only fakes, except in the last test, which has none: it runs
the real tools of a real FreeCAD install.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path

import pytest
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.env.solvers import pinned_installs
from benchhand_core.freecad.host import Host
from benchhand_core.middleware.step import CallContext, Surface, ToolReport
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.environments.warmer import EnvironmentWarmer

REPO = Path(__file__).resolve().parents[1]
PROVIDERS = REPO / "providers"
WAIT_SECONDS = 600


def _stand_in(folder: Path, name: str, output: str) -> None:
    path = folder / name
    path.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.write({output!r})\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _host(tmp_path: Path) -> ProviderHost:
    uv = shutil.which("uv")
    assert uv is not None, "the host test needs uv on PATH"
    project = tmp_path / "project"
    project.mkdir()
    loaded = load_config(
        ConfigPaths(user_file=tmp_path / "user.toml", project_file=project / "benchhand.toml", home=tmp_path)
    )
    builder = EnvironmentBuilder(uv, tmp_path / "cache")
    return ProviderHost(
        loaded,
        project_root=project,
        builtin_root=PROVIDERS,
        roots=[],
        builder=builder,
        warmer=EnvironmentWarmer(builder, lambda _provider: None),
        input_roots=InputRoots(project=project, user_config=tmp_path, package=(PROVIDERS,)),
    )


def _report(host: ProviderHost) -> ToolReport:
    roots = host.input_roots
    context = CallContext(
        project_root=roots.project,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        user_config_root=roots.user_config,
        package_roots=roots.package,
        provider_roots=roots.provider,
    )
    return ToolReport(context)


def _probe(tmp_path: Path) -> dict[str, object]:
    """``probe`` of the provider, started by the real host from its shipped manifest and lock: its coverage reason and
    its ``output``."""
    host = _host(tmp_path)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    try:
        report = _report(host)
        opened = host.open_inputs(report, ["solver-calculix"])
        lease = host.lease("solver-calculix", report=report, inputs=opened)
        assert lease.failure is None, lease.failure
        params = {
            "projectRoot": str(host.project_root),
            "outDir": str(out_dir),
            "input": {"command": "probe", "args": []},
        }
        outcome = lease.call("cli/run", params).result(WAIT_SECONDS)
    finally:
        host.close()
    assert outcome.failure is None, outcome.failure
    assert outcome.coverage == "unknown"
    assert outcome.result is not None
    return {"reason": outcome.reason or "", "output": outcome.result["output"]}


def test_the_host_starts_the_provider_from_its_shipped_manifest_and_lock_and_probe_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = tmp_path / "tools"
    tools.mkdir()
    _stand_in(tools, "gmsh", "5.0.0\n")
    _stand_in(tools, "ccx", "\n  This is Version 2.24\n")
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("BENCHHAND_FREECAD_ROOT", str(tmp_path / "freecad"))
    probed = _probe(tmp_path)
    assert str(probed["reason"]).startswith("fea.solver_unverified")
    tools_seen = probed["output"]["tools"]  # type: ignore[index]
    assert {name: tool["reportedVersion"] for name, tool in tools_seen.items()} == {
        "gmsh": "5.0.0",
        "ccx": "2.24",
    }


@pytest.mark.wheel
@pytest.mark.skipif(
    not pinned_installs(Host.current())[0],
    reason="needs a managed FreeCAD install, which has gmsh and ccx",
)
def test_the_host_starts_the_provider_and_it_runs_the_real_gmsh_and_ccx_of_the_managed_freecad(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FreeCAD 1.1.4's own gmsh 4.15.0 and ccx 2.23: whatever PATH holds, the provider takes them first, from beside
    the install's ``freecadcmd``, with no library path set, since each finds the bundle's libraries through its
    RPATH. ``freecad-qualification.yml`` runs it on each platform, after it installs FreeCAD to the managed folder
    (the ``wheel`` mark keeps it out of the pull request)."""
    managed = Host.current().managed_root
    monkeypatch.setenv("BENCHHAND_FREECAD_ROOT", str(managed))
    output = _probe(tmp_path)["output"]
    seen = output["tools"]  # type: ignore[index]
    assert {name: (tool["reportedVersion"], tool["place"]) for name, tool in seen.items()} == {
        "gmsh": ("4.15.0", "freecad"),
        "ccx": ("2.23", "freecad"),
    }
    assert all(Path(tool["path"]).is_relative_to(managed) for tool in seen.values())
