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
credentials in ``.git/config`` never reach a result. The resolved path is then opened from the project folder one
component at a time with no link followed (``read_regular_below``), so a folder swapped for a link after the
resolution is refused, not followed. A missing file is ``record.missing``; a folder, a FIFO, a device or a file the
system won't read is ``record.unreadable``, refused before it is opened, as is text that isn't UTF-8; a file past
its byte bound is ``record.too_large``, refused unread. The bound is the stricter of the named path's and the
resolved path's (``store.byte_limit``), so a link can't lift the bound of the file it leads to. Each is an
``error`` with its finding and no payload, and a call with no project is one too.

The text is returned as written: the body doesn't parse it or check it against its contract. It holds no lock and
changes nothing. It reads only a file that exists: the agent's own editor creates a new one (C-29). The file read is
reported through the call's ``ToolReport`` by the path it resolves to, with the digest of the bytes returned, so the
stamp names them (spec 011, FR-051); a file removed after its read leaves the call unstamped."""

from __future__ import annotations

import hashlib
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.read_schema import RecordReadInput, RecordReadPayload

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolBody
from benchhand_core.record.errors import RecordError, RecordMissingError, RecordTooLargeError
from benchhand_core.record.finding import error
from benchhand_core.record.store import byte_limit, decoded_text, unreadable
from benchhand_core.storage.inside import (
    FileOverCapError,
    LinkedFolderError,
    PathOutsideRootError,
    inside,
    read_regular_below,
)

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


def _read(top: Path, file: Path, path: str) -> bytes:
    """The bytes of the project file `path` at `file` below `top`, opened with no link followed and bounded by
    the stricter of `path`'s bound and `file`'s; a `RecordError` naming `path` when they can't be read."""
    parts = file.relative_to(top).parts
    limit = min(byte_limit(path), byte_limit("/".join(parts)), key=lambda bound: bound.value)
    try:
        return read_regular_below(top, parts, limit.value)
    except FileOverCapError:
        raise RecordTooLargeError(path, limit) from None
    except LinkedFolderError:
        raise _Outside from None
    except FileNotFoundError:
        raise RecordMissingError(path, _MISSING) from None
    except OSError as failure:
        raise unreadable(path, failure) from None


def _report(call: CallState, root: Path, file: Path, data: bytes) -> None:
    """Report the read of `file` by its project-relative path, with the digest of `data`; a file gone since its
    read leaves the call unstamped."""
    relative = file.relative_to(root.resolve()).as_posix()
    try:
        call.report.pre_read_input(None, relative, sha256=hashlib.sha256(data).hexdigest())
    except InputOutsideRoots:
        return  # kept as the report's refusal
    except FileNotFoundError:
        call.report.unstampable = "the record file was removed after it was read"


def _error(findings: list[Finding]) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=findings))


def record_read_body() -> ToolBody:
    """The body of ``record.read``."""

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
            data = _read(top, file, path)
            text = decoded_text(path, data)
        except _Outside as outside:
            return _error([error(PATH_OUTSIDE, path, outside.message, action=outside.action)])
        except OSError as failure:  # a link loop, which no path resolves through
            return _error(unreadable(path, failure).findings())
        except RecordError as failure:
            return _error(failure.findings())
        _report(call, root, file, data)
        payload = RecordReadPayload(path=path, text=text)
        return build(ResultParts(status=EnvelopeStatus.ok, payload=payload.model_dump(mode="json")))

    return body
