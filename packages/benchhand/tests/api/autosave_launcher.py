# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``lifecycle_launcher.py`` with the autosaver shortened and probed, for ``test_server_autosave.py`` (bead
bhn-sixao). Each is set by an environment variable; without them the server runs with its shipped 30 s interval.

- ``AUTOSAVE_INTERVAL``: the seconds between the autosaver's passes, in place of 30. The tests drive no clock: a
  short interval only makes the next pass come soon, and each wait in them ends on what the pass did.
- ``AUTOSAVE_MARK``: each autosaver the server starts appends ``start <worktree id>`` to that file, each stop of one
  ``stop <worktree id>``, and the process's exit ``exit <each thread's name>``, written when the shutdown is over, before the exit, so the test reads the threads that were alive then.
- ``AUTOSAVE_BLOCK``: each pass of an autosaver appends ``pass`` to that file and then blocks for ever, inside the
  project lock's caller, so the autosaver's stop can't end it."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import benchhand.server.autosave as server_autosave
import benchhand.server.lifecycle as lifecycle
import benchhand_core.project.autosave as core_autosave
import lifecycle_launcher


def _append(path: Path, line: str) -> None:
    with path.open("a") as lines:
        lines.write(f"{line}\n")


def _probe(mark: Path) -> None:
    start, stop = core_autosave.Autosaver.start, core_autosave.Autosaver.stop

    def started(self: core_autosave.Autosaver) -> None:
        _append(mark, f"start {self._opened.worktree_id}")
        start(self)

    def stopped(self: core_autosave.Autosaver, *arguments: float) -> None:
        _append(mark, f"stop {self._opened.worktree_id}")
        stop(self, *arguments)

    core_autosave.Autosaver.start = started  # type: ignore[method-assign]
    core_autosave.Autosaver.stop = stopped  # type: ignore[method-assign]

    class Finished(threading.Event):
        """The shutdown's end: cleanup ended or the exit deadline passed, and the exit comes next. The threads alive
        are read here, before the event is set, because the main thread returns as it is set, and the interpreter's
        finalisation can end the shutdown thread before it writes anything after."""

        def set(self) -> None:
            _append(mark, "exit " + " ".join(sorted(thread.name for thread in threading.enumerate())))
            super().set()

    lifecycle_start = lifecycle.Lifecycle.start

    def started_lifecycle(self: lifecycle.Lifecycle) -> None:
        self._finished = Finished()
        lifecycle_start(self)

    lifecycle.Lifecycle.start = started_lifecycle  # type: ignore[method-assign]


def _block_the_passes(mark: Path) -> None:
    def blocked(_opened: object) -> None:
        _append(mark, "pass")
        threading.Event().wait()

    core_autosave.take_draft = blocked  # type: ignore[assignment]


def main() -> None:
    interval = os.environ.get("AUTOSAVE_INTERVAL")
    if interval:
        server_autosave.INTERVAL_SECONDS = float(interval)
    if mark := os.environ.get("AUTOSAVE_MARK"):
        _probe(Path(mark))
    if block := os.environ.get("AUTOSAVE_BLOCK"):
        _block_the_passes(Path(block))
    lifecycle_launcher.main()


if __name__ == "__main__":
    main()
