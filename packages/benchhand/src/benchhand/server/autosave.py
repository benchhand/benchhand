# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s automatic drafts (design-v8.7 §5 Open step 6; M5.1, bead bhn-dvcjf.1; bead bhn-sixao).

:class:`ServerAutosave` keeps one :class:`~benchhand_core.project.autosave.Autosaver` for the project the session
is bound to, so an edit the user made in an editor is drafted within :data:`INTERVAL_SECONDS` with no tool call.
The autosaver takes the drafts, waits while ``<W>/intent`` exists, prunes to its retention and never prunes a head's
target (:mod:`benchhand_core.project.autosave`); this module only decides when one runs.

**Start.** :meth:`ServerAutosave.sync` runs wherever the session may have bound a project, and after every call.
It starts an autosaver for the bound folder when none runs and the folder holds an opened project
(``inspect_project``, which writes nothing). A folder no open recorded yet has none until a ``project.open``
records it: that call's ``sync`` is the one that looks again (``opened=True``).

**Replace.** An autosaver whose pass gives ``project.stale_open`` ends its passes, as does one that failed. The next
``sync`` finds it ended and opens the folder's project as it is now, so one runs again for what the folder holds, a
new worktree after a ``git worktree move`` included. A ``project.open`` also compares what the folder holds with what
the running one drafts for, and replaces it when they differ. The old one is stopped before the new one starts, so
never two run.

**Stop.** :meth:`ServerAutosave.stop` is a step of the server's shutdown cleanup, run on a thread of its own before
the exit deadline (:mod:`benchhand.server.lifecycle`). Nothing starts after it. The autosaver's thread is a
daemon, so it never holds up the process's exit.

**Failures.** A failure never reaches a call or the transport. An autosaver that ends on one, or a pass that gives
a finding other than the two routine waits (``write.interrupted`` while a write plan is pending, ``storage.busy``
while the project lock is held), is logged on ``benchhand.server`` as its code or error type alone, never its text,
which may hold a path (FR-005). A finding is logged when its code changes, not each pass."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

from benchhand_contracts import Finding
from benchhand_core.middleware import ProjectSession
from benchhand_core.project import autosave
from benchhand_core.project.autosave import Autosaver
from benchhand_core.project.drafts import Drafted
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.project.plan import INTERRUPTED
from benchhand_core.storage.lock import BUSY

__all__ = ["INTERVAL_SECONDS", "ServerAutosave"]

log = logging.getLogger("benchhand.server")

INTERVAL_SECONDS = autosave.INTERVAL_SECONDS
"""Seconds between passes: the design's 30 s. Read when an autosaver starts, so a test that runs the server as a
process can shorten it."""
ROUTINE = frozenset({INTERRUPTED, BUSY})
"""The findings a pass gives while it waits for another writer: not a failure, so not logged."""


@dataclass(frozen=True)
class _Site:
    """What an autosaver drafts for: the identity of one open of the folder, whatever else that open reported."""

    folder: str
    project_id: str
    worktree_id: str
    project_path: str

    @classmethod
    def of(cls, opened: Opened) -> _Site:
        return cls(str(opened.folder), opened.project_id, opened.worktree_id, opened.project_path)


class _Passes:
    """What one autosaver's passes report: a finding that isn't routine, logged when its code changes."""

    def __init__(self) -> None:
        self._last: str | None = None

    def __call__(self, outcome: Drafted | Finding) -> None:
        code = outcome.code if isinstance(outcome, Finding) and outcome.code not in ROUTINE else None
        if code is not None and code != self._last:
            log.warning("the autosaver's pass gave %s", code)
        self._last = code


def _failed(failure: BaseException) -> None:
    log.warning("the autosaver ended: %s", type(failure).__name__)


class ServerAutosave:
    """The one autosaver of a server's bound project. Safe to call from any thread."""

    def __init__(self, session: ProjectSession) -> None:
        self._session = session
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._running: tuple[_Site, Autosaver] | None = None
        self._unopened = False
        """Whether the folder held no opened project when last looked at: looked at again at the next open."""

    def sync(self, *, opened: bool = False) -> None:
        """Make the autosaver run for the bound project: start it when none runs and the folder holds an opened
        project, and with ``opened``, after a ``project.open``, replace one that drafts for another open of the
        folder. Does nothing while unbound or after :meth:`stop`. Never raises."""
        try:
            with self._lock:
                if not self._closed.is_set():
                    self._sync(opened)
        except Exception as failure:  # noqa: BLE001 - autosave is optional: nothing it raises reaches a call
            log.warning("the autosaver didn't start: %s", type(failure).__name__)

    def _sync(self, reopened: bool) -> None:
        binding = self._session.binding()
        if binding is None:
            return
        held = self._running
        if not reopened and (self._unopened if held is None else held[1].running):
            return  # one runs, or the folder held no opened project and no open has recorded one since
        found = inspect_project(binding.root)
        site = _Site.of(found) if isinstance(found, Opened) else None
        self._unopened = site is None
        if held is not None:
            if held[1].running and held[0] == site:
                return
            self._end(held[1])
            self._running = None
        if isinstance(found, Opened) and site is not None:
            started = Autosaver(found, interval=INTERVAL_SECONDS, on_pass=_Passes(), on_failed=_failed)
            started.start()
            self._running = (site, started)

    def stop(self) -> None:
        """Stop the autosaver, after the pass that runs now, and start none again. A step of the shutdown cleanup."""
        self._closed.set()
        with self._lock:
            held, self._running = self._running, None
        if held is not None:
            self._end(held[1])

    @staticmethod
    def _end(autosaver: Autosaver) -> None:
        """Stop ``autosaver``. What ended its thread was logged when it happened, so the failure ``stop`` raises again
        is dropped here; a pass still running past the stop wait is logged, and its daemon thread left to end."""
        try:
            autosaver.stop()
        except TimeoutError:
            log.warning("the autosaver's pass didn't end in time")
        except Exception:  # noqa: BLE001, S110 - the failure was reported by on_failed, or by the pass that raised
            pass
