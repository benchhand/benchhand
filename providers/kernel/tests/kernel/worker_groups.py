# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which process groups a pool started, noted when each guard starts, for ``test_pool.py``'s fallback cleanup.

A lifecycle test proves that the pool's own teardown ends every worker. When that teardown is what failed, the test
still must not leave workers behind, and the readiness marks a model writes can't say which workers exist: a
worker that started but had not yet run its model has no mark. This module reports each guard's pid, its group's id
(``Worker.pid``), the moment ``Popen`` returns, whatever the model went on to do."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

GUARD = "benchhand_kernel.guard"


def recording_popen(record: Callable[[int], None]) -> type[subprocess.Popen[bytes]]:
    """A ``Popen`` that calls ``record(pid)`` for each guard the pool starts, and acts as ``Popen`` for the rest."""
    real = subprocess.Popen

    class Recording(real):  # type: ignore[misc, valid-type]
        def __init__(self, args: list[str], *rest: Any, **named: Any) -> None:
            super().__init__(args, *rest, **named)
            if GUARD in args:
                record(self.pid)

    return Recording


def append_to(path: Path) -> Callable[[int], None]:
    """A recorder that appends each pid to ``path`` in one write, so a reader never sees half a number."""

    def record(pid: int) -> None:
        descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(descriptor, f"{pid}\n".encode())
        finally:
            os.close(descriptor)

    return record


def recorded(path: Path) -> list[int]:
    """The pids ``append_to(path)`` wrote: none when it wrote nothing, and a line that isn't a number is skipped."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    return [int(line) for line in text.splitlines() if line.isdigit()]
