# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

from __future__ import annotations

import os
import signal
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

import pytest
from benchhand_core.jobs import JobService
from job_support import Pids

# The modules that serve a stub HTTPS server, proxy or listener on loopback to a download; the default run blocks
# sockets (pytest-socket, docs/testing.md), so these opt in as a whole.
LOOPBACK_MODULES = frozenset(
    {"test_provider_environments", "test_freecad_addons", "test_freecad_environment", "test_freecad_install"}
)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if item.path.stem in LOOPBACK_MODULES:
            item.add_marker(pytest.mark.enable_socket)


@pytest.fixture(autouse=True)
def posix_only() -> None:
    if os.name != "posix":
        pytest.skip("process groups are POSIX only")


@pytest.fixture(autouse=True)
def private_user_state(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the platform's user state and data folders in a folder of the test's own, apart from its project: a
    chain call with no project writes its audit entry there (spec 011, FR-045), and the managed FreeCAD root lies in
    the data folder, so a FreeCAD installed on the host, or a root a lane exports, is never the one a test reads."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local" / "state"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.delenv("BENCHHAND_STATE_DIR", raising=False)
    for name in ("BENCHHAND_FREECAD_ROOT", "FREECADCMD"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def pids(tmp_path: Path) -> Iterator[Pids]:
    holder = Pids(tmp_path)
    yield holder
    for pid in holder.known:
        with suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    return root


@pytest.fixture
def service(project: Path) -> Iterator[JobService]:
    with JobService(project, grace_seconds=0.5) as jobs:
        yield jobs
