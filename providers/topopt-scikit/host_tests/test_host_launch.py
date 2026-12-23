# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shipped manifest and lock started through the real host (spec 010, FR-030, FR-060, FR-076).

These run in the root workspace's environment, which has ``benchhand_core`` and not scikit-topt: ``task
provider-topopt-scikit`` runs them after the provider's own suite. A user's ``benchhand.toml`` lists a copy of the
manifest and its lock, away from this folder, and the host builds the environment from the lock's bytes through
spec 010's builder: the index's pins as they are, and benchhand's own distributions and the provider's package as
wheels built from this checkout in place of their placeholder pins. The provider then starts from that
environment's Python and answers a ``solver/density`` call on the cantilever. The build fetches scikit-topt, numba
and scipy from the index, so these need the network and take a minute or more on a cold cache.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tomllib
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.freecad.workspace import WHEELS_FOLDER
from benchhand_core.middleware.step import CallContext, Surface, ToolReport
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.environments.lock import parse_resolved_set
from benchhand_core.providers.environments.store import MARKER_FILE, environments_folder

FOLDER = Path(__file__).resolve().parents[1]
MANIFEST = FOLDER / "benchhand-provider.toml"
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
        (FOLDER / lock["path"]).read_text(encoding="utf-8"), default_index="https://pypi.org/simple"
    )
    names = {entry.name: entry.version for entry in resolved}
    assert names["scikit-topt"] == "0.3.15"
    assert {"benchhand-contracts", "benchhand-provider", "benchhand-topopt-scikit"} <= set(names)
    assert all(entry.sha256 for entry in resolved)


def _host(root: Path, cache: Path) -> ProviderHost:
    """The host over a user folder whose ``benchhand.toml`` lists a copy of the shipped manifest and its lock."""
    user, project = root / "user", root / "project"
    (user / NAME / "locks").mkdir(parents=True)
    project.mkdir()
    shutil.copyfile(MANIFEST, user / NAME / "benchhand-provider.toml")
    lock = tomllib.loads(MANIFEST.read_text(encoding="utf-8"))["environment"]["lock"]["path"]
    shutil.copyfile(FOLDER / lock, user / NAME / lock)
    (user / "benchhand.toml").write_text(
        f"[providers]\nmanifests = {json.dumps([f'{NAME}/benchhand-provider.toml'])}\n", encoding="utf-8"
    )
    loaded = load_config(
        ConfigPaths(
            user_file=user / "benchhand.toml", project_file=project / "benchhand.toml", home=root / "home"
        )
    )
    assert UV is not None
    return ProviderHost(
        loaded,
        project_root=project,
        builtin_root=root / "builtin",
        roots=[],
        builder=EnvironmentBuilder(UV, cache, build_timeout_s=BUILD_WAIT_S),
        input_roots=InputRoots(project=project, user_config=user, package=(root / "builtin",)),
    )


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


def test_the_host_builds_the_shipped_lock_and_the_provider_answers_a_density_call(tmp_path: Path) -> None:
    (tmp_path / "builtin").mkdir()
    cache = tmp_path / "cache"
    host = _host(tmp_path, cache)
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
