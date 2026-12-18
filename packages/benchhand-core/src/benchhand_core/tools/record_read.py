# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.read`` tool body (bead bhn-1co8s), the baseline tool of spec 014's record resources (FR-033,
FR-052; ADR-0018, readable content).

It returns the text of one file of the project's ``design/`` record, named by its project-relative path. The
input contract keeps the path lexically under ``design/``: no ``.`` or ``..`` segment, no backslash and no NUL.
``design/`` itself must be a real folder: a link there is ``record.path_outside``, since it would move the whole
record. Below it the body resolves the path with links followed, as ADR-0026 allows, and gives
``record.path_outside`` for a path that then lies outside ``design/``, without reading it. The resolved path is
then opened from ``design/`` one component at a time with no link followed (``read_regular_below``), so a folder
swapped for a link after the resolution is refused, not followed. A missing file is ``record.missing``; a
folder, a FIFO, a device or a file the system won't read is ``record.unreadable``, refused before it is opened,
as is text that isn't UTF-8; a file past the record's byte bound is ``record.too_large``, refused unread. The
bound is the stricter of the named path's and the resolved path's (``store.byte_limit``), so a link can't lift
the bound of the file it leads to. Each is an ``error`` with its finding and no payload, and a call with no
project is one too.

The text is returned as written: the body doesn't parse it or check it against its contract, which is
``record.validate``'s job. It holds no lock and changes nothing. The file read is reported through the call's
``ToolReport`` by the path it resolves to, with the digest of the bytes returned, so the stamp names them (spec
011, FR-051); a file removed after its read leaves the call unstamped."""

from __future__ import annotations

import hashlib
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.read_schema import RecordReadInput, RecordReadPayload

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolBody
from benchhand_core.record import documents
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
_MISSING = "no file of the record has this path"
_OUTSIDE = "leads out of design/ through a link, so it isn't read"
_OUTSIDE_ACTION = "Name the record file the link leads to, or replace the link with the file."
_LINKED = "design/ is a link, not the record's folder, so nothing is read through it"
_LINKED_ACTION = "Make design/ the record's folder itself, not a link to one."


class _Outside(Exception):
    """A record path that resolves outside ``design/``, or a ``design/`` that is a link; its finding's text."""

    def __init__(self, message: str = _OUTSIDE, action: str = _OUTSIDE_ACTION) -> None:
        super().__init__(message)
        self.message = message
        self.action = action


def _resolved(root: Path, path: str) -> tuple[Path, Path]:
    """``design/`` under `root`, not resolved, and `path` under it with links followed; `_Outside` when ``design/``
    is a link or `path` lies outside it. A link loop is an OSError."""
    folder = root.resolve() / documents.DESIGN
    if folder.is_symlink():
        raise _Outside(_LINKED, _LINKED_ACTION)
    try:
        file = inside(root, path)
    except PathOutsideRootError:
        raise _Outside from None
    if not file.is_relative_to(folder):
        raise _Outside
    return folder, file


def _read(folder: Path, file: Path, path: str) -> bytes:
    """The bytes of the record file `path` at `file` below `folder`, opened with no link followed and bounded by
    the stricter of `path`'s bound and `file`'s; a `RecordError` naming `path` when they can't be read."""
    resolved = f"{documents.DESIGN}/{file.relative_to(folder).as_posix()}"
    limit = min(byte_limit(path), byte_limit(resolved), key=lambda bound: bound.value)
    try:
        return read_regular_below(folder, file.relative_to(folder).parts, limit.value)
    except FileOverCapError:
        raise RecordTooLargeError(path, limit) from None
    except LinkedFolderError:
        raise _Outside(_LINKED, _LINKED_ACTION) from None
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
            folder, file = _resolved(root, path)
            data = _read(folder, file, path)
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
