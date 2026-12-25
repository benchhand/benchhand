# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The real compile tool for the ``rules.compile`` tests: built once per session from ``tools/celcheck/``, as spec
002's tests build it (research R18)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from repo_support import CHECKOUT

REPO_ROOT = CHECKOUT


@pytest.fixture(scope="session")
def celcheck(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The compile tool. A missing ``go`` skips locally; in CI it fails, so the cases can't drop out unseen."""
    if shutil.which("go") is None:
        if os.environ.get("CI"):
            pytest.fail("go not installed: the compile cases need the compile tool, and CI installs go")
        pytest.skip("go not installed: run `mise install` to build the compile tool")
    out = tmp_path_factory.mktemp("celcheck") / "benchhand-celcheck"
    environment = {**os.environ, "GOTOOLCHAIN": "local", "CGO_ENABLED": "0"}
    subprocess.run(  # noqa: S603
        ["go", "build", "-trimpath", "-o", str(out), "."],  # noqa: S607
        cwd=REPO_ROOT / "tools" / "celcheck",
        env=environment,
        check=True,
    )
    return out
