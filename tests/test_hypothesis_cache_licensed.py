# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A hypothesis run creates ``.hypothesis/`` in the working tree even with ``database=None`` (bhn-w0op3), and
``task check`` runs ``test`` and ``reuse`` side by side. ``reuse lint`` lists git's ignored files once, so a cache
file written after that listing is flagged however ``.gitignore`` reads. ``REUSE.toml`` licenses the directory."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TASK = shutil.which("task")
"""The tool pin lives in the ``reuse`` task only, so the test runs the tool through it."""


def _isolated_env(tmp_path: Path) -> dict[str, str]:
    """Task clones its remote include into ``$XDG_CACHE_HOME/task/task-git-repos``, one directory for every process of
    the user. Tests that run side by side on a cold cache then ``git init`` and clone into the same staging directory
    and one fails on ``.git/config`` or on a vanished working directory (bhn-qbuiy). The test gets its own cache, and
    git reads no user or system config. uv keeps its cache where it was, or ``uvx`` would download ``reuse`` again."""
    env = dict(os.environ)
    uv_cache = (
        env.get("UV_CACHE_DIR")
        or subprocess.run(["uv", "cache", "dir"], check=True, capture_output=True, text=True).stdout.strip()
    )
    env["UV_CACHE_DIR"] = uv_cache
    env["XDG_CACHE_HOME"] = str(tmp_path / "xdg-cache")
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


def test_reuse_licenses_the_hypothesis_cache_files(tmp_path: Path) -> None:
    if TASK is None or shutil.which("uvx") is None:
        pytest.skip("task and uvx are not installed; `task reuse` needs both")
    shutil.copy(ROOT / "REUSE.toml", tmp_path / "REUSE.toml")
    shutil.copytree(ROOT / "LICENSES", tmp_path / "LICENSES")
    # With `--dir`, Task reads .taskrc.yml from that directory: without it the remote hygiene include is untrusted
    # and, with no prompt in CI, refused. The repository's remote cache serves the include, so a warm cache needs no
    # network.
    shutil.copy(ROOT / ".taskrc.yml", tmp_path / ".taskrc.yml")
    if (ROOT / ".task" / "remote").is_dir():  # a warm cache is read, never written: no clone, no network
        shutil.copytree(ROOT / ".task" / "remote", tmp_path / ".task" / "remote")
    cache = tmp_path / ".hypothesis" / "unicode_data" / "15.0.0" / "charmap.json.gz"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"cache")
    result = subprocess.run(
        [
            TASK,
            "--taskfile",
            str(ROOT / "Taskfile.yml"),
            "--dir",
            str(tmp_path),
            "--remote-cache-dir",
            str(tmp_path / ".task" / "remote"),
            "reuse",
            "--",
            "lint-file",
            str(cache),
        ],
        cwd=tmp_path,
        env=_isolated_env(tmp_path),
        check=False,
        capture_output=True,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
