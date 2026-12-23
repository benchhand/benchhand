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
way. Any other failure ends the thread, and :meth:`Autosaver.stop` raises it.

The interval is design-v4 §5's 30 s. That design drafts after 30 s *idle*; no producer reports activity yet, so a
pass runs every 30 s, and one with nothing new costs a capture and writes nothing."""

from __future__ import annotations

import threading
from collections.abc import Callable

from benchhand_contracts import Finding

from benchhand_core.project.drafts import Drafted, take_draft
from benchhand_core.project.open import Opened
from benchhand_core.storage.lock import StorageBusyError

__all__ = ["INTERVAL_SECONDS", "Autosaver"]

INTERVAL_SECONDS = 30.0


class Autosaver:
    """Automatic drafts of the project ``opened``, one pass every ``interval`` seconds. ``on_pass``, when given,
    receives each pass's outcome on the autosaver's thread."""

    def __init__(
        self,
        opened: Opened,
        *,
        interval: float = INTERVAL_SECONDS,
        on_pass: Callable[[Drafted | Finding], None] | None = None,
    ) -> None:
        self._opened = opened
        self._interval = interval
        self._on_pass = on_pass
        self._stopping = threading.Event()
        self._failed: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name="benchhand-autosave", daemon=True)

    def start(self) -> None:
        """Start the passes; the first runs one interval from now."""
        self._thread.start()

    def stop(self) -> None:
        """Stop after the pass that runs now, if one does, and raise the failure that ended the thread, if one did."""
        self._stopping.set()
        self._thread.join()
        if self._failed is not None:
            raise self._failed

    def _run(self) -> None:
        while not self._stopping.wait(self._interval):
            try:
                outcome = take_draft(self._opened)
            except StorageBusyError as busy:
                outcome = busy.finding()
            except BaseException as failed:  # noqa: BLE001 - kept for stop() to raise on the caller's thread
                self._failed = failed
                return
            if self._on_pass is not None:
                self._on_pass(outcome)
