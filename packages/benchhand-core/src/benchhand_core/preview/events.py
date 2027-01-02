# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The event source of ``benchhand serve``, ``GET /api/events`` (design-v8.8-m6 §M6.1 Events; bead bhn-bn3w.9.3).

One poller reads the project once a second (:data:`POLL_S`), read-only, and turns what changed since its last read
into events of ``serve/events``:

- the project's version tags: ``version.saved`` for a tag that wasn't there;
- ``<P>/builds/<V>``: ``build.attached`` for a build ref that wasn't there, and ``<P>/build-failed/<V>/<ulid>``:
  ``build.failed`` with the first finding of its log;
- ``refs/tags/release/<tag>`` of a version tag: ``release.composed``;
- the open's recorded flow stage: ``flow.stage_changed``;
- the ``model/build`` jobs of the jobs journal: ``build.queued``, ``build.started``, ``build.finished``,
  ``build.failed`` and ``build.cancelled`` as a job is first seen in, or moves to, each status (bead bhn-fv377: a
  cancelled job was told no event, so a client kept showing it as building).

The journal isn't opened in place. SQLite's ``mode=ro`` still writes a WAL database's ``-shm`` index, and creates
``-wal`` and ``-shm`` when they are absent (tested on Linux, bead bhn-bn3w.9.3), so serve would change the journal's
files. Instead its file and ``-wal`` are copied, each at most :data:`JOURNAL_MAX_BYTES`, into a temporary folder and
the copy is read; a copy whose files changed while it was taken is dropped, and that poll keeps the jobs it read
before. A source that can't be read keeps its last state, so it never reports a change it didn't see.

Events go into a ring of the newest :data:`RING` events. Each event's id is ``<run>-<n>``: the run, a random token
each host draws when it starts, and ``n``, counted from 1 in that run. A stream starts at the newest event, or after
its ``Last-Event-ID`` when the ring still holds it; an id it doesn't hold, older than the ring or of another run,
gets ``resync`` first, and so does a client that fell behind the ring. So a client that reconnects to a restarted
host gets ``resync`` even when its old ``n`` is one the new run holds (bead bhn-a4rv2). At most
:data:`MOST_CLIENTS` streams are open at once.

One bad source never stops or silences the feed. A journal row that doesn't read as a ``model/build`` job is
skipped, an event that doesn't fit the contract is dropped alone, with every other event of its poll kept, and a
poll that fails in any other way keeps the last state and is tried again at the next.

The work of one poll is bounded, whatever the project holds (beads bhn-asfud, bhn-86eah). The walk of the repository's
refs reads at most :data:`MOST_REFS_WALKED` names and keeps at most :data:`MOST_REFS_KEPT`, and a repository with more
than :data:`MOST_TAGS_WALKED` tags of this project (a name that is a tag prefix of it and a valid semver: ``ver-0.1.0``
under ``v`` isn't, nor is a release; a tag of another project named so counts, as a name can't tell it) is read before
any tag's manifest is. Each poll makes one pass: it reads the ref names once, derives the project's prefixes from that
list (its setting's, and those of the versions it saved, read with the cap of an object), and counts the tags by
them, so a prefix the settings no longer name is counted at once and one the project never used is not kept. A pass
that can't finish, its reads failing or a limit passed, leaves the feed degraded, never healthy; a repository past any of these has its tags and refs read as unreadable, so the last state stays and no tag or ref event is told, never a part of them. That is no silence: the
feed is *degraded*, and says so once with ``feed.degraded``, and to each stream that opens, or gets a ``resync``, while
it is. The first poll that reads them again ends it with ``resync``, also when the project was past a limit as serve
started, so the events missed meanwhile are read from the routes. A job the last poll saw live that this poll finds in
neither window nor by its key (the journal holds more live jobs than :data:`MOST_KNOWN_LIVE` and its row is out of the
windows) has an end that can't be told, and degrades the feed the same way. Of the journal,
the rows of a live job (queued or running) and the rows of the others are each looked at newest first, at most
:data:`MOST_JOB_ROWS` of each, so a live build is never hidden by newer rows that are final, and those of at most
:data:`ENTRY_MAX_CHARS` characters are read; a job the last poll saw live is also read by its key, at most
:data:`MOST_KNOWN_LIVE` of them, whatever the windows hold, so its failure or end is never hidden by newer or
oversized rows. A poll looks at the :data:`MOST_NEW_REFS` first new refs, and the rest wait
for the polls after it. A ref is new when its name wasn't read before or it names another object than it did, so a
build ref repaired in place is told once it is whole. So the events of one poll are at most three for each of those
rows, the new tags, and :data:`MOST_NEW_REFS`. ``build.attached`` is told for a ref whose build
is whole by its receipt (:func:`~benchhand_core.kernel.attach.attached_receipt`): a ref that is no whole build of its
version tells nothing. Nothing is written in the project and no lock is taken."""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sqlite3
import tempfile
import threading
from collections import OrderedDict, deque
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.serve.events_schema import ServeEvent
from benchhand_contracts.models.store.build_failed_schema import BuildFailedLog
from pydantic import ValidationError

from benchhand_core.jobs.paths import DATABASE_NAME, STATE_FOLDER
from benchhand_core.kernel.attach import FAILED_LOG, attached_receipt, build_ref
from benchhand_core.preview.kept import KeptBuilds
from benchhand_core.project.build_queue import BUILD_FAILED, BUILDS
from benchhand_core.project.committed import read_blob
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.project.read import Refused
from benchhand_core.project.refs import REF_ROOT
from benchhand_core.project.settings import load_project_settings
from benchhand_core.project.store import Store
from benchhand_core.project.suggest import semver_core
from benchhand_core.project.versions import TAGS, SavedVersions, TooManyVersions, saved_versions
from benchhand_core.storage.inside import read_regular

__all__ = [
    "ENTRY_MAX_CHARS",
    "HEARTBEAT_S",
    "MOST_CLIENTS",
    "MOST_JOB_ROWS",
    "MOST_KNOWN_LIVE",
    "MOST_NEW_REFS",
    "MOST_REFS_KEPT",
    "MOST_REFS_WALKED",
    "MOST_TAGS_WALKED",
    "POLL_S",
    "RING",
    "EventSource",
    "Stream",
]

POLL_S: Final = 1.0
"""How often the poller reads the project, in seconds (an estimate, design-v8.8-m6 §M6.1)."""
HEARTBEAT_S: Final = 15.0
"""The longest a stream goes without a line: a comment line when no event came."""
MOST_CLIENTS: Final = 8
"""The most streams open at once; another is refused with 503."""
RING: Final = 256
"""The most events kept for a client that reconnects with ``Last-Event-ID``."""
_MOST_CURSOR_DIGITS: Final = 18
"""The most digits of an event number a resumed id may carry; the ring never holds a number so long."""
JOURNAL_MAX_BYTES: Final = 64 * 1024 * 1024
"""The most bytes of the journal's file, and of its ``-wal``, the poller copies; past it no job event is read."""
MOST_REFS_WALKED: Final = 100_000
"""The most ref names one poll reads of the repository; past it the refs read as unreadable for that poll."""
MOST_REFS_KEPT: Final = 20_000
"""The most refs of the project's builds, build failures and releases one poll keeps; past it they read as unreadable."""
MOST_TAGS_WALKED: Final = 5_000
"""The most tags the repository may hold for one poll to read the project's versions (each is a tag object and a
manifest read); past it the tags read as unreadable for that poll."""
MOST_NEW_REFS: Final = 64
"""The most new refs one poll looks at (each is a Git read); the rest are looked at by the polls after it."""
MOST_JOB_ROWS: Final = 10_000
"""The most rows of the journal one poll looks at of each kind, live jobs and the others, the newest by row number."""
MOST_KNOWN_LIVE: Final = 500
"""The most jobs the last poll saw live that one poll reads again by their key, whatever the windows of the journal
hold; the newest by job id when there are more."""
ENTRY_MAX_CHARS: Final = 64 * 1024
"""The most characters of a journal row's entry; a row with a longer one is no job event."""
DEFAULT_TAG_PREFIX: Final = "v"
"""The tag prefix of a project whose ``benchhand.toml`` sets none (``[git] tag_prefix``)."""
BUILD_TOOL: Final = "model.build"
_FAILED_JOB = "serve.build_job_failed"
_INTERRUPTED_JOB = "serve.build_job_interrupted"
_LOG_MAX_BYTES = 1024 * 1024
_FAILED_HELD: Final = 4 * RING
"""The most failed jobs the poller remembers as told, so a failure the journal and its ref both show is told once."""
_RELEASES = "refs/tags/release/"
_LIVE: Final = ("queued", "running")
"""The statuses of a job that isn't over: its row isn't moved to the end of the journal when it changes, so the
newest rows of the journal may not hold it."""
_STEPS: Final = {
    "queued": ("queued",),
    "running": ("queued", "running"),
    "succeeded": ("queued", "running", "succeeded"),
    "failed": ("queued", "running", "failed"),
    "interrupted": ("queued", "interrupted"),
    "cancelled": ("queued", "cancelled"),
}
"""The steps a job in each status took, each told once: an interrupted or cancelled job may never have started."""
_JOB_EVENTS: Final = {
    "queued": "build.queued",
    "running": "build.started",
    "succeeded": "build.finished",
    "failed": "build.failed",
    "interrupted": "build.failed",
    "cancelled": "build.cancelled",
}


class _OverLimit(ValueError):
    """A source holds more than one poll reads: it reads as unreadable, so the last state stays."""


def _is_cursor(text: str) -> bool:
    """Whether ``text`` is a short ASCII decimal number: ``str.isdigit`` accepts digits ``int`` rejects, and any length."""
    return text.isascii() and text.isdecimal() and len(text) <= _MOST_CURSOR_DIGITS


@dataclass(frozen=True)
class _State:
    """What one poll read; a field is None when its source couldn't be read."""

    tags: Mapping[str, tuple[str, str]] | None  # version -> (tag name, version commit)
    refs: (
        Mapping[str, str] | None
    )  # ref name -> target of the project's builds and build failures, and release tags
    stage: str | None
    stage_read: bool
    jobs: Mapping[str, tuple[str, str]] | None  # job id -> (status, version) of each model/build job
    over: bool | None = (
        None  # tags or refs past a limit (True), read (False), or failed for another reason (None)
    )


@dataclass
class _Ring:
    events: deque[tuple[int, dict[str, Any]]] = field(default_factory=lambda: deque(maxlen=RING))
    newest: int = 0


class Stream:
    """One open stream: what it sends next, from ``cursor`` on."""

    def __init__(self, source: EventSource, cursor: int, resync: bool) -> None:
        self._source = source
        self.cursor = cursor
        self.resync = resync
        self._notice = source.degraded  # a stream that opens while the feed is degraded is told so

    def next(self, wait_s: float) -> list[tuple[int, dict[str, Any]]] | None:
        """The events after the cursor, waiting up to ``wait_s`` for one; ``[(newest, resync)]`` when the ring no
        longer holds the cursor; None once the source stops."""
        if self.resync:
            self.resync = False
            self.cursor = self._source.newest()  # what the resync advertises, so no older id follows it
            self._notice = self._source.degraded  # a resync reads the routes, not the feed's state
            return [(self.cursor, {"type": "resync"})]
        if self._notice:
            self._notice = False
            return [(self.cursor, {"type": "feed.degraded"})]
        found = self._source.wait(self.cursor, wait_s)
        if found is None:
            return None
        if found and found[0][0] != self.cursor + 1:
            found = [(found[-1][0], {"type": "resync"})]
            self._notice = self._source.degraded
        if found:
            self.cursor = found[-1][0]
        return found


class EventSource:
    """The poller of one project and the ring of its events."""

    def __init__(self, kept: KeptBuilds) -> None:
        self._kept = kept
        self._ring = _Ring()
        self._changed = threading.Condition()
        self._stopping = threading.Event()
        self._clients = 0
        self.run = secrets.token_hex(8)
        """This host's run, the first part of each event's id: another run's id is never resumed."""
        self._failed: OrderedDict[str, None] = OrderedDict()
        self._polling = threading.Lock()
        self._state = self._read(None)
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the poller, from the state read when the source was made."""
        self._thread = threading.Thread(target=self._run, name="serve-events", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the poller and end every stream."""
        self._stopping.set()
        with self._changed:
            self._changed.notify_all()
        if self._thread is not None:
            self._thread.join(POLL_S * 10)

    def newest(self) -> int:
        with self._changed:
            return self._ring.newest

    @property
    def degraded(self) -> bool:
        """Whether the feed can't read the project's tags or refs, which are past a limit, so it tells none of them."""
        return bool(self._state.over)

    def event_id(self, number: int) -> str:
        """The SSE id of this run's event ``number``."""
        return f"{self.run}-{number}"

    @contextlib.contextmanager
    def stream(self, last_event_id: str | None) -> Iterator[Stream | None]:
        """A stream resuming after ``last_event_id``, for the length of the block; None when
        :data:`MOST_CLIENTS` streams are open already."""
        with self._changed:
            opened = None
            if self._clients < MOST_CLIENTS:
                opened = Stream(self, *self._resumed(last_event_id))  # built first: a failure charges no slot
                self._clients += 1
        try:
            yield opened
        finally:
            if opened is not None:
                with self._changed:
                    self._clients -= 1

    def _resumed(self, last_event_id: str | None) -> tuple[int, bool]:
        """Where a stream starts: the newest event with no id, after the id of this run the ring still holds, else
        resync."""
        newest = self._ring.newest
        if last_event_id is None:
            return newest, False
        run, _, number = last_event_id.strip().rpartition("-")
        if run != self.run or not _is_cursor(number):
            return newest, True
        last = int(number)
        oldest = self._ring.events[0][0] if self._ring.events else newest + 1
        if last == newest or oldest - 1 <= last < newest:
            return last, False
        return newest, True

    def wait(self, cursor: int, wait_s: float) -> list[tuple[int, dict[str, Any]]] | None:
        """The events after ``cursor``, waiting up to ``wait_s`` for one; None once the source stops."""
        with self._changed:
            self._changed.wait_for(lambda: self._stopping.is_set() or self._ring.newest > cursor, wait_s)
            if self._stopping.is_set():
                return None
            return [each for each in self._ring.events if each[0] > cursor]

    def poll(self) -> None:
        """Read the project once and add the events of what changed."""
        with self._polling:
            found = self._read(self._state)
            store = self._kept.store()
            held = None if isinstance(store, Finding) else store
            found = _within_new_refs(self._state, found)
            news = _changes(self._state, found, held, self._kept.opened.project_id)
            events = [each for each in news if _fits(each) and self._first(each)]
            self._state = _kept_state(self._state, found)
            if not events:
                return
            with self._changed:
                for event in events:
                    self._ring.newest += 1
                    self._ring.events.append((self._ring.newest, event))
                self._changed.notify_all()

    def _run(self) -> None:
        """Poll until the source stops. A poll that fails keeps the last state and the poller goes on: one bad
        read of the project must never end the feed."""
        while not self._stopping.wait(POLL_S):
            with contextlib.suppress(Exception):  # the poller is the feed's only thread; nothing may end it
                self.poll()

    def _read(self, held: _State | None) -> _State:
        """What the project holds now; ``held`` is what the last poll kept, None at the start."""
        store = self._kept.store()
        tags = refs = None
        over: bool | None = None
        if not isinstance(store, Finding):
            try:
                names, saved = self._walk(store)
                tags = {
                    tag.version: (tag.name, str(tag.commit))
                    for tag in self._kept.tags_of(saved)
                    if tag.commit is not None
                }
                refs = dict(_refs(store.repo, self._kept.opened.project_id, tags, names))
                over = False
            except _OverLimit:
                tags = refs = None  # all or nothing: no tag or ref event is told while a limit is passed
                over = True
            except (OSError, pygit2.GitError, ValueError):
                pass
        opened = inspect_project(self._kept.opened.folder)
        stage = opened.stage if isinstance(opened, Opened) else None
        live = _known_live(held)
        jobs = _jobs(self._kept.opened.folder, live)
        if _lost_live(held, jobs):
            tags = refs = None
            over = True
        return _State(tags, refs, stage, isinstance(opened, Opened), jobs, over)

    def _walk(self, store: Store) -> tuple[list[str], SavedVersions]:
        """One bounded pass over the repository's refs: their names (:func:`_names`), then the project's saved versions
        read from those names alone, at most :data:`MOST_TAGS_WALKED` of them, and the tags counted under the prefix
        of the settings and those of the saved versions. It fails closed: :class:`_OverLimit` when a name or tag limit
        is passed, and also when the read of the names or of the versions fails, since then the prefixes aren't
        known and the count can't be made."""
        opened = self._kept.opened
        current = _current_prefix(opened.folder)
        try:
            names = _names(store.repo)
            _within_tags(names, (current,))  # before any tag object is opened
            saved = saved_versions(
                store.repo, opened.project_id, opened.project_path, names, MOST_TAGS_WALKED
            )
        except TooManyVersions as error:
            raise _OverLimit(f"more than {MOST_TAGS_WALKED} tags") from error
        except (OSError, pygit2.GitError) as error:
            raise _OverLimit("the tag prefixes of the project can't be read") from error
        _within_tags(names, tuple(sorted({current, *saved.prefixes})))
        return names, saved

    def _first(self, event: Mapping[str, Any]) -> bool:
        """Whether ``event`` is news: a job's failure is told once, by the journal or by its failure ref."""
        if event["type"] != "build.failed":
            return True
        if event["job"] in self._failed:
            return False
        self._failed[event["job"]] = None
        if len(self._failed) > _FAILED_HELD:
            self._failed.popitem(last=False)
        return True


def _fits(event: Mapping[str, Any]) -> bool:
    """Whether ``event`` fits ``serve/events``: one that doesn't, from a row or ref of the project that doesn't read
    as it should, is dropped alone."""
    try:
        ServeEvent.model_validate(event)
    except ValidationError:
        return False
    return True


def _names(repo: pygit2.Repository) -> list[str]:
    """The names of the repository's refs; :class:`_OverLimit` once the walk read :data:`MOST_REFS_WALKED`."""
    names: list[str] = []
    for walked, name in enumerate(repo.references, 1):
        if walked > MOST_REFS_WALKED:
            raise _OverLimit(f"more than {MOST_REFS_WALKED} refs")
        names.append(name)
    return names


def _current_prefix(folder: Path) -> str:
    """The ``[git] tag_prefix`` of the project's settings, which is ``v`` unless set."""
    loaded = load_project_settings(folder)
    git = loaded.model.git if loaded.model is not None else None
    return git.tag_prefix if git is not None else DEFAULT_TAG_PREFIX


def _is_own_tag(name: str, prefixes: tuple[str, ...]) -> bool:
    """Whether the ref ``name`` is a version tag of this project by its name: a prefix of the project and a valid
    semver, the rule of :func:`~benchhand_core.project.versions.overlapping`. ``ver-0.1.0`` under ``v`` and
    ``release/v1.0.0`` under ``v`` are not; a tag of another project named so is."""
    tag = name.removeprefix(TAGS)
    return name != tag and any(
        tag.startswith(prefix) and semver_core(tag[len(prefix) :]) is not None for prefix in prefixes
    )


def _within_tags(names: list[str], prefixes: tuple[str, ...]) -> None:
    """:class:`_OverLimit` when ``names`` hold more than :data:`MOST_TAGS_WALKED` tags of this project by name
    (:func:`_is_own_tag`), before one's object is read; the tags of other projects and release tags aren't counted."""
    tags = sum(1 for name in names if _is_own_tag(name, prefixes))
    if tags > MOST_TAGS_WALKED:
        raise _OverLimit(f"more than {MOST_TAGS_WALKED} tags")


def _refs(
    repo: pygit2.Repository, project_id: str, tags: Mapping[str, tuple[str, str]], names: list[str]
) -> Iterator[tuple[str, str]]:
    """The refs of the project's builds and build failures, and its releases, each with what it names now (a ref that
    is gone since the walk is left out); :class:`_OverLimit` once the walk found :data:`MOST_REFS_KEPT`."""
    builds = f"{REF_ROOT}{project_id}/{BUILDS}/"
    failed = f"{REF_ROOT}{project_id}/{BUILD_FAILED}/"
    releases = {f"{_RELEASES}{name}" for name, _ in tags.values()}
    kept = 0
    for name in names:
        if name.startswith((builds, failed)) or name in releases:
            kept += 1
            if kept > MOST_REFS_KEPT:
                raise _OverLimit(f"more than {MOST_REFS_KEPT} refs of the project's builds")
            target = repo.references.get(name)
            if target is not None:
                yield name, str(target.target)


def _is_new(old: Mapping[str, str], name: str, target: str) -> bool:
    """Whether the ref ``name`` at ``target`` is new: unread before, or naming another object than it did."""
    return old.get(name) != target


def _within_new_refs(old: _State, new: _State) -> _State:
    """``new`` with only the first :data:`MOST_NEW_REFS` of its new refs: the rest are left out of its refs, so the
    next poll finds them new again."""
    if old.refs is None or new.refs is None:
        return new
    added = sorted(name for name, target in new.refs.items() if _is_new(old.refs, name, target))
    if len(added) <= MOST_NEW_REFS:
        return new
    left = set(added[MOST_NEW_REFS:])
    return replace(new, refs={name: target for name, target in new.refs.items() if name not in left})


def _kept_state(old: _State, new: _State) -> _State:
    """The state the next poll is compared with: each source as ``new`` read it, or as before when it couldn't."""
    return _State(
        new.tags if new.tags is not None else old.tags,
        new.refs if new.refs is not None else old.refs,
        new.stage if new.stage_read else old.stage,
        new.stage_read or old.stage_read,
        new.jobs if new.jobs is not None else old.jobs,
        new.over if new.over is not None else old.over,
    )


def _changes(old: _State, new: _State, store: Store | None, project_id: str) -> list[dict[str, Any]]:
    """The events from ``old`` to ``new``: saves, job moves, attached and failed builds, releases, then the stage."""
    events: list[dict[str, Any]] = []
    tags = new.tags if new.tags is not None else old.tags or {}
    if old.tags is not None and new.tags is not None:
        for version in sorted(new.tags.keys() - old.tags.keys()):
            name, commit = new.tags[version]
            events.append(
                {"type": "version.saved", "version": version, "tag": name, "version_commit": commit}
            )
    if old.jobs is not None and new.jobs is not None:
        events.extend(_job_changes(old.jobs, new.jobs))
    if old.refs is not None and new.refs is not None and store is not None:
        added = sorted(name for name, target in new.refs.items() if _is_new(old.refs, name, target))
        events.extend(_ref_changes(store, project_id, added, tags))
    if old.stage_read and new.stage_read and new.stage is not None and new.stage != old.stage:
        events.append({"type": "flow.stage_changed", "from": old.stage, "to": new.stage})
    events.extend(_feed_notice(old, new))
    return events


def _feed_notice(old: _State, new: _State) -> list[dict[str, Any]]:
    """``feed.degraded`` when the tags or refs went past a limit, ``resync`` when they are read again: what the feed
    couldn't read is read from the routes."""
    if new.over and not old.over:
        return [{"type": "feed.degraded"}]
    if old.over and new.over is False:
        return [{"type": "resync"}]
    return []


def _job_changes(
    old: Mapping[str, tuple[str, str]], new: Mapping[str, tuple[str, str]]
) -> Iterator[dict[str, Any]]:
    """Each step a ``model/build`` job took since the last poll, in order: a job first seen running was queued first,
    and one first seen finished was queued and started."""
    for job, (status, version) in sorted(new.items()):
        seen = _STEPS.get(old.get(job, ("", ""))[0], ())
        for step in _STEPS.get(status, ()):
            if step in seen:
                continue
            event: dict[str, Any] = {"type": _JOB_EVENTS[step], "job": job, "version": version}
            if step == "failed":
                event["reason"] = _FAILED_JOB
            elif step == "interrupted":
                event["reason"] = _INTERRUPTED_JOB
            yield event


def _ref_changes(
    store: Store, project_id: str, names: list[str], tags: Mapping[str, tuple[str, str]]
) -> Iterator[dict[str, Any]]:
    by_commit = {commit: version for version, (_, commit) in tags.items()}
    by_tag = {f"{_RELEASES}{name}": version for version, (name, _) in tags.items()}
    for name in names:
        if name in by_tag:
            yield {
                "type": "release.composed",
                "version": by_tag[name],
                "tag": name.removeprefix("refs/tags/"),
            }
            continue
        kind, _, rest = name.removeprefix(REF_ROOT).partition("/")[2].partition("/")
        commit = rest.partition("/")[0]
        version = by_commit.get(commit)
        if version is None:
            continue
        found = _ref_event(store, project_id, (name, kind, version, commit))
        if found is not None:
            yield found


def _ref_event(store: Store, project_id: str, ref: tuple[str, str, str, str]) -> dict[str, Any] | None:
    """The event of the new ref ``name`` of ``version``'s builds: attached, when its build is whole by its receipt
    (:func:`~benchhand_core.kernel.attach.attached_receipt`: its commit's parent is the version's commit, and its
    receipt, checks and tree hold together), or failed with its log's job and first error; None for a ref that
    doesn't read, or whose build isn't whole."""
    name, kind, version, version_commit = ref
    try:
        commit = store.repo.references[name].peel(pygit2.Commit)
        if kind == BUILDS:
            return _attached_event(store, project_id, (name, version, version_commit), commit)
    except (KeyError, ValueError, pygit2.GitError, OSError):
        return None
    log = _failed_log(commit) if kind == BUILD_FAILED else None
    if log is None:
        return None
    reason = next((each.code for each in log.findings if each.severity.value == "error"), _FAILED_JOB)
    return {"type": "build.failed", "job": log.job_id, "version": version, "reason": reason}


def _attached_event(
    store: Store, project_id: str, ref: tuple[str, str, str], commit: pygit2.Commit
) -> dict[str, Any] | None:
    """``build.attached`` for the build ref ``name`` at ``commit``, None unless ``name`` is exactly the canonical
    ``<P>/builds/<V>`` of the version commit ``V`` that labels the event as ``version``, and that is ``V``'s whole
    build: a longer ref name is no build of ``V``."""
    name, version, version_commit = ref
    if name != build_ref(project_id, version_commit):
        return None
    whole = attached_receipt(store, project_id, pygit2.Oid(hex=version_commit))
    if isinstance(whole, Finding) or whole.commit != commit.id:
        return None
    return {"type": "build.attached", "version": version, "build_commit": str(commit.id)}


def _failed_log(commit: pygit2.Commit) -> BuildFailedLog | None:
    try:
        data = read_blob(commit.tree, FAILED_LOG, cap=_LOG_MAX_BYTES)
        return None if isinstance(data, Refused) else BuildFailedLog.model_validate_json(data)
    except (KeyError, ValueError, pygit2.GitError, ValidationError):
        return None


def _known_live(held: _State | None) -> dict[str, str]:
    """The jobs the last poll saw live, with their versions: the newest :data:`MOST_KNOWN_LIVE` by job id."""
    if held is None or held.jobs is None:
        return {}
    live = sorted((job for job, (status, _) in held.jobs.items() if status in _LIVE), reverse=True)
    return {job: held.jobs[job][1] for job in live[:MOST_KNOWN_LIVE]}


def _lost_live(held: _State | None, jobs: Mapping[str, tuple[str, str]] | None) -> bool:
    """Whether a job the last poll saw live is missing from ``jobs``: the windows and the keys read didn't reach it
    (more live jobs than :data:`MOST_KNOWN_LIVE`, and its row among the newest of the others, or gone), so how it
    ended can't be told. The feed is degraded then, which clears a client's running builds, and ends with a ``resync``
    once every job it knows is read again."""
    if held is None or held.jobs is None or jobs is None:
        return False
    return any(status in _LIVE and job not in jobs for job, (status, _) in held.jobs.items())


def _jobs(folder: Path, known: Mapping[str, str] | None = None) -> dict[str, tuple[str, str]] | None:
    """Each ``model/build`` job of the journal, read from a copy of its files, or None when no whole copy was
    taken. A project with no journal yet has no job. ``known`` are the jobs seen live by the last poll, with their
    versions: each is also read by its key, so the windows of the journal never hide how it went on."""
    database = folder / STATE_FOLDER / DATABASE_NAME
    wal = database.with_name(f"{DATABASE_NAME}-wal")
    before = _identity(database), _identity(wal)
    if before[0] is None:
        return {}
    with tempfile.TemporaryDirectory(prefix="benchhand-serve-") as scratch:
        copy = Path(scratch) / DATABASE_NAME
        try:
            copy.write_bytes(read_regular(database, JOURNAL_MAX_BYTES))
            if before[1] is not None:
                copy.with_name(wal.name).write_bytes(read_regular(wal, JOURNAL_MAX_BYTES))
        except (OSError, ValueError):
            return None
        if (_identity(database), _identity(wal)) != before:
            return None
        return _read_copy(copy, known or {})


def _identity(path: Path) -> tuple[int, int, int] | None:
    try:
        found = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return None
    return found.st_ino, found.st_size, found.st_mtime_ns


def _read_copy(copy: Path, known: Mapping[str, str]) -> dict[str, tuple[str, str]] | None:
    try:
        connection = sqlite3.connect(copy, isolation_level=None)
    except sqlite3.Error:
        return None
    try:
        rows = [*_rows(connection, _LIVE, "IN"), *_rows(connection, _LIVE, "NOT IN")]
        moved = _known_rows(connection, known)
    except sqlite3.Error:
        return None
    finally:
        connection.close()
    found: dict[str, tuple[str, str]] = {}
    for job, status, entry in rows:
        version = _build_version(entry)
        if version is not None:
            found[str(job)] = (str(status), version)
    for job, status in moved:
        found.setdefault(str(job), (str(status), known[str(job)]))
    return found


def _known_rows(connection: sqlite3.Connection, known: Mapping[str, str]) -> list[tuple[Any, Any]]:
    """The status of each job of ``known``, read by its key: its row's entry isn't read, since its version is
    known, so an oversized row hides nothing."""
    if not known:
        return []
    return connection.execute(
        "SELECT job_id, status FROM jobs WHERE job_id IN (SELECT value FROM json_each(?))",
        (json.dumps(list(known)),),
    ).fetchall()


def _rows(
    connection: sqlite3.Connection, statuses: tuple[str, ...], match: str
) -> list[tuple[Any, Any, Any]]:
    """The newest :data:`MOST_JOB_ROWS` rows whose status is (``match`` ``IN``) or isn't (``NOT IN``) one of
    ``statuses``, those with an entry of at most :data:`ENTRY_MAX_CHARS` characters. The limit is taken before the
    length is read, so the rows looked at are bounded, not only those returned."""
    marks = ", ".join("?" for _ in statuses)
    return connection.execute(
        "SELECT job_id, status, entry FROM ("  # noqa: S608 - the marks are placeholders, the match is a constant
        f"SELECT job_id, status, entry FROM jobs WHERE status {match} ({marks}) ORDER BY rowid DESC LIMIT ?"
        ") WHERE length(entry) <= ?",
        (*statuses, MOST_JOB_ROWS, ENTRY_MAX_CHARS),
    ).fetchall()


def _build_version(entry: object) -> str | None:
    try:
        document = json.loads(entry) if isinstance(entry, str) else None
    except ValueError:
        return None
    if not isinstance(document, dict) or document.get("tool") != BUILD_TOOL:
        return None
    arguments = document.get("arguments")
    version = arguments.get("version") if isinstance(arguments, dict) else None
    return version if isinstance(version, str) else None
