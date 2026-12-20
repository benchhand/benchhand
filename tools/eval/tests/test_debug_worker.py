# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The debug-entry worker's memory (bhn-8l6jh): it lives for a whole fuzz session and serves many project copies,
so it keeps the setup and registries of only the last few projects it served, never all of them. The tests run the
worker's own ``_reply`` over real project folders and the real ``build_edge``."""

from __future__ import annotations

import gc
import importlib.util
import weakref
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from benchhand.cli.edge import Host, build_edge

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
    assert list(edges) == projects[3:]


def test_a_dropped_projects_edge_and_registry_are_freed(
    worker: ModuleType, projects: list[Path], tmp_path: Path
) -> None:
    edges: dict = {}
    serve(worker, edges, projects[:1], tmp_path / "user-config")
    first = weakref.ref(edges[projects[0]].registry)
    serve(worker, edges, projects[1:], tmp_path / "user-config")
    gc.collect()
    assert first() is None


def test_a_project_served_again_keeps_its_edge_and_is_dropped_last(
    worker: ModuleType, projects: list[Path], tmp_path: Path
) -> None:
    edges: dict = {}
    user_config = tmp_path / "user-config"
    serve(worker, edges, projects[:8], user_config)
    edge = edges[projects[0]]
    serve(worker, edges, projects[:1], user_config)
    assert edges[projects[0]] is edge
    serve(worker, edges, projects[8:10], user_config)
    assert list(edges) == [*projects[3:8], projects[0], *projects[8:10]]
    assert projects[0] in edges and projects[1] not in edges


def lamp_arm_sealed(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The reference lamp-arm record converted to ``root``, with v1 sealed, by the fixtures of the core tests."""
    monkeypatch.syspath_prepend(str(CORE_TESTS))
    from record_support import convert  # noqa: PLC0415 (the core tests' folder is on the path only now)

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
        ("evidence.assess", ("package", "record/evidence/data/service-scope.yaml")),
        ("evidence.digest", ("package", "record/evidence/data/service-scope.yaml")),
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
