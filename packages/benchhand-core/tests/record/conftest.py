# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures: the reference lamp-arm record and the project template, converted to record_version 3 under
design/ (record_support.convert, the future migrate apply's copy rule)."""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from record_support import convert
from repo_support import CHECKOUT

REFERENCE_ROOT = CHECKOUT / "reference"
LAMP_ARM_HW = REFERENCE_ROOT / "examples" / "lamp-arm" / "hw"
TEMPLATE_HW = REFERENCE_ROOT / "skills" / "cad-record" / "assets" / "project-template" / "hw"


def migrated(source_hw: Path, work: Path) -> Path:
    """The design/ of `work`: the prototype record at `source_hw`, converted."""
    return convert(source_hw, work)


@pytest.fixture(scope="session")
def migrated_trees(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Each reference record converted once per session; tests take a copy."""
    base = tmp_path_factory.mktemp("migrated")
    return {
        "lamp-arm": migrated(LAMP_ARM_HW, base / "lamp-arm"),
        "template": migrated(TEMPLATE_HW, base / "template"),
    }


@pytest.fixture
def lamp_arm(tmp_path: Path, migrated_trees: dict[str, Path]) -> Path:
    """A project root whose design/ is the reference lamp-arm record, converted."""
    root = tmp_path / "lamp-arm"
    shutil.copytree(migrated_trees["lamp-arm"], root / "design")
    return root


@pytest.fixture
def template(tmp_path: Path, migrated_trees: dict[str, Path]) -> Path:
    """A project root whose design/ is the empty project template, converted."""
    root = tmp_path / "template"
    shutil.copytree(migrated_trees["template"], root / "design")
    return root


@pytest.fixture
def prototype_lamp_arm(tmp_path: Path) -> Path:
    """A project root whose design/ holds the lamp-arm record as the prototype wrote it (record_version 2),
    unconverted: the record service refuses it by its version."""
    root = tmp_path / "prototype"
    shutil.copytree(LAMP_ARM_HW, root / "design")
    return root


@pytest.fixture
def hw_opens() -> Iterator[list[str]]:
    """Every path the process opens or lists while the test runs, from the open, os.listdir and os.scandir audit
    events. A handle (an int) is kept as its text, so a read relative to a held folder shows too."""
    seen: list[str] = []
    active = [True]

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if active[0] and event in ("open", "os.listdir", "os.scandir") and args:
            seen.append(
                os.fsdecode(args[0]) if isinstance(args[0], (str, bytes, os.PathLike)) else str(args[0])
            )

    sys.addaudithook(hook)  # a hook can't be removed; `active` turns it off after the test
    yield seen
    active[0] = False
