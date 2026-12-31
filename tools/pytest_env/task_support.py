# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment a test gives the `task` it spawns. Task clones a remote include into
``$XDG_CACHE_HOME/task/task-git-repos``, one directory for every process of the user. Tests that run side by side on a
cold cache then ``git init`` and clone into the same staging directory, and one fails on ``.git/config`` or on a
vanished working directory (bhn-qbuiy, bhn-og68a). A test takes the environment from the ``task_env`` fixture
(``benchhand_pytest_env``), which gives each pytest process a cache of its own. The tests the root pytest config
collects reach this module through its `pythonpath`, so it needs no package dependency."""

from __future__ import annotations

import functools
import os
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

# Moving XDG_CACHE_HOME moves every cache that defaults to it. These are pinned to where the real environment keeps
# them, or `uvx` would download `reuse` again and `go` would rebuild the CEL toolchain for each test run.
TOOL_CACHES = {
    "UV_CACHE_DIR": ("uv", "cache", "dir"),
    "GOCACHE": ("go", "env", "GOCACHE"),
    "GOMODCACHE": ("go", "env", "GOMODCACHE"),
}
LOOKUP_TIMEOUT = 60


class TaskEnv(Protocol):
    """The ``task_env`` fixture: ``task_env()`` is this process's environment, ``task_env(base)`` is `base`."""

    def __call__(self, base: Mapping[str, str] | None = None) -> dict[str, str]: ...


def _lookup(argv: tuple[str, ...]) -> str | None:
    if shutil.which(argv[0]) is None:
        return None
    done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=LOOKUP_TIMEOUT)  # noqa: S603
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


@functools.cache
def tool_caches() -> dict[str, str]:
    """Where `uv` and `go` keep their caches in the environment the tests started in, for the tools that are installed.
    Read once: a test that changes `HOME` afterwards would send `go` to a different place."""
    found = {name: _lookup(argv) for name, argv in TOOL_CACHES.items()}
    return {name: path for name, path in found.items() if path is not None}


@functools.cache
def uv_python_dir() -> str | None:
    """Where `uv` keeps the CPython it installs, in the environment the tests started in (None without uv). It lies
    under ``XDG_DATA_HOME``, which a test with a private ``HOME`` moves. Read once, like `tool_caches`."""
    return _lookup(("uv", "python", "dir"))


def isolated_task_env(cache_home: Path, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """`base` (the environment of this process when None) with Task's remote-include cache under `cache_home`, and
    git reading no user or system config. A value `base` sets for a tool cache stays."""
    env = dict(tool_caches() | dict(os.environ if base is None else base))
    env["XDG_CACHE_HOME"] = str(cache_home)
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env
