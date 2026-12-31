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
from built_once_support import built_once, inputs_digest

CELCHECK_SOURCE = Path(__file__).resolve().parents[1] / "tools" / "celcheck"
BINARY = "benchhand-celcheck"
BUILD_TIMEOUT_SECONDS = 600
EMBEDDED = CELCHECK_SOURCE / "internal" / "contracts" / "schemas"
"""The folder the Go source embeds (``//go:embed schemas``): its files are in the binary."""


def build_inputs() -> list[Path]:
    """The files the build reads: the module's ``go.mod`` and ``go.sum``, every ``*.go`` file below it, and the files
    it embeds."""
    return [
        CELCHECK_SOURCE / "go.mod",
        CELCHECK_SOURCE / "go.sum",
        *CELCHECK_SOURCE.rglob("*.go"),
        *(each for each in EMBEDDED.rglob("*") if each.is_file()),
    ]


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
    """The path of the compile tool, plain ``go build`` of its folder with the local toolchain, built once per run for
    each state of its inputs: a source edited between two askers makes the second a new build. Read-only: a test only
    runs it."""
    digest = inputs_digest(CELCHECK_SOURCE, build_inputs())
    return built_once(factory, f"celcheck-bin-{digest}", _build) / BINARY
