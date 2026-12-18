# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.read`` tool body (bead bhn-1co8s), the baseline tool of spec 014's record resources (FR-033,
FR-052; ADR-0018, readable content).

It returns the text of one file of the project's ``design/`` record, named by its project-relative path. The
input contract keeps the path lexically under ``design/``: no ``.`` or ``..`` segment, no backslash and no NUL.
The body resolves it with links followed, as ADR-0026 allows, and gives ``record.path_outside`` for a path that
then lies outside ``design/``, without reading it. A missing file is ``record.missing``; a folder, a FIFO or a
file the system won't read is ``record.unreadable``, as is text that isn't UTF-8; a file past the record's byte
bound (``store.byte_limit``) is ``record.too_large``, refused unread. Each is an ``error`` with its finding and no
payload, and a call with no project is one too.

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
from benchhand_core.record.errors import RecordError, RecordMissingError
from benchhand_core.record.finding import error
from benchhand_core.record.store import decoded_text, read_bounded, unreadable
from benchhand_core.storage.inside import PathOutsideRootError, inside

__all__ = ["PATH_OUTSIDE", "TOOL", "record_read_body"]

TOOL = "record.read"
PATH_OUTSIDE = "record.path_outside"

_NO_PROJECT = "the call names no project, so there is no record to read"
_MISSING = "no file of the record has this path"
_OUTSIDE = "leads out of design/ through a link, so it isn't read"
_OUTSIDE_ACTION = "Name the record file the link leads to, or replace the link with the file."


class _Outside(Exception):
    """A record path that resolves outside ``design/``."""


def _resolved(root: Path, path: str) -> Path:
    """`path` under `root` with links followed; `_Outside` when it lies outside ``design/``, or ``design/`` itself
    lies outside the project. A link loop is an OSError."""
    try:
        folder = inside(root, documents.DESIGN)
        file = inside(root, path)
    except PathOutsideRootError:
        raise _Outside from None
    if not file.is_relative_to(folder):
        raise _Outside
    return file


def _read(file: Path, path: str) -> bytes:
    """The bytes of the record file `path` at `file`, bounded as every record read is; a `RecordError` naming
    `path` when they can't be read."""
    try:
        return read_bounded(file, path)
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
            file = _resolved(root, path)
            data = _read(file, path)
            text = decoded_text(path, data)
        except _Outside:
            return _error([error(PATH_OUTSIDE, path, _OUTSIDE, action=_OUTSIDE_ACTION)])
        except OSError as failure:  # a link loop, which no path resolves through
            return _error(unreadable(path, failure).findings())
        except RecordError as failure:
            return _error(failure.findings())
        _report(call, root, file, data)
        payload = RecordReadPayload(path=path, text=text)
        return build(ResultParts(status=EnvelopeStatus.ok, payload=payload.model_dump(mode="json")))

    return body
