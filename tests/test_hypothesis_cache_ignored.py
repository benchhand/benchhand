# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A hypothesis run creates ``.hypothesis/`` in the working tree even with ``database=None`` (bhn-w0op3).
Hypothesis writes its own ``.hypothesis/.gitignore`` only after the directory exists, and ``reuse lint`` skips
just what git ignores, so ``just check`` (``test`` and ``reuse`` side by side) can see the files unlicensed. The
root ``.gitignore`` covers that window."""

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_root_gitignore_ignores_the_hypothesis_directory(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    shutil.copy(ROOT / ".gitignore", tmp_path / ".gitignore")
    cache = tmp_path / ".hypothesis" / "unicode_data" / "15.0.0" / "charmap.json.gz"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"")
    result = subprocess.run(["git", "check-ignore", "--quiet", str(cache)], cwd=tmp_path, check=False)
    assert result.returncode == 0
