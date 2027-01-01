# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The autosaver: automatic drafts of an open project (design-v8.7 §5 Open step 6 and Write plans; bead
bhn-dvcjf.1).

:class:`Autosaver` runs one pass every :data:`INTERVAL_SECONDS` on its own thread until :meth:`Autosaver.stop`. A
pass is :func:`~benchhand_core.project.drafts.take_draft`, under the project lock: it drafts the source when it
changed since ``<W>/head``, skips it otherwise, and prunes the worktree's drafts (§9). While ``<W>/intent`` exists a
pass gives ``write.interrupted`` and writes nothing, and the autosaver waits for the next pass, so it starts drafting
again once the plan is replayed. A pass that finds the project lock busy gives ``storage.busy`` and waits the same
way. A pass that finds the folder no longer holds what was opened, another worktree or project after a
``git worktree move`` for one, gives ``project.stale_open`` and ends the passes: the project is opened again, and
a new autosaver started. Any other failure, ``on_pass`` raising included, ends the thread, and
:meth:`Autosaver.stop` raises it; ``on_failed``, when given, is told of it at once, on the thread that failed, so a
caller that doesn't call :meth:`Autosaver.stop` for a while still learns that the passes ended.

The interval is design-v4 §5's 30 s. That design drafts after 30 s *idle*; no producer reports activity yet, so a
pass runs every 30 s, and one with nothing new costs a capture and writes nothing."""

from __future__ import annotations

import threading
from collections.abc import Callable
from contextlib import suppress

from benchhand_contracts import Finding

from benchhand_core.project.drafts import STALE_OPEN, Drafted, take_draft
from benchhand_core.project.open import Opened
from benchhand_core.storage.lock import LOCK_WAIT_SECONDS, StorageBusyError

__all__ = ["INTERVAL_SECONDS", "STOP_WAIT_SECONDS", "Autosaver"]

INTERVAL_SECONDS = 30.0
STOP_WAIT_SECONDS = LOCK_WAIT_SECONDS + 30.0
"""How long :meth:`Autosaver.stop` waits for the pass that runs: its wait for the lock, then its capture."""


class Autosaver:
    """Automatic drafts of the project ``opened``, one pass every ``interval`` seconds. ``on_pass``, when given,
    receives each pass's outcome on the autosaver's thread, and ``on_failed`` the failure that ends it, on that thread
    too; an exception ``on_failed`` raises is dropped."""

    def __init__(
        self,
        opened: Opened,
        *,
        interval: float = INTERVAL_SECONDS,
        on_pass: Callable[[Drafted | Finding], None] | None = None,
        on_failed: Callable[[BaseException], None] | None = None,
    ) -> None:
        self._opened = opened
        self._interval = interval
        self._on_pass = on_pass
        self._on_failed = on_failed
        self._stopping = threading.Event()
        self._failed: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name="benchhand-autosave", daemon=True)

    def start(self) -> None:
        """Start the passes; the first runs one interval from now."""
        self._thread.start()

    @property
    def running(self) -> bool:
        """Whether the passes go on: false once :meth:`stop` ran, a pass gave ``project.stale_open``, or one
        failed."""
        return self._thread.is_alive()

    def stop(self, timeout: float = STOP_WAIT_SECONDS) -> None:
        """Stop after the pass that runs now, if one does, and raise the failure that ended the thread, if one did,
        ``on_pass`` raising included. A pass still running after ``timeout`` seconds raises ``TimeoutError``; the
        thread is a daemon, so it never holds up the process's exit."""
        self._stopping.set()
        self._thread.join(timeout)
        if self._thread.is_alive():
            raise TimeoutError(f"the autosaver's pass ran on for more than {timeout:g} s after stop")
        if self._failed is not None:
            raise self._failed

    def _run(self) -> None:
        try:
            while not self._stopping.wait(self._interval):
                if not self._pass():
                    return
        except BaseException as failed:  # noqa: BLE001 - kept for stop() to raise on the caller's thread
            self._failed = failed
            if self._on_failed is not None:
                with suppress(Exception):
                    self._on_failed(failed)

    def _pass(self) -> bool:
        """Run one pass and report it; whether the passes go on."""
        try:
            outcome = take_draft(self._opened)
        except StorageBusyError as busy:
            outcome = busy.finding()
        if self._on_pass is not None:
            self._on_pass(outcome)
        return not (isinstance(outcome, Finding) and outcome.code == STALE_OPEN)
