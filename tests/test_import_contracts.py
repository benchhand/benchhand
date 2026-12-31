# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The workspace keeps the import contracts in ``pyproject.toml`` (``[tool.importlinter]``; spec 010 FR-040, spec 011
FR-022), by the import-linter run that ``task import-lint`` also makes."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LINT_IMPORTS = [
    sys.executable,
    "-c",
    "from importlinter.cli import lint_imports_command; lint_imports_command()",
    "--no-cache",
    "--no-logo",
]


def test_the_workspace_keeps_every_import_contract() -> None:
    done = subprocess.run(
        LINT_IMPORTS, cwd=REPO_ROOT, capture_output=True, text=True, timeout=120, check=False
    )

    assert done.returncode == 0, done.stdout + done.stderr
    assert ", 0 broken." in done.stdout
