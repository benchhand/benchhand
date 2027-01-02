# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.read`` tool body (bead bhn-1co8s), the baseline tool of spec 014's record resources (FR-033,
FR-052; ADR-0018, readable content), on the v8 project folder (design-v8.7 §1; bead bhn-yxm1r.7).

It returns the text of one file of the project folder, named by its project-relative path, such as
``benchhand.toml`` or ``parts/LMP-0001/part.toml``. The input contract keeps the path lexically relative: no ``.``
or ``..`` segment, no backslash, no NUL and no leading ``/``. The body resolves the path with links followed, as
ADR-0026 allows, and gives ``record.path_outside`` for a path that then lies outside the project folder, without
reading it. Git's and benchhand's own state isn't the record: a path into ``.git/``, or into ``.benchhand/`` other
than the committed ``.benchhand/version/``, named or resolved, is ``record.path_outside`` too, so a remote's
credentials in ``.git/config`` never reach a result.

The path is resolved once, and that one target is checked against the private-path rule, read and reported, so a link
swapped meanwhile can't make the bytes and the reported path disagree. The read itself is M1.4's bounded one that
every v8 loader uses (``project.read.read_resolved``, which ``read_bytes`` runs after its own resolution), under the
same cap (``TOML_CAP_BYTES``), so its refusals are the loaders' and name the path as given: ``record.missing``,
``record.path_refused`` for a folder, a FIFO (refused before it is opened) or another file that isn't regular,
``record.too_large``, refused unread, and ``record.unreadable`` for a file the system won't read or a link loop.
Text that isn't UTF-8 is ``record.unreadable`` too, since a file the agent reads need not be TOML. Each is an
``error`` with its finding and no payload, and a call with no project is one too.

The text is returned as written, an empty file as the empty text, with the sha256 of its bytes, which ``record.edit``
takes as the start of an edit: the body doesn't parse it or check it against its
contract, so the agent can read a file it is about to repair. It holds no lock and changes nothing. It reads only a
file that exists: the agent's own editor creates a new one (C-29).

A large file reads in pages (bead bhn-j971k). ``offset`` and ``length`` count bytes of the file's UTF-8 text, the
bytes ``total_size`` and ``sha256`` measure, so a page joins the next one at ``next_offset`` with no count to
convert. A page ends before a character it would split, so it may hold a few bytes less than ``length``, never more.
An ``offset`` past the end or inside a character is ``record.read_range``, and so is a ``length`` under the bytes of
the character at ``offset``, which the finding names, since a page holds at most ``length`` bytes and no byte beyond
the range asked for is given. On the MCP surface a page whose envelope wouldn't fit the reply's room
(``CallState.reply``) is cut to its longest first part that does, with the warning ``record.read_paged`` and a
``record.read`` next action at ``next_offset``, so no text reaches the chain's cut as a stand-in: ``result.retrieve``
never splits one string. Every page carries the whole file's ``sha256``, so a caller sees a change between pages as a
new digest. The file read is reported through the call's ``ToolReport`` by the path it resolves to, with the
digest of the whole file's bytes, the page's included, so the stamp names them (spec 011, FR-051); a file removed
after its read leaves the call unstamped."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.record.read_schema import RecordReadInput, RecordReadPayload

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.store import serialise_whole
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, Surface, ToolBody
from benchhand_core.project.decisions import decision_digest
from benchhand_core.project.load import DECISIONS_DIR, parse_decision
from benchhand_core.project.read import TOML_CAP_BYTES, Refused, read_resolved
from benchhand_core.record.finding import error, warning
from benchhand_core.storage.inside import PathOutsideRootError, inside

__all__ = ["PATH_OUTSIDE", "TOOL", "record_read_body"]

TOOL = "record.read"
PATH_OUTSIDE = "record.path_outside"

_NO_PROJECT = "the call names no project, so there is no record to read"
_MISSING = "no file of the project has this path"
_OUTSIDE = "leads out of the project folder through a link, so it isn't read"
_OUTSIDE_ACTION = "Name the project file the link leads to, or replace the link with the file."
_PRIVATE = "is git's or benchhand's own state, not a project file, so it isn't read"
_PRIVATE_ACTION = "Name a file of the project, such as benchhand.toml or a part's part.toml."
_GIT = ".git"
_STATE = ".benchhand"
_COMMITTED_STATE = "version"
_UNREADABLE = "record.unreadable"
_EMPTY = "record.empty"
_PAGED = "record.read_paged"
_RANGE = "record.read_range"
_PAST_END = "has no byte at offset {offset}: the file holds {total} bytes"
_INSIDE = "has no character that starts at offset {offset}: it falls inside one"
_TOO_SHORT = (
    "has a character at offset {offset} of {needed} bytes, more than the length {length} asked for: a page holds at "
    "most length bytes, so pass length {needed} or more"
)
_TOO_SHORT_ACTION = "Call record.read again with a length of at least the bytes the finding names."
_RANGE_ACTION = "Pass a next_offset that record.read gave, or read from offset 0 again if the file changed."
_PAGED_MESSAGE = (
    "is past the result bound, so this page holds bytes {offset} to {end} of {total}; call record.read with "
    "offset {end} to read on, and join the texts"
)
_PAGED_ACTION = (
    "Call record.read with the same path and offset set to next_offset until it is absent. The sha256 is the whole "
    "file's: if a later page gives another, the file changed, so read it again from offset 0."
)
_NEXT_REASON = "the next page of the file"
_CONTINUATION = 0xC0
_CONTINUATION_BITS = 0x80
CAP_BYTES = TOML_CAP_BYTES
"""The most bytes of the file the body reads, M1.4's cap of one project file (ADR-0026 cut 8)."""


class _Outside(Exception):
    """A project path that resolves outside the project folder, or into git's or benchhand's own state; its
    finding's text."""

    def __init__(self, message: str = _OUTSIDE, action: str = _OUTSIDE_ACTION) -> None:
        super().__init__(message)
        self.message = message
        self.action = action


def _private(parts: tuple[str, ...]) -> bool:
    """Whether the project path of ``parts`` lies in ``.git/``, at any depth, or in ``.benchhand/`` other than its
    committed ``version/``."""
    if _GIT in parts:
        return True
    return parts[:1] == (_STATE,) and parts[1:2] != (_COMMITTED_STATE,)


def _resolved(root: Path, path: str) -> tuple[Path, Path]:
    """The project folder resolved, and `path` under it with links followed; `_Outside` when `path` lies outside
    the folder or, named or resolved, in git's or benchhand's own state. A link loop is an OSError."""
    top = root.resolve()
    try:
        file = inside(root, path)
    except PathOutsideRootError:
        raise _Outside from None
    if _private(tuple(path.split("/"))) or _private(file.relative_to(top).parts):
        raise _Outside(_PRIVATE, _PRIVATE_ACTION)
    return top, file


def _bytes(file: Path, path: str) -> bytes | Finding:
    """The bytes of ``file``, the one resolution of the project path ``path``, read by M1.4's bounded read, or the
    finding of the refusal, which names ``path``: an empty file is no bytes, and bytes that aren't UTF-8 are
    ``record.unreadable``."""
    data = read_resolved(file, path, cap=CAP_BYTES)
    if isinstance(data, Refused):
        return b"" if data.finding.code == _EMPTY else data.finding
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as failure:
        return error(_UNREADABLE, path, f"cannot be read: it isn't UTF-8 text (byte {failure.start})")
    return data


def _starts_character(data: bytes, index: int) -> bool:
    """Whether a character of the UTF-8 ``data`` starts at ``index``, or ``index`` is its end."""
    return index >= len(data) or data[index] & _CONTINUATION != _CONTINUATION_BITS


def _floor(data: bytes, wanted: int) -> int:
    """``wanted`` capped at the end of ``data``, moved back to the start of the character it would split."""
    end = min(len(data), wanted)
    while not _starts_character(data, end):
        end -= 1
    return end


def _first_end(data: bytes, offset: int) -> int:
    """The end of the character that starts at ``offset``, or ``offset`` at the end of ``data``."""
    end = min(len(data), offset + 1)
    while not _starts_character(data, end):
        end += 1
    return end


def _page_end(data: bytes, offset: int, wanted: int) -> int:
    """The end of a page from ``offset`` of at most ``wanted`` bytes, moved back to the start of the character it
    would split; a page that would then be empty ends after its first character. The caller holds ``wanted`` to at
    least that character, so a page never passes it."""
    end = _floor(data, wanted)
    return end if end > offset else _first_end(data, offset)


@dataclass(frozen=True)
class _File:
    """One read of a project file: the path the call named, its bytes and their digest, and the digest an approval
    binds for a decision."""

    path: str
    data: bytes
    sha256: str
    decision_sha256: str | None

    def range_error(self, offset: int) -> Finding | None:
        """``record.read_range`` for an ``offset`` no page starts at, or None."""
        total = len(self.data)
        if offset > total:
            message = _PAST_END.format(offset=offset, total=total)
        elif not _starts_character(self.data, offset):
            message = _INSIDE.format(offset=offset)
        else:
            return None
        return error(_RANGE, self.path, message, action=_RANGE_ACTION)

    def length_error(self, offset: int, length: int) -> Finding | None:
        """``record.read_range`` for a ``length`` under the bytes of the character at ``offset``, which no page of at
        most ``length`` bytes can hold, or None. It names the length that does."""
        needed = _first_end(self.data, offset) - offset
        if needed <= length:
            return None
        message = _TOO_SHORT.format(offset=offset, needed=needed, length=length)
        return error(_RANGE, self.path, message, action=_TOO_SHORT_ACTION)

    def page(self, offset: int, end: int, *, paged: bool) -> Envelope:
        """The envelope of the page of bytes from ``offset`` to ``end``; ``paged`` adds the warning and next action
        of a page the bound cut."""
        total = len(self.data)
        payload = RecordReadPayload(
            path=self.path,
            text=self.data[offset:end].decode("utf-8"),
            sha256=self.sha256,
            total_size=total,
            offset=offset,
            length=end - offset,
            next_offset=end if end < total else None,
            decision_sha256=self.decision_sha256,
        )
        findings: list[Finding] = []
        actions: list[EnvelopeNextAction] = []
        if paged and end < total:
            message = _PAGED_MESSAGE.format(offset=offset, end=end, total=total)
            findings.append(warning(_PAGED, self.path, message, action=_PAGED_ACTION))
            arguments = {"path": self.path, "offset": end}
            actions.append(
                EnvelopeNextAction(tool=TOOL, arguments=arguments, reason=_NEXT_REASON, needs_user=False)
            )
        return build(
            ResultParts(
                status=EnvelopeStatus.ok,
                findings=findings,
                payload=payload.model_dump(mode="json", exclude_none=True),
                next_actions=actions,
            )
        )


def _fitted(read: _File, offset: int, end: int, room: int) -> Envelope:
    """The page from ``offset`` to ``end`` when its envelope fits ``room`` bytes, else its longest first part that
    does, cut at a character's start, with the warning that names the next call. A page of one character that
    doesn't fit is left to the chain's cut."""
    whole = read.page(offset, end, paged=False)
    if len(serialise_whole(whole)) <= room:
        return whole
    best: Envelope | None = None
    low, high = offset + 1, min(end, offset + room)
    while low <= high:  # the longest end whose page fits: a page grows with its end
        middle = (low + high) // 2
        candidate = read.page(offset, _page_end(read.data, offset, middle), paged=True)
        if len(serialise_whole(candidate)) <= room:
            best, low = candidate, middle + 1
        else:
            high = middle - 1
    return best or read.page(offset, _page_end(read.data, offset, offset + 1), paged=True)


def _loop(path: str, failure: OSError) -> Finding:
    """``record.unreadable`` for ``path``, which no file resolves from, such as a link loop."""
    return error(_UNREADABLE, path, f"cannot be read: {failure.strerror or 'refused'}")


def _report(call: CallState, top: Path, file: Path, digest: str) -> None:
    """Report the read of `file` by its path relative to `top`, the resolved project folder, with `digest`, that of
    the bytes read; a file gone since its read leaves the call unstamped."""
    relative = file.relative_to(top).as_posix()
    try:
        call.report.pre_read_input(None, relative, sha256=digest)
    except InputOutsideRoots:
        return  # kept as the report's refusal
    except FileNotFoundError:
        call.report.unstampable = "the record file was removed after it was read"


def _read(call: CallState, top: Path, file: Path, path: str) -> _File | Finding:
    """The read of ``file``, reported to the call, or the finding of its refusal."""
    data = _bytes(file, path)
    if isinstance(data, Finding):
        return data
    digest = hashlib.sha256(data).hexdigest()
    _report(call, top, file, digest)
    return _File(path, data, digest, _decision_sha256(path, data.decode("utf-8")))


def _answer(call: CallState, read: _File, arguments: RecordReadInput) -> Envelope:
    """The page the arguments name, fitted to the reply on the MCP surface, or ``record.read_range``."""
    offset = arguments.offset or 0
    refused = read.range_error(offset)
    if refused is not None:
        return _error([refused])
    length = arguments.length
    if length is None:
        end = len(read.data)
    elif (short := read.length_error(offset, length)) is not None:
        return _error([short])
    else:
        end = _page_end(read.data, offset, offset + length)
    reply = call.reply
    if reply is None or call.context.surface is not Surface.mcp:
        return read.page(offset, end, paged=False)
    return _fitted(read, offset, end, reply.room())


def _decision_sha256(path: str, text: str) -> str | None:
    """The digest an approval binds, for a file under ``decisions/`` that reads as a decision (design-v8.7 §5
    Decisions); None for any other file."""
    if not path.startswith(f"{DECISIONS_DIR}/"):
        return None
    loaded = parse_decision(path, text)
    if loaded.model is None or loaded.document is None:
        return None
    return decision_digest(loaded.document, loaded.body or "")


def _error(findings: list[Finding]) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=findings))


def record_read_body() -> ToolBody:
    """The body of ``record.read``. Over MCP, the chain notes a reply's ``decision_sha256`` once the reply is final
    and carries the decision's whole text (``middleware.delivery``), which ``record.approve_decision`` asks for
    (bead bhn-dkzc5); the body itself credits nothing, since the result bound can still withhold the text."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, RecordReadInput):
            raise TypeError("record.read runs only on its validated arguments")
        path = arguments.path
        root = call.context.project_root
        if root is None:
            return _error([error(NO_PROJECT, path, _NO_PROJECT)])
        try:
            top, file = _resolved(root, path)
        except _Outside as outside:
            return _error([error(PATH_OUTSIDE, path, outside.message, action=outside.action)])
        except OSError as failure:  # a link loop, which no path resolves through
            return _error([_loop(path, failure)])
        read = _read(call, top, file, path)
        if isinstance(read, Finding):
            return _error([read])
        return _answer(call, read, arguments)

    return body
