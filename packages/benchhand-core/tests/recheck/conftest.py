# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from recheck_support import TEMPLATE_HW, make_project, make_sealed_project
from record_support import convert


@pytest.fixture(autouse=True)
def _plain_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Git reads its repository from the environment first; a developer's own settings must not leak in."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(scope="session")
def template_design(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The project template converted to record_version 3 once per session; each test copies it."""
    return convert(TEMPLATE_HW, tmp_path_factory.mktemp("recheck-template"))


def _built_once(
    tmp_path_factory: pytest.TempPathFactory, build: Callable[[Path, Path], Path], template_design: Path
) -> Path:
    """`build` run once, in a Git environment of its own settings; a test takes a copy of the repository."""
    with pytest.MonkeyPatch.context() as patch:
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
            patch.delenv(name, raising=False)
        return build(tmp_path_factory.mktemp("recheck-built"), template_design)


@pytest.fixture(scope="session")
def built_project(tmp_path_factory: pytest.TempPathFactory, template_design: Path) -> Path:
    """The staged project that ``make_project`` builds, made once per session."""
    return _built_once(tmp_path_factory, make_project, template_design)


@pytest.fixture(scope="session")
def built_sealed_project(tmp_path_factory: pytest.TempPathFactory, template_design: Path) -> Path:
    """The sealed project that ``make_sealed_project`` builds, made once per session."""
    return _built_once(tmp_path_factory, make_sealed_project, template_design)


@pytest.fixture
def project(tmp_path: Path, built_project: Path) -> Path:
    """The staged project that ``make_project`` builds."""
    shutil.copytree(built_project, tmp_path / built_project.name, symlinks=True)
    return tmp_path / built_project.name


@pytest.fixture
def sealed_project(tmp_path: Path, built_sealed_project: Path) -> Path:
    """The template record committed at ground, then staged: the advance to intent with the use case confirmed
    and no open question material, v1 built under hw/, and the approved ground gate decision of v1's default
    assessment."""
    shutil.copytree(built_sealed_project, tmp_path / built_sealed_project.name, symlinks=True)
    return tmp_path / built_sealed_project.name
