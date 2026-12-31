# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A slow build the tests share, made once per run. A test that needs a built folder (a compiled tool, a finished
build of a project) asks for it here, however many modules or xdist workers ask: the first to ask builds it, and the
others wait for that build instead of making their own. The tests the root pytest config collects reach this module
through its `pythonpath`, so it needs no package dependency.

What :func:`built_once` returns is read-only: a test that changes it starts from a copy."""

from __future__ import annotations

import fcntl
import os
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

XDIST_WORKER = "PYTEST_XDIST_WORKER"
DONE = ".built"


def built_once(factory: pytest.TempPathFactory, name: str, build: Callable[[Path], None]) -> Path:
    """The folder ``name``, which ``build`` filled, built once per pytest run.

    Under xdist the folder is in the run's folder, shared by every worker: the first worker to ask runs ``build`` on
    it under a lock, and the others wait on that lock and take the folder. Without xdist it is in the process's own
    folder, so a run never finds an earlier run's. ``build`` gets an absent folder and makes it; a build that raises
    leaves the next asker to build again."""
    base = factory.getbasetemp()
    shared = base.parent if os.environ.get(XDIST_WORKER) else base
    folder = shared / name
    with (shared / f"{name}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (folder / DONE).exists():
            shutil.rmtree(folder, ignore_errors=True)  # what an earlier asker's failed build left
            build(folder)
            (folder / DONE).write_text("")
    return folder
