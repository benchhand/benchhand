# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A hypothesis run creates ``.hypothesis/`` in the working tree even with ``database=None`` (bhn-w0op3), and
``task check`` runs ``test`` and ``reuse`` side by side. ``reuse lint`` lists git's ignored files once, so a cache
file written after that listing is flagged however ``.gitignore`` reads. ``REUSE.toml`` licenses the directory."""

import shutil
import subprocess
from pathlib import Path

import pytest
import taskfile_support
import yaml
from task_support import TaskEnv

ROOT = taskfile_support.ROOT
TASK = shutil.which("task")
"""The tool pin lives in the ``reuse`` task only, so the test runs the tool through that task's own definition."""


def test_reuse_licenses_the_hypothesis_cache_files(tmp_path: Path, task_env: TaskEnv) -> None:
    if TASK is None or shutil.which("uvx") is None:
        pytest.skip("task and uvx are not installed; `task reuse` needs both")
    shutil.copy(ROOT / "REUSE.toml", tmp_path / "REUSE.toml")
    shutil.copytree(ROOT / "LICENSES", tmp_path / "LICENSES")
    # The root Taskfile includes the shared hygiene tasks from a remote git repository, so running it clones over the
    # network (bhn-9pdp4). This Taskfile holds only the real `reuse` task, so nothing is fetched.
    stub = tmp_path / "Taskfile.yml"
    stub.write_text(
        yaml.safe_dump({"version": "3", "tasks": {"reuse": taskfile_support.taskfile()["tasks"]["reuse"]}}),
        encoding="utf-8",
    )
    cache = tmp_path / ".hypothesis" / "unicode_data" / "15.0.0" / "charmap.json.gz"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"cache")
    result = subprocess.run(
        [TASK, "--taskfile", str(stub), "--dir", str(tmp_path), "reuse", "--", "lint-file", str(cache)],
        cwd=tmp_path,
        env=task_env(),
        check=False,
        capture_output=True,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
