# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A slow build the tests share, made once per run. A test that needs a built folder (a compiled tool) asks for it
here, however many modules or xdist workers ask: the first to ask builds it, and the others wait for that build
instead of making their own. The tests the root pytest config collects reach this module through its `pythonpath`,
so it needs no package dependency.

What :func:`built_once` returns is read-only, in its modes as well as by convention: a test that changes it starts
from a copy, made so that the copy is writable (``shutil.copytree`` keeps the modes: ``chmod`` the copy). The caller puts a digest of the build's inputs in the ``name``, so an input that changed names another
folder, which is built again; a folder is never served for inputs it wasn't built from."""

from __future__ import annotations

import fcntl
import hashlib
import os
import shutil
import stat
import uuid
from collections.abc import Callable, Iterable
from pathlib import Path

import pytest

XDIST_WORKER = "PYTEST_XDIST_WORKER"
DIGEST_LENGTH = 16


def inputs_digest(root: Path, files: Iterable[Path]) -> str:
    """A short digest of the paths below ``root`` and the bytes of ``files``, in path order: it changes when a file is
    added, removed, renamed or edited."""
    digest = hashlib.sha256()
    for path in sorted(set(files)):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:DIGEST_LENGTH]


def built_once(factory: pytest.TempPathFactory, name: str, build: Callable[[Path], None]) -> Path:
    """The folder ``name``, which ``build`` filled, built once per pytest run.

    Under xdist the folder is in the run's folder, shared by every worker: the first worker to ask runs ``build``
    under a lock, and the others wait on that lock and take the folder. Without xdist it is in the process's own
    folder, so a run never finds an earlier run's. ``build`` gets an absent folder of its own, unique to the attempt,
    and makes it; the folder is renamed to ``name`` only once ``build`` returned, so ``name`` is either absent or
    whole, and a build that raised, or a child of it that outlives it, never writes into the folder a later asker
    takes. The published folder is made read-only."""
    base = factory.getbasetemp()
    shared = base.parent if os.environ.get(XDIST_WORKER) else base
    folder = shared / name
    with (shared / f"{name}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not folder.exists():
            attempt = shared / f".{name}.{uuid.uuid4().hex}"
            try:
                build(attempt)
                attempt.rename(folder)
            finally:
                shutil.rmtree(attempt, ignore_errors=True)  # what is left when the build raised
            _make_read_only(folder)
    return folder


def _make_read_only(folder: Path) -> None:
    """Remove every write bit under ``folder``, the folder itself last."""
    for root, directories, files in os.walk(folder, topdown=False):
        for each in (*(Path(root) / name for name in (*directories, *files)), Path(root)):
            if not each.is_symlink():
                each.chmod(each.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
