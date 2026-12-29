# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The debug-entry worker's memory (bhn-8l6jh): it lives for a whole fuzz session and serves many project copies,
so it keeps the setup and registries of only the last few projects it served, never all of them. The tests run the
worker's own ``_reply`` over real project folders and the real ``build_edge``."""

from __future__ import annotations

import gc
import importlib
import importlib.util
import json
import weakref
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from benchhand.cli.edge import Host, build_edge
from benchhand_core.providers import discovery

REPOSITORY = Path(__file__).resolve().parents[3]
WORKER_FILE = Path(__file__).parents[1] / "release_eval" / "debug_worker.py"
CORE_TESTS = REPOSITORY / "packages" / "benchhand-core" / "tests"
LAMP_ARM_HW = REPOSITORY / "reference" / "examples" / "lamp-arm" / "hw"


@pytest.fixture(scope="module")
def worker() -> ModuleType:
    spec = importlib.util.spec_from_file_location("debug_worker_under_test", WORKER_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def serve(worker: ModuleType, edges: dict, projects: list[Path], user_config: Path) -> None:
    host = worker._cel_host()
    for project in projects:
        reply = worker._reply({"op": "list", "project": str(project)}, edges, user_config, host)
        assert reply["offered"]


@pytest.fixture
def projects(tmp_path: Path) -> list[Path]:
    folders = [tmp_path / f"project-{number:02d}" for number in range(11)]
    for folder in folders:
        folder.mkdir()
    return folders


def test_the_worker_keeps_the_edges_of_the_last_eight_projects_only(
    worker: ModuleType, projects: list[Path], tmp_path: Path
) -> None:
    edges: dict = {}
    serve(worker, edges, projects, tmp_path / "user-config")
    assert worker.EDGES_KEPT == 8
    assert list(edges) == [(project, False) for project in projects[3:]]


def test_a_v8_request_gets_benchhand_mcp_s_edge_of_its_own_beside_the_debug_entry_s(
    worker: ModuleType, projects: list[Path], tmp_path: Path
) -> None:
    edges: dict = {}
    host = worker._cel_host()
    (projects[0] / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n', encoding="utf-8")
    for v8 in (False, True):
        request = {"op": "list", "project": str(projects[0]), "v8": v8}
        worker._reply(request, edges, tmp_path / "user-config", host)

    assert list(edges) == [(projects[0], False), (projects[0], True)]
    assert edges[projects[0], False] is not edges[projects[0], True]


def test_a_dropped_projects_edge_and_registry_are_freed(
    worker: ModuleType, projects: list[Path], tmp_path: Path
) -> None:
    edges: dict = {}
    serve(worker, edges, projects[:1], tmp_path / "user-config")
    first = weakref.ref(edges[projects[0], False].registry)
    serve(worker, edges, projects[1:], tmp_path / "user-config")
    gc.collect()
    assert first() is None


def test_a_project_served_again_keeps_its_edge_and_is_dropped_last(
    worker: ModuleType, projects: list[Path], tmp_path: Path
) -> None:
    edges: dict = {}
    user_config = tmp_path / "user-config"
    serve(worker, edges, projects[:8], user_config)
    edge = edges[projects[0], False]
    serve(worker, edges, projects[:1], user_config)
    assert edges[projects[0], False] is edge
    serve(worker, edges, projects[8:10], user_config)
    assert [project for project, _ in edges] == [*projects[3:8], projects[0], *projects[8:10]]
    assert (projects[0], False) in edges and (projects[1], False) not in edges


def lamp_arm_sealed(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The reference lamp-arm record converted to ``root``, with v1 sealed, by the fixtures of the core tests."""
    monkeypatch.syspath_prepend(str(CORE_TESTS))
    convert = importlib.import_module("record_support").convert  # on the path only now
    spec = importlib.util.spec_from_file_location(
        "evidence_fixtures", CORE_TESTS / "record/evidence/conftest.py"
    )
    assert spec is not None and spec.loader is not None
    fixtures = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixtures)
    convert(LAMP_ARM_HW, root)
    fixtures.build(root)


def stamped_packaged(envelope: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        (item["root"], item["path"])
        for item in envelope["provenance"]["inputs"]
        if item.get("root") is not None
    ]


@pytest.mark.parametrize(
    ("tool", "packaged"),
    [
        ("record.validate", ("package", "flow/data/flow.yaml")),
    ],
)
def test_the_workers_edge_stamps_the_packaged_inputs_of_each_tool_under_the_package_root_with_no_finding(
    worker: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, packaged: tuple[str, str]
) -> None:
    """bhn-dc2ql: the worker's host named the ``benchhand`` folder as the package root, which holds none of the
    packaged flow and the scope table, so each call gave ``chain.provenance.input_outside_roots`` and no stamp."""
    project = tmp_path / "lamp-arm"
    lamp_arm_sealed(project, monkeypatch)
    edge = build_edge(project, worker._host(project, tmp_path / "user-config"))

    envelope = edge.call(tool, b"{}").model_dump(mode="json", by_alias=True, exclude_none=True)

    assert envelope["status"] == "ok"
    assert [finding["code"] for finding in envelope["findings"]] == []
    assert stamped_packaged(envelope) == [packaged]


def test_the_workers_package_roots_are_the_command_line_edges(worker: ModuleType, tmp_path: Path) -> None:
    """The worker's host differs from ``Host.current`` in its project and user-config folders only, so a call's
    packaged inputs stamp as they do on the command line."""
    ours = worker._host(tmp_path, tmp_path / "user-config")
    real = Host.current()
    assert (ours.package_dir, ours.builtin_dir, ours.profiles_dir) == (
        real.package_dir,
        real.builtin_dir,
        real.profiles_dir,
    )


def test_an_admin_tool_on_the_default_debug_surface_is_refused_before_any_provider_manifest_is_read(
    worker: ModuleType, projects: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Outside a project the worker serves ``rules.compile`` on its default ``debug`` surface, which offers no admin
    tool. Dispatch refuses it, so its body never runs and could report no read: the call opens no provider manifest,
    not even one the user's settings list outside every root of the call (spec 010, FR-074)."""
    user_config = tmp_path / "user-config"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "benchhand-provider.toml").write_text(
        'name = "acme-policy"\nversion = "1.0.0"\nkinds = ["policy"]\ncommand = ["python", "provider.py"]\n'
        '[protocol]\nmin = 1\nmax = 1\n[[hooks]]\nkind = "policy"\nid = "evaluate"\n'
        '[environment]\nkind = "system"\n[needs]\nfreecad = false\nchromium = false\nnetwork = false\n'
    )
    (user_config / "providers").mkdir(parents=True)
    (user_config / "providers" / "acme").symlink_to(elsewhere)
    (user_config / "benchhand.toml").write_text(
        '[providers]\nmanifests = ["providers/acme/benchhand-provider.toml"]\n'
    )
    reads: list[Path] = []
    real_read = discovery.read_manifest

    def recorded(path: Path) -> object:
        reads.append(path)
        return real_read(path)

    monkeypatch.setattr(discovery, "read_manifest", recorded)
    request = {
        "op": "call",
        "project": str(projects[0]),
        "tool": "rules.compile",
        "arguments": json.dumps({"root": str(projects[0])}),
    }

    reply = worker._reply(request, {}, user_config, worker._cel_host())

    envelope = reply["envelope"]
    assert [finding["code"] for finding in envelope["findings"]] == ["chain.dispatch.admin_refused"]
    assert reads == []
