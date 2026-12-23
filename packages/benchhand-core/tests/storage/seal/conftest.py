# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures of the seal tests: a plain git environment for every test and the project layout."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_core.storage.layout import ProjectLayout

from .support import DATASHEET, PART, _product


@pytest.fixture(autouse=True)
def _plain_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Git reads its repository from the environment first; a developer's own settings must not leak in."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    """A project outside git with a product record, a part record and a source datasheet."""
    project = tmp_path / "project"
    (project / "design/parts/LMP-0001").mkdir(parents=True)
    (project / "design/product.yaml").write_bytes(_product())
    (project / "design/parts/LMP-0001/part.yaml").write_bytes(PART)
    (project / "design/sources").mkdir()
    (project / "design/sources/datasheet.pdf").write_bytes(DATASHEET)
    return ProjectLayout(project.resolve())
