# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures the discovery tests share: a site-packages folder, the user and project folders, and the gates that fail a test reaching a spawn, a build or a download."""

from __future__ import annotations

import os
import shutil
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

import benchhand_core.providers.environments.builder as builder_module
import benchhand_core.providers.process as process_module
import pytest
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.providers.environments.builder import (
    EnvironmentBuilder,
)


@pytest.fixture
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A site-packages folder on `sys.path`; the host's provider root is this one."""
    folder = tmp_path / "site"
    folder.mkdir()
    monkeypatch.syspath_prepend(str(folder))
    return folder


@pytest.fixture(autouse=True)
def user_folder(tmp_path: Path) -> None:
    (tmp_path / "user").mkdir()
    (tmp_path / "project").mkdir()


@pytest.fixture
def nothing_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spawn, ``uv`` and the downloader fail the test that reaches them."""

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a provider was started, built, downloaded or installed")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(process_module.ProviderProcess, "__init__", forbidden)
    monkeypatch.setattr(os, "posix_spawn", forbidden)
    monkeypatch.setattr(shutil, "which", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)


@pytest.fixture
def nothing_builds(monkeypatch: pytest.MonkeyPatch) -> None:
    """The supervisor's spawn, the environment builder and the pinned-file download fail the test that reaches
    them."""

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a supervisor was spawned, or an environment built or downloaded")

    monkeypatch.setattr(SupervisedProcess, "__init__", forbidden)
    for method in ("build", "resolve", "build_resolved"):
        monkeypatch.setattr(EnvironmentBuilder, method, forbidden)
    monkeypatch.setattr(builder_module, "download_pinned", forbidden)
