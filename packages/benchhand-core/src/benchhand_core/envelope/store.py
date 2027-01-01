# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The result store (spec 008, FR-048; research R12; security review S4; task review T4).

``ResultStore`` keeps the whole of each result that ``bound()`` cuts, in memory for the server session, behind
opaque retrieve handles. A handle is 128 random bits as 32 lowercase hexadecimal characters, and holds no project,
session or count. The store maps it to the project, the session, the result and the part it names. A result has
one handle for each part that was issued for it, so a later ``result.retrieve`` call is idempotent.

The limits are per session, whatever the projects its calls name (one budget for the session; each entry keeps its own
project, which every lookup checks), and registry entries of the ``envelope`` table (``envelope/limits.py``; the caller
passes the effective values, and the defaults apply otherwise): one result at most ``max_result_bytes``, the session at most ``max_session_bytes``
and ``max_session_results`` results. A save that would pass a session limit drops the oldest results first, and
their handles become the expired case. A save is whole or nothing: a result over the one-result limit, or one
whose save fails, keeps nothing but a marker of its handle, which counts toward both session limits at a fixed
size, ``MARKER_BYTES``, and is dropped oldest first like a result. Markers have a cap of their own,
``MARKERS_MAX``, whatever the result limit. A store whose session budget is under one marker is refused when it is
made; a marker that can't fit anyway (a session that holds no results) is not kept, and its handle is expired. So the
refusal state is bounded too.

A result has one handle for each part, issued once: a second ``issue_part`` for the same part returns the same
handle, and a result has at most ``PART_HANDLES_MAX`` handles, so the handles don't grow with the calls.

A handle the store dropped is remembered, by the handle alone, in a list capped at ``DROPPED_HANDLES_MAX``, so
that its lookup says expired. Once that list has dropped a handle of a project and session, a well-formed handle
that is unknown for that project and session says expired too (FR-048), since it may be the one dropped. Another
project's handle stays unknown. The bound is a choice, so the store's memory stays bounded however long the server
runs.

A lookup takes the project and the session from the call's ``CallContext`` (spec 011, FR-069). A handle that names
another project is as good as unknown, so it tells nothing; one that names another session of the same project is
expired, as an ended session's handle is (FR-040).

With a project open, each saved handle also gets a row in the ``result_handles`` table (``handle_rows``), which
``result.retrieve`` reads to refuse an expired handle with the call to run again. The store writes it and never
reads it: a lookup answers from memory alone."""

from __future__ import annotations

import re
import secrets
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NewType

from benchhand_contracts import Envelope
from pydantic import TypeAdapter

from benchhand_core.config import in_force
from benchhand_core.envelope.delivered import Delivered
from benchhand_core.envelope.handle_rows import HandleRows
from benchhand_core.envelope.limits import ENTRIES
from benchhand_core.middleware.step import CallContext, JsonObject

RESULT_ENTRY = ENTRIES["envelope.store_max_result_bytes"]
SESSION_ENTRY = ENTRIES["envelope.store_max_session_bytes"]
COUNT_ENTRY = ENTRIES["envelope.store_max_session_results"]

RetrieveHandle = NewType("RetrieveHandle", str)
"""An opaque handle: 32 lowercase hexadecimal characters (the contract's ``RetrieveHandle`` scalar)."""

MARKER_BYTES = 256
"""What a marker counts toward the session's byte limit: a fixed size, whatever its handle, project and session."""

MARKERS_MAX = 256
"""The most markers one session keeps, whatever the result limit."""

PART_HANDLES_MAX = 256
"""The most handles one saved result has, one for each part issued."""

DROPPED_HANDLES_MAX = 4_096
"""The most dropped handles the store remembers, so that they say expired."""

HANDLE_EXPIRED = "envelope.handle_expired"
HANDLE_UNKNOWN = "envelope.handle_unknown"
HANDLE_NOT_SAVED = "envelope.handle_not_saved"

EXPIRED_REASON = (
    "The handle belongs to an ended session, or its saved result was dropped to make room for newer ones."
)
UNKNOWN_REASON = "The handle names no saved result."
NOT_SAVED_REASON = (
    "The result wasn't kept: it was over the size the store holds, or saving it failed. "
    "The command line prints the result whole."
)

_REASONS = {
    HANDLE_EXPIRED: EXPIRED_REASON,
    HANDLE_UNKNOWN: UNKNOWN_REASON,
    HANDLE_NOT_SAVED: NOT_SAVED_REASON,
}

Serialise = Callable[[Envelope], bytes]

_ENVELOPE = TypeAdapter(Envelope)
_WELL_FORMED = re.compile(r"[0-9a-f]{32}")


def serialise_whole(whole: Envelope) -> bytes:
    """The JSON of ``whole`` as bytes, without a text copy beside them: the contract's names, and every field that
    was set, so a ``null`` the contract requires, such as a job's ``idempotencyKey``, stays."""
    return _ENVELOPE.dump_json(whole, by_alias=True, exclude_unset=True)


@dataclass(frozen=True)
class Cursor:
    """Where a part starts in a saved whole, as ``next_part`` reads it: a flat position past the findings and the
    marked list items, whether the payload's unmarked fields were shown, and how many a stand-in named. After a
    fallback, ``metadata`` is the saved metadata still to return: the index of its field (guidance, reason, next
    actions, artifacts, stamp) and the offset in it, a character or an item. None when none remains (FR-054)."""

    position: int = 0
    payload_shown: bool = False
    fields_named: int = 0
    metadata: tuple[int, int] | None = None


@dataclass(frozen=True)
class PartFound:
    """A handle that names a saved result: the whole result, the part (1 is the first one after the part
    shown) the handle names, and where that part starts."""

    whole: Envelope
    part: int
    cursor: Cursor = field(default_factory=Cursor)
    tool: str | None = None
    """The name of the tool whose result this is, as ``save`` was told, whatever the whole's stamp holds."""
    lossy: bool = False
    """A part of the result that was retrieved held a stand-in, or a refit dropped findings (``mark_lossy``), so no
    caller was served it whole."""
    dropped: bool = False
    """A refit dropped findings from the result and the fallback counted them (``mark_lossy``): ``lossy`` for that
    cause."""


@dataclass(frozen=True)
class HandleRefused:
    """A handle the store refuses: the finding ``code`` and the reason, which holds no tool name, argument or
    project."""

    code: str
    reason: str


Lookup = PartFound | HandleRefused


@dataclass(eq=False)
class _Result:
    """One saved result, or a marker when ``data`` is None, with the handles issued for it."""

    data: bytes | None
    size: int
    tool: str | None = None
    lossy: bool = False
    dropped: bool = False
    handles: dict[tuple[int, Cursor], str] = field(default_factory=dict)
    """The handle of each part issued, by part number and the cursor the part starts at."""


@dataclass(frozen=True)
class _Entry:
    project: Path | None
    session: str
    result: _Result
    part: int
    cursor: Cursor = field(default_factory=Cursor)


@dataclass
class _Session:
    results: OrderedDict[int, _Result] = field(default_factory=OrderedDict)
    markers: set[int] = field(default_factory=set)
    size: int = 0


class ResultStore:
    """The session's saved whole results, by handle (FR-048). One store serves one server process; every call
    is safe from any thread."""

    def __init__(
        self,
        *,
        max_result_bytes: int | None = None,
        max_session_bytes: int | None = None,
        max_session_results: int | None = None,
        serialise: Serialise = serialise_whole,
        rows: HandleRows | None = None,
    ) -> None:
        if max_session_bytes is not None and max_session_bytes < MARKER_BYTES:
            msg = f"the session budget {max_session_bytes} is under one marker ({MARKER_BYTES} bytes)"
            raise ValueError(msg)
        # A limit given here is the store's own. One left out is the ``envelope.store_max_*`` limit in force for the
        # call that saves (``config.in_force``: the project's, as bound), else its default (bead bhn-04j49).
        self._given = (max_result_bytes, max_session_bytes, max_session_results)
        self._serialise = serialise
        self.rows = HandleRows() if rows is None else rows
        """The ``result_handles`` table the store writes a row to for each result it saves."""
        self.delivered = Delivered()
        """The digests each project and session was served whole, which ``end_session`` forgets."""
        self._lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}
        self._dropped: OrderedDict[str, tuple[Path | None, str]] = OrderedDict()
        self._overflowed: set[tuple[Path | None, str]] = set()
        self._sessions: dict[str, _Session] = {}
        self._counter = 0

    def save(
        self,
        context: CallContext,
        whole: Envelope,
        *,
        serialised: bytes | None = None,
        tool: str | None = None,
        arguments: JsonObject | None = None,
    ) -> RetrieveHandle:
        """Save ``whole`` and return the handle of its first part to retrieve. A result over the one-result
        limit, or one whose save fails, keeps nothing but a marker: its handle is refused as not saved. The
        oldest results are dropped first when the session limits need the room, and only once the save has
        succeeded, so a failed save never costs a saved result. A caller that already holds the store's
        serialisation of ``whole`` (``serialise_whole``) passes it as ``serialised``, so a large result is
        serialised once. A store made with a serialiser of its own ignores it and serialises ``whole`` itself. ``tool``
        is the name of the tool whose result ``whole`` is, kept with it so that a result with no provenance stamp can
        still be retrieved (FR-045). ``arguments`` are the original call's, kept in the ``result_handles`` row when
        the tool is a ``read`` tool (FR-040); None keeps none."""
        handle = self._saved(context, whole, serialised, tool)
        self.rows.write(context, handle, tool, arguments)
        return handle

    def _max_result(self) -> int:
        """The most bytes of one saved result."""
        return self._given[0] or in_force.value(RESULT_ENTRY)

    def _max_session(self) -> int:
        """The most bytes one session's saved results and markers hold. A limit in force under one marker's size
        holds no marker either: each result saved under it is expired at once, never kept over the limit."""
        return self._given[1] or in_force.value(SESSION_ENTRY)

    def _max_count(self) -> int:
        """The most results and markers one session holds; an explicit 0 holds none."""
        given = self._given[2]
        return in_force.value(COUNT_ENTRY) if given is None else given

    def _saved(
        self, context: CallContext, whole: Envelope, serialised: bytes | None, tool: str | None
    ) -> RetrieveHandle:
        data = self._kept(whole, serialised)
        with self._lock:
            size = MARKER_BYTES if data is None else len(data)
            if self._max_count() < 1 or size > self._max_session():
                return self._expired(context)
            session = self._sessions.setdefault(context.session_id, _Session())
            self._admit(session, size, marker=data is None)
            self._counter += 1
            result = _Result(data=data, size=size, tool=tool)
            session.results[self._counter] = result
            if data is None:
                session.markers.add(self._counter)
            session.size += size
            return self._issue(context, result, part=1)

    def set_cursor(self, context: CallContext, handle: RetrieveHandle, cursor: Cursor) -> None:
        """Say where the part ``handle`` names starts. A handle the call doesn't own, or one of no saved result,
        is left as it is."""
        with self._lock:
            entry = self._entries.get(handle)
            if entry is not None and _owns(entry, context) and entry.result.data is not None:
                self._entries[handle] = replace(entry, cursor=cursor)

    def replace_whole(self, context: CallContext, handle: RetrieveHandle, whole: Envelope) -> None:
        """Keep ``whole`` in place of the saved result ``handle`` names, under the same handles: outbound validation
        withheld parts of the result after it was saved, and those never stay in the store (spec 011 FR-037). A
        ``whole`` the store can't keep leaves a marker, so its handles are refused as not saved. A handle the call
        doesn't own, or one of no saved result, is left as it is."""
        data = self._kept(whole, None)
        with self._lock:
            entry = self._entries.get(handle)
            if entry is None or not _owns(entry, context) or entry.result.data is None:
                return
            session = self._sessions[entry.session]
            result = entry.result
            size = MARKER_BYTES if data is None else len(data)
            if (
                size > self._max_session()
            ):  # not even its marker fits: the result is dropped, its handles expired
                self._drop(session, next(key for key, held in session.results.items() if held is result))
                return
            session.size += size - result.size
            result.data, result.size = data, size
            if data is None:
                session.markers.update(key for key, held in session.results.items() if held is result)

    def mark_lossy(self, context: CallContext, handle: RetrieveHandle, *, dropped: bool = False) -> None:
        """Note that a part retrieved of the result ``handle`` names held a stand-in, or, with ``dropped``, that a
        refit dropped findings from it: its ``PartFound`` says lossy from now on, and ``dropped`` in the second case.
        A handle the call doesn't own, or one of no saved result, is left as it is."""
        with self._lock:
            entry = self._entries.get(handle)
            if entry is not None and _owns(entry, context):
                entry.result.lossy = True
                entry.result.dropped = entry.result.dropped or dropped

    def issue_part(
        self, context: CallContext, handle: RetrieveHandle, part: int, cursor: Cursor | None = None
    ) -> RetrieveHandle | None:
        """The handle of ``part`` of the result ``handle`` names, starting at ``cursor``, or None when ``handle``
        doesn't name a saved result for this call's project and session, ``part`` is under 1, or the result has
        its most handles. Each part has its own handle, and asking again for a part returns the same one, with
        its first cursor (research R12)."""
        with self._lock:
            entry = self._entries.get(handle)
            if entry is None or not _owns(entry, context) or entry.result.data is None or part < 1:
                return None
            at = Cursor() if cursor is None else cursor
            known = entry.result.handles.get((part, at))
            if known is not None:
                return RetrieveHandle(known)
            if len(entry.result.handles) >= PART_HANDLES_MAX:
                return None
            return self._issue(context, entry.result, part=part, cursor=at)

    def lookup(self, context: CallContext, handle: str) -> Lookup:
        """The part ``handle`` names for the call's project and session, or why the store refuses it."""
        with self._lock:
            return self._lookup(context, handle)

    def same_result(self, context: CallContext, handle: str, other: str) -> bool:
        """Whether ``handle`` and ``other`` both name one saved result the call owns: parts of one whole, so a cursor
        read from one places a part of the other."""
        with self._lock:
            first, second = self._entries.get(handle), self._entries.get(other)
            return (
                first is not None
                and second is not None
                and first.result is second.result
                and _owns(first, context)
                and _owns(second, context)
            )

    def session_bytes(self, context: CallContext) -> int:
        """The bytes the call's session holds: its saved results and its markers at their fixed size."""
        with self._lock:
            session = self._sessions.get(context.session_id)
            return 0 if session is None else session.size

    def session_results(self, context: CallContext) -> int:
        """The results and markers the call's session holds."""
        with self._lock:
            session = self._sessions.get(context.session_id)
            return 0 if session is None else len(session.results)

    def session_handles(self, context: CallContext) -> int:
        """The live handles of the call's session."""
        with self._lock:
            session = self._sessions.get(context.session_id)
            return 0 if session is None else sum(len(r.handles) for r in session.results.values())

    def open_sessions(self) -> int:
        """The sessions the store holds a budget for. Only a save opens one."""
        with self._lock:
            return len(self._sessions)

    def end_session(self, session_id: str) -> None:
        """End the session: drop its results and markers, so that its handles are expired (FR-040), and forget the
        digests it was served whole."""
        with self._lock:
            session = self._sessions.pop(session_id, _Session())
            for key in list(session.results):
                self._drop(session, key)
        self.delivered.end_session(session_id)

    def _kept(self, whole: Envelope, serialised: bytes | None) -> bytes | None:
        """The bytes to keep of ``whole``, or None when nothing is kept: it is over the one-result limit or the
        session's, or serialising it failed."""
        try:
            data = (
                serialised
                if serialised is not None and self._serialise is serialise_whole
                else self._serialise(whole)
            )
        except Exception:  # noqa: BLE001 - FR-048: any failed save keeps a marker only, never a half result.
            return None
        if len(data) > min(self._max_result(), self._max_session()):
            return None
        return data

    def _admit(self, session: _Session, size: int, *, marker: bool) -> None:
        """Drop the session's oldest results, and its oldest marker when it holds ``MARKERS_MAX``, until one more
        of ``size`` bytes fits every limit."""
        while marker and len(session.markers) >= MARKERS_MAX:
            self._drop(session, min(session.markers))
        while session.results and (
            len(session.results) + 1 > self._max_count() or session.size + size > self._max_session()
        ):
            self._drop(session, next(iter(session.results)))

    def _drop(self, session: _Session, key: int) -> None:
        result = session.results.pop(key)
        session.markers.discard(key)
        session.size -= result.size
        self._forget(result)

    def _forget(self, result: _Result) -> None:
        """Move the handles of a dropped result to the bounded list of dropped handles."""
        for handle in result.handles.values():
            entry = self._entries.pop(handle)
            self._remember(handle, entry.project, entry.session)
        result.handles.clear()

    def _remember(self, handle: str, project: Path | None, session: str) -> None:
        self._dropped[handle] = (project, session)
        while len(self._dropped) > DROPPED_HANDLES_MAX:
            _, aged = self._dropped.popitem(last=False)
            self._overflowed.add(aged)

    def _expired(self, context: CallContext) -> RetrieveHandle:
        """A handle for a result that fits no session: it is born dropped."""
        handle = secrets.token_hex(16)
        self._remember(handle, context.project_root, context.session_id)
        return RetrieveHandle(handle)

    def _issue(
        self, context: CallContext, result: _Result, *, part: int, cursor: Cursor | None = None
    ) -> RetrieveHandle:
        handle = secrets.token_hex(16)
        at = Cursor() if cursor is None else cursor
        result.handles[part, at] = handle
        self._entries[handle] = _Entry(context.project_root, context.session_id, result, part, at)
        return RetrieveHandle(handle)

    def _lookup(self, context: CallContext, handle: str) -> Lookup:
        entry = self._entries.get(handle)
        if entry is not None:
            return self._answer(context, handle, entry)
        dropped = self._dropped.get(handle)
        if dropped is not None and dropped[0] == context.project_root:
            return _refuse(HANDLE_EXPIRED)
        return self._absent(context, handle)

    def _absent(self, context: CallContext, handle: str) -> HandleRefused:
        """The refusal of a handle that names nothing the call may see: unknown, but expired once the caller's
        dropped history has overflowed, whatever the cause, so the two causes can't be told apart."""
        if _WELL_FORMED.fullmatch(handle) and (context.project_root, context.session_id) in self._overflowed:
            return _refuse(HANDLE_EXPIRED)
        return _refuse(HANDLE_UNKNOWN)

    def _answer(self, context: CallContext, handle: str, entry: _Entry) -> Lookup:
        if entry.project != context.project_root:
            return self._absent(context, handle)
        if entry.session != context.session_id:
            return _refuse(HANDLE_EXPIRED)
        if entry.result.data is None:
            return _refuse(HANDLE_NOT_SAVED)
        return PartFound(
            whole=Envelope.model_validate_json(entry.result.data),
            part=entry.part,
            cursor=entry.cursor,
            tool=entry.result.tool,
            lossy=entry.result.lossy,
            dropped=entry.result.dropped,
        )


def _owns(entry: _Entry, context: CallContext) -> bool:
    return entry.project == context.project_root and entry.session == context.session_id


def _refuse(code: str) -> HandleRefused:
    return HandleRefused(code=code, reason=_REASONS[code])
