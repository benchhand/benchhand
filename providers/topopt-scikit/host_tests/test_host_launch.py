# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shipped manifest and lock started through the real host (spec 010, FR-030, FR-060, FR-076).

These run in the root workspace's environment, which has ``benchhand_core`` and not scikit-topt: ``task
provider-topopt-scikit`` runs them after the provider's own suite. The host is the one ``benchhand`` builds from this
checkout, through its edge (``build_edge`` over ``Host.current()``), given no built-in folder: it finds the shipped
manifest built-in, in ``benchhand_core``'s built-in folder at the path its ``CHECKOUT_PROVIDERS`` entry names
(``benchhand_core.freecad.workspace``), and builds the environment from the lock's bytes through spec 010's builder: the index's pins as they are, and benchhand's own distributions and
the provider's package as wheels built from this checkout in place of their placeholder pins. A copy of the manifest
listed elsewhere gets its lock as it is, and no checkout wheel. The provider then starts from that
environment's Python and answers a ``solver/density`` call on the cantilever. The build fetches scikit-topt, numba
and scipy from the index, so these need the network and take a minute or more on a cold cache.
"""

from __future__ import annotations

import hashlib
import shutil
import tomllib
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand_core.freecad.workspace import WHEELS_FOLDER
from benchhand_core.middleware.step import CallContext, Surface, ToolReport
from benchhand_core.providers import ProviderHost, builtin
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.discovery import Source
from benchhand_core.providers.environments.lock import parse_resolved_set
from benchhand_core.providers.environments.store import MARKER_FILE, environments_folder

FOLDER = Path(__file__).resolve().parents[1]
MANIFEST = Path(builtin.__file__).resolve().parent / "topopt-scikit" / "benchhand-provider.toml"
FIXTURES = FOLDER / "tests" / "fixtures"
NAME = "topopt-scikit"
METHOD = "solver/density"
UV = shutil.which("uv")
BUILD_WAIT_S = 1800
pytestmark = pytest.mark.skipif(UV is None, reason="needs uv")


def test_the_shipped_lock_is_a_resolved_set_the_host_can_key() -> None:
    """Every entry is an exact, hashed pin: the host's own parser reads the lock, with no path in it."""
    lock = tomllib.loads(MANIFEST.read_text(encoding="utf-8"))["environment"]["lock"]
    resolved = parse_resolved_set(
        (MANIFEST.parent / lock["path"]).read_text(encoding="utf-8"), default_index="https://pypi.org/simple"
    )
    names = {entry.name: entry.version for entry in resolved}
    assert names["scikit-topt"] == "0.3.15"
    assert {"benchhand-contracts", "benchhand-provider", "benchhand-topopt-scikit"} <= set(names)
    assert all(entry.sha256 for entry in resolved)


def _edge(root: Path, monkeypatch: pytest.MonkeyPatch) -> Edge:
    """The edge ``benchhand`` builds from this checkout in a project of the user's: ``Host.current()``, given no
    built-in folder or manifest, with the user's folders, the environment cache and the project in ``root``, all
    fresh. It reads the user's file as it is, so nothing lists the manifest."""
    project = root / "project"
    (project / "design").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(root / "home"))
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(root / "home" / name.lower()))
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(root / "cache"))
    for name in ("BENCHHAND_STATE_DIR", "BENCHHAND_WHEELHOUSE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(project)
    return build_edge(None, Host.current())


def _call(host: ProviderHost, root: Path, density_input: dict[str, Any]) -> tuple[HookOutcome, Path]:
    roots = host.input_roots
    context = CallContext(
        project_root=roots.project,
        session_id="session",
        call_id="call-1",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        user_config_root=roots.user_config,
        package_roots=roots.package,
        provider_roots=roots.provider,
    )
    report = ToolReport(context)
    lease = host.lease(NAME, report=report, inputs=host.open_inputs(report, [NAME]))
    out_dir = root / "project" / "out"
    out_dir.mkdir()
    params = {
        "projectRoot": str(root / "project"),
        "outDir": str(out_dir),
        "input": {**density_input, "field": str(out_dir / "density.vtu")},
    }
    return lease.call(METHOD, params).result(BUILD_WAIT_S), out_dir


def test_the_checkout_edge_finds_the_shipped_manifest_built_in_and_the_provider_answers_a_density_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    edge = _edge(tmp_path, monkeypatch)
    host = edge.providers
    assert host is not None
    cache = (tmp_path / "cache").resolve()
    mesh = tmp_path / "project" / "mesh.msh"
    shutil.copyfile(FIXTURES / "cantilever.msh", mesh)
    groups = tmp_path / "project" / "groups.json"
    shutil.copyfile(FIXTURES / "cantilever.groups.json", groups)
    density_input = {
        "mesh": str(mesh),
        "meshSha256": hashlib.sha256(mesh.read_bytes()).hexdigest(),
        "groupMap": str(groups),
        "material": {"eMpa": 2000.0, "nu": 0.35},
        "cases": [{"id": "tip", "held": [1], "loads": [{"group": 2, "forceN": [0.0, -100.0, 0.0]}]}],
        "keep": [],
        "volumeFraction": 0.4,
        "filterRadiusMm": 7.5,
        "maxIterations": 2,
    }
    try:
        found = {each.name: (each.source, each.path) for each in host.discover().providers}
        assert found[NAME] == (Source.BUILTIN, MANIFEST)
        outcome, _ = _call(host, tmp_path, density_input)
    finally:
        host.close()

    assert outcome.failure is None, outcome.reason
    assert outcome.coverage == "unknown"
    assert outcome.result is not None
    assert (outcome.result["output"]["iterations"], outcome.result["output"]["code"]) == (
        2,
        "topopt.not_converged",
    )
    assert [(artifact.name, artifact.role) for artifact in outcome.artifacts] == [
        ("density.vtu", "density-field")
    ]
    (marker,) = environments_folder(cache).rglob(MARKER_FILE)
    installed = {path.name.split("-")[0] for path in marker.parent.rglob("site-packages/*.dist-info")}
    assert {
        "benchhand_contracts",
        "benchhand_provider",
        "benchhand_topopt_scikit",
        "scikit_topt",
    } <= installed
    kept = {path.name.split("-")[0] for path in (cache / WHEELS_FOLDER).rglob("*.whl")}
    assert kept == {"benchhand_contracts", "benchhand_provider", "benchhand_topopt_scikit"}
