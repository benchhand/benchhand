# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s automatic drafts (design-v8.7 §5 Open step 6; M5.1, bead bhn-dvcjf.1; bead bhn-sixao).

:class:`ServerAutosave` keeps one :class:`~benchhand_core.project.autosave.Autosaver` for the project the session
is bound to, so an edit the user made in an editor is drafted within :data:`INTERVAL_SECONDS` with no tool call.
The autosaver takes the drafts, waits while ``<W>/intent`` exists, prunes to its retention and never prunes a head's
target (:mod:`benchhand_core.project.autosave`); this module only decides when one runs. Two servers of one project
may each run one; the project lock serializes their writes.

**Start.** :meth:`ServerAutosave.sync` runs where the session may have bound a project (at the server's start
included) and after every call. It starts an autosaver for the bound folder when none runs and the folder holds an
opened project (``inspect_project``, which writes nothing). A folder no open recorded yet, ``project.not_opened``,
has none until a ``project.open`` records it: that call's ``sync`` is the one that looks again (``opened=True``).
Any other refusal of the inspection, such as a ``benchhand.toml`` an editor has left invalid for a moment, proves
nothing about what the folder holds: the autosaver that runs goes on, and the next ``sync`` looks again. So does a
folder that resolves elsewhere than the session's bound root, a bound folder moved and a symlink to another project
put in its place: nothing is started or replaced for it.

**Replace.** An autosaver whose pass gives ``project.stale_open`` ends its passes, as does one that failed. The next
``sync`` finds it ended and opens the folder's project as it is now, so one runs again for what the folder holds, a
new worktree after a ``git worktree move`` included. A ``project.open`` also compares what the folder holds with what
the running one drafts for, and replaces it when they differ. The old one is stopped before the new one starts: one
whose pass runs past the stop wait stays tracked, and nothing starts until it has ended, so never two run.

**Stop.** :meth:`ServerAutosave.stop` is a step of the server's shutdown cleanup, run on a thread of its own before
the exit deadline (:mod:`benchhand.server.lifecycle`). Nothing starts after it. The autosaver's thread is a
daemon, so it never holds up the process's exit.

**Failures.** A failure never reaches a call or the transport. An autosaver that ends on one, a refused inspection
other than ``project.not_opened``, or a pass that gives a finding other than the two routine waits
(``write.interrupted`` while a write plan is pending, ``storage.busy`` while the project lock is held), its warnings
in a draft taken included, is logged on ``benchhand.server`` as its code or error type alone, never its text, which
may hold a path (FR-005). A code is logged when it first appears, not each pass."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_core.middleware import ProjectSession
from benchhand_core.project import autosave
from benchhand_core.project.autosave import Autosaver
from benchhand_core.project.drafts import Drafted
from benchhand_core.project.open import NOT_OPENED, Opened, Refused, inspect_project
from benchhand_core.project.plan import INTERRUPTED
from benchhand_core.storage.lock import BUSY

__all__ = ["INTERVAL_SECONDS", "ServerAutosave"]

log = logging.getLogger("benchhand.server")

INTERVAL_SECONDS = autosave.INTERVAL_SECONDS
"""Seconds between passes: the design's 30 s. Read when an autosaver starts, so a test that runs the server as a
process can shorten it."""
ROUTINE = frozenset({INTERRUPTED, BUSY})
"""The findings a pass gives while it waits for another writer: not a failure, so not logged."""
ELSEWHERE = "folder.resolves_elsewhere"
"""What a folder that resolves to another place than the session's bound root is logged as."""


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
    """What one autosaver's passes report: each finding code that isn't routine, a pass's own or a draft's warning,
    logged when it first appears after a pass without it."""

    def __init__(self) -> None:
        self._last: frozenset[str] = frozenset()

    def __call__(self, outcome: Drafted | Finding) -> None:
        found = outcome.findings if isinstance(outcome, Drafted) else (outcome,)
        codes = frozenset(each.code for each in found if each.code not in ROUTINE)
        for code in sorted(codes - self._last):
            log.warning("the autosaver's pass gave %s", code)
        self._last = codes


def _failed(failure: BaseException) -> None:
    log.warning("the autosaver ended: %s", type(failure).__name__)


class ServerAutosave:
    """The one autosaver of a server's bound project. Safe to call from any thread. ``join_timeout`` is how long a
    replaced or stopped autosaver is waited for."""

    def __init__(self, session: ProjectSession, *, join_timeout: float = autosave.STOP_WAIT_SECONDS) -> None:
        self._session = session
        self._join_timeout = join_timeout
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._running: tuple[_Site, Autosaver] | None = None
        self._ending: Autosaver | None = None
        """A stopped autosaver whose pass ran past the wait: nothing starts until it has ended."""
        self._unopened = False
        """Whether the folder was last confirmed to hold no opened project: looked at again at the next open."""
        self._noted: str | None = None
        """The code of the inspection's last refusal that was logged, None after one that gave a project."""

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
        if binding is None or self._still_ending():
            return
        held = self._running
        if held is not None and not held[1].running:
            held = self._running = None  # it ended on its own: a stale open, or a failure that was logged
        if not reopened and (self._unopened if held is None else True):
            return  # one runs, or the folder was confirmed unopened and no open has recorded one since
        found = self._inspected(binding.root, held is None)
        if found is not None:
            self._replace(held, found)

    def _still_ending(self) -> bool:
        if self._ending is not None and self._ending.running:
            return True
        self._ending = None
        return False

    def _inspected(self, root: Path, unheld: bool) -> Opened | None:
        """The open project of ``root``, or None: the folder isn't opened, or the inspection proved nothing, and
        the autosaver that runs is left as it is."""
        found = inspect_project(root)
        if isinstance(found, Refused):
            code = found.finding.code
            self._unopened = unheld and code == NOT_OPENED
            self._note(None if code == NOT_OPENED else code)
            return None
        if found.folder != root:  # the bound folder was moved and another project's put in its place
            self._note(ELSEWHERE)
            return None
        self._unopened = False
        self._note(None)
        return found

    def _note(self, code: str | None) -> None:
        if code is not None and code != self._noted:
            log.warning("the autosaver couldn't tell what the folder holds: %s", code)
        self._noted = code

    def _replace(self, held: tuple[_Site, Autosaver] | None, found: Opened) -> None:
        site = _Site.of(found)
        if held is not None:
            if held[0] == site:
                return
            self._running = None
            if not self._end(held[1]):
                self._ending = held[1]  # its pass runs on: the next sync starts the new one once it ended
                return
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

    def _end(self, autosaver: Autosaver) -> bool:
        """Stop ``autosaver``; whether its thread ended. What ended it was logged when it happened, so the failure
        ``stop`` raises again is dropped here; a pass still running past the wait is logged, and its daemon thread
        left to end."""
        try:
            autosaver.stop(self._join_timeout)
        except TimeoutError:
            log.warning("the autosaver's pass didn't end in time")
            return False
        except Exception:  # noqa: BLE001, S110 - the failure was reported by on_failed, or by the pass that raised
            pass
        return True
