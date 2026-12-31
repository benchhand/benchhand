# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The compile tool, ``tools/celcheck``, built once for every root test that runs it: ``test_cel_crosscheck``,
``test_cel_spec`` and ``test_celcheck_findings`` ask here instead of each making a build of their own."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from built_once_support import built_once

CELCHECK_SOURCE = Path(__file__).resolve().parents[1] / "tools" / "celcheck"
BINARY = "benchhand-celcheck"
BUILD_TIMEOUT_SECONDS = 600


def _build(folder: Path) -> None:
    folder.mkdir()
    built = subprocess.run(
        ["go", "build", "-o", str(folder / BINARY), "."],
        cwd=CELCHECK_SOURCE,
        env={**os.environ, "GOTOOLCHAIN": "local"},
        capture_output=True,
        text=True,
        check=False,
        timeout=BUILD_TIMEOUT_SECONDS,
    )
    assert built.returncode == 0, built.stderr


def shared_celcheck(factory: pytest.TempPathFactory) -> Path:
    """The path of the compile tool, plain ``go build`` of its folder with the local toolchain, built once per run.
    Read-only: a test only runs it."""
    return built_once(factory, "celcheck-bin", _build) / BINARY
