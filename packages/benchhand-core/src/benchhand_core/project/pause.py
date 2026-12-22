# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The named pause points of a write plan, for its fault-injection tests (design-v8.7 §14, Kill tests) [FI-1 to FI-9].

A point is named after the step it follows, such as ``displaced(a)``, immediately after the rename of path ``a``
into its slot, or ``head.moved``. With ``BENCHHAND_PAUSE_DIR`` set to a folder and ``BENCHHAND_PAUSE_AT`` to a
comma-separated list of point names, the process writes ``<dir>/<point>.ready`` when it reaches one of them and
blocks until ``<dir>/<point>.go`` exists, or until the test kills it; ``<point>`` is the name with each ``/`` written
as ``%2F`` (:func:`signal_file`). The test then runs its concurrent action at
that exact point, with no timing in it. With either variable unset, :func:`pause` returns at once."""

from __future__ import annotations

import os
import time
from pathlib import Path

__all__ = ["PAUSE_AT", "PAUSE_DIR", "PauseTimeoutError", "pause", "signal_file"]

PAUSE_DIR = "BENCHHAND_PAUSE_DIR"
PAUSE_AT = "BENCHHAND_PAUSE_AT"
_POLL_SECONDS = 0.005
_WAIT_SECONDS = 60.0  # a test that neither releases nor kills the process within this has failed


class PauseTimeoutError(RuntimeError):
    """A pause point was reached and nobody released it in time."""


def signal_file(folder: Path, point: str, suffix: str) -> Path:
    """The file in ``folder`` that signals ``point``: ``.ready`` when the process reached it, ``.go`` to release it."""
    return folder / f"{point.replace('/', '%2F')}.{suffix}"


def pause(point: str) -> None:
    """Stop at the pause point ``point`` when the environment names it; otherwise return at once."""
    folder = os.environ.get(PAUSE_DIR)
    names = os.environ.get(PAUSE_AT)
    if not folder or not names or point not in names.split(","):
        return
    base = Path(folder)
    signal_file(base, point, "ready").write_bytes(b"")
    release = signal_file(base, point, "go")
    deadline = time.monotonic() + _WAIT_SECONDS
    while not release.exists():
        if time.monotonic() > deadline:
            raise PauseTimeoutError(f"the pause point {point} was never released")
        time.sleep(_POLL_SECONDS)
