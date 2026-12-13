# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The result store (spec 008, FR-048; research R12; security review S4; task review T4).

``ResultStore`` keeps the whole of each result that ``bound()`` cuts, in memory for the server session, behind
opaque retrieve handles. A handle is 128 random bits as 32 lowercase hexadecimal characters, and holds no project,
session or count. The store maps it to the project, the session, the result and the part it names. A result has
one handle for each part that was issued for it, so a later ``result.retrieve`` call is idempotent.

The limits are per session: one result at most ``max_result_bytes``, the session at most ``max_session_bytes``
and ``max_session_results`` results. A save that would pass a session limit drops the oldest results first, and
their handles become the expired case. A save is whole or nothing: a result over the one-result limit, or one
whose save fails, keeps nothing but a marker of its handle, which counts toward both session limits at a fixed
size, ``MARKER_BYTES``, and is dropped oldest first like a result. So the refusal state is bounded too.

A handle the store dropped is remembered, by the handle alone, in a list capped at ``DROPPED_HANDLES_MAX``, so
that its lookup says expired. A handle older than that list is no longer known to the store and gets the unknown
case; the caller's row of ended sessions (a later task) answers it. The bound is a choice, so the store's memory
stays bounded however long the server runs.

A lookup takes the project and the session from the call's ``CallContext`` (spec 011, FR-069). A handle that names
another project is as good as unknown, so it tells nothing; one that names another session of the same project is
expired, as an ended session's handle is (FR-040)."""

from __future__ import annotations

import secrets
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import NewType

from benchhand_contracts import Envelope

from benchhand_core.middleware.step import CallContext

RetrieveHandle = NewType("RetrieveHandle", str)
"""An opaque handle: 32 lowercase hexadecimal characters (the contract's ``RetrieveHandle`` scalar)."""

STORE_RESULT_MAX_BYTES = 16 * 1024 * 1024  # STUB(bhn-5gsb): registry entry envelope.store_max_result_bytes
"""The most bytes of one saved result, 16 MiB (ceiling 256 MiB; FR-048, ADR-0024)."""

STORE_SESSION_MAX_BYTES = 64 * 1024 * 1024  # STUB(bhn-5gsb): registry entry envelope.store_max_session_bytes
"""The most bytes one session's saved results and markers hold, 64 MiB (ceiling 1 GiB; FR-048, ADR-0024)."""

STORE_SESSION_MAX_RESULTS = 256  # STUB(bhn-5gsb): registry entry envelope.store_max_session_results
"""The most results and markers one session holds, 256 (ceiling 4,096; FR-048, ADR-0024)."""

MARKER_BYTES = 256
"""What a marker counts toward the session's byte limit: a fixed size, whatever its handle, project and session."""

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


def _serialise(whole: Envelope) -> bytes:
    return whole.model_dump_json(exclude_none=True).encode()


@dataclass(frozen=True)
class PartFound:
    """A handle that names a saved result: the whole result and the part (1 is the first one after the part
    shown) the handle names."""

    whole: Envelope
    part: int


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
    handles: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Entry:
    project: Path | None
    session: str
    result: _Result
    part: int


@dataclass
class _Session:
    results: OrderedDict[int, _Result] = field(default_factory=OrderedDict)
    size: int = 0


class ResultStore:
    """The session's saved whole results, by handle (FR-048). One store serves one server process; every call
    is safe from any thread."""

    def __init__(
        self,
        *,
        max_result_bytes: int = STORE_RESULT_MAX_BYTES,
        max_session_bytes: int = STORE_SESSION_MAX_BYTES,
        max_session_results: int = STORE_SESSION_MAX_RESULTS,
        serialise: Serialise = _serialise,
    ) -> None:
        self._max_result = max_result_bytes
        self._max_session = max_session_bytes
        self._max_count = max_session_results
        self._serialise = serialise
        self._lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}
        self._dropped: OrderedDict[str, tuple[Path | None, str]] = OrderedDict()
        self._sessions: dict[tuple[Path | None, str], _Session] = {}
        self._counter = 0

    def save(self, context: CallContext, whole: Envelope) -> RetrieveHandle:
        """Save ``whole`` and return the handle of its first part to retrieve. A result over the one-result
        limit, or one whose save fails, keeps nothing but a marker: its handle is refused as not saved. The
        oldest results are dropped first when the session limits need the room, and only once the save has
        succeeded, so a failed save never costs a saved result."""
        data = self._kept(whole)
        with self._lock:
            size = MARKER_BYTES if data is None else len(data)
            result = _Result(data=data, size=size)
            session = self._session(context)
            self._admit(session, size)
            self._counter += 1
            session.results[self._counter] = result
            session.size += size
            return self._issue(context, result, part=1)

    def issue_part(self, context: CallContext, handle: RetrieveHandle, part: int) -> RetrieveHandle | None:
        """A new handle for ``part`` of the result ``handle`` names, or None when ``handle`` doesn't name a saved
        result for this call's project and session. Each part has its own handle (research R12)."""
        with self._lock:
            entry = self._entries.get(handle)
            if entry is None or not _owns(entry, context) or entry.result.data is None:
                return None
            return self._issue(context, entry.result, part=part)

    def lookup(self, context: CallContext, handle: str) -> Lookup:
        """The part ``handle`` names for the call's project and session, or why the store refuses it."""
        with self._lock:
            return self._lookup(context, handle)

    def session_bytes(self, context: CallContext) -> int:
        """The bytes the call's session holds: its saved results and its markers at their fixed size."""
        with self._lock:
            return self._session(context).size

    def session_results(self, context: CallContext) -> int:
        """The results and markers the call's session holds."""
        with self._lock:
            return len(self._session(context).results)

    def _kept(self, whole: Envelope) -> bytes | None:
        """The bytes to keep of ``whole``, or None when nothing is kept: it is over the one-result limit or the
        session's, or serialising it failed."""
        try:
            data = self._serialise(whole)
        except Exception:  # noqa: BLE001 - FR-048: any failed save keeps a marker only, never a half result.
            return None
        if len(data) > min(self._max_result, self._max_session):
            return None
        return data

    def _session(self, context: CallContext) -> _Session:
        return self._sessions.setdefault((context.project_root, context.session_id), _Session())

    def _admit(self, session: _Session, size: int) -> None:
        """Drop the session's oldest results until one more of ``size`` bytes fits both limits."""
        while session.results and (
            len(session.results) + 1 > self._max_count or session.size + size > self._max_session
        ):
            _, oldest = session.results.popitem(last=False)
            session.size -= oldest.size
            self._forget(oldest)

    def _forget(self, result: _Result) -> None:
        """Move the handles of a dropped result to the bounded list of dropped handles."""
        for handle in result.handles:
            entry = self._entries.pop(handle)
            self._dropped[handle] = (entry.project, entry.session)
        result.handles.clear()
        while len(self._dropped) > DROPPED_HANDLES_MAX:
            self._dropped.popitem(last=False)

    def _issue(self, context: CallContext, result: _Result, *, part: int) -> RetrieveHandle:
        handle = secrets.token_hex(16)
        result.handles.append(handle)
        self._entries[handle] = _Entry(context.project_root, context.session_id, result, part)
        return RetrieveHandle(handle)

    def _lookup(self, context: CallContext, handle: str) -> Lookup:
        entry = self._entries.get(handle)
        if entry is not None:
            return self._answer(context, entry)
        dropped = self._dropped.get(handle)
        if dropped is None or dropped[0] != context.project_root:
            return _refuse(HANDLE_UNKNOWN)
        return _refuse(HANDLE_EXPIRED)

    def _answer(self, context: CallContext, entry: _Entry) -> Lookup:
        if entry.project != context.project_root:
            return _refuse(HANDLE_UNKNOWN)
        if entry.session != context.session_id:
            return _refuse(HANDLE_EXPIRED)
        if entry.result.data is None:
            return _refuse(HANDLE_NOT_SAVED)
        return PartFound(whole=Envelope.model_validate_json(entry.result.data), part=entry.part)


def _owns(entry: _Entry, context: CallContext) -> bool:
    return entry.project == context.project_root and entry.session == context.session_id


def _refuse(code: str) -> HandleRefused:
    return HandleRefused(code=code, reason=_REASONS[code])
