# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A hypothesis run creates ``.hypothesis/`` in the working tree even with ``database=None`` (bhn-w0op3), and
``just check`` runs ``test`` and ``reuse`` side by side. ``reuse lint`` lists git's ignored files once, so a cache
file written after that listing is flagged however ``.gitignore`` reads. ``REUSE.toml`` licenses the directory."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REUSE = ("uvx", "--from", "reuse[charset-normalizer]==6.3.0", "reuse")
"""The command ``just reuse`` runs. A ``reuse`` on ``PATH`` may be a mise shim that has no version in a scratch
folder, so the test doesn't look for one."""


def test_reuse_licenses_the_hypothesis_cache_files(tmp_path: Path) -> None:
    if shutil.which("uvx") is None:
        pytest.skip("uvx is not installed; `just reuse` needs it too")
    shutil.copy(ROOT / "REUSE.toml", tmp_path / "REUSE.toml")
    shutil.copytree(ROOT / "LICENSES", tmp_path / "LICENSES")
    cache = tmp_path / ".hypothesis" / "unicode_data" / "15.0.0" / "charmap.json.gz"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"cache")
    result = subprocess.run(
        [*REUSE, "lint-file", str(cache)],
        cwd=tmp_path,
        check=False,
        capture_output=True,
    )
    assert result.returncode == 0, result.stdout
