# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

from __future__ import annotations

from pathlib import Path

import pytest
from recheck_support import TEMPLATE_HW, make_project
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


@pytest.fixture
def project(tmp_path: Path, template_design: Path) -> Path:
    """The staged project that ``make_project`` builds."""
    return make_project(tmp_path, template_design)
