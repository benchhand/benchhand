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

import pytest

WORKER_FILE = Path(__file__).parents[1] / "release_eval" / "debug_worker.py"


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
