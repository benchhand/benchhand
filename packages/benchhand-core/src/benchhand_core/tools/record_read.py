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
file that exists: the agent's own editor creates a new one (C-29). The file read is reported through the call's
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
from benchhand_core.project.decisions import decision_digest
from benchhand_core.project.load import DECISIONS_DIR, parse_decision
from benchhand_core.project.read import TOML_CAP_BYTES, Refused, read_resolved
from benchhand_core.project.served_digests import ServedDigests
from benchhand_core.record.finding import error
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


def _text(file: Path, path: str) -> str | Finding:
    """The text of ``file``, the one resolution of the project path ``path``, read by M1.4's bounded read, or the
    finding of the refusal, which names ``path``: an empty file is the empty text, and bytes that aren't UTF-8 are
    ``record.unreadable``."""
    data = read_resolved(file, path, cap=CAP_BYTES)
    if isinstance(data, Refused):
        return "" if data.finding.code == _EMPTY else data.finding
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as failure:
        return error(_UNREADABLE, path, f"cannot be read: it isn't UTF-8 text (byte {failure.start})")


def _loop(path: str, failure: OSError) -> Finding:
    """``record.unreadable`` for ``path``, which no file resolves from, such as a link loop."""
    return error(_UNREADABLE, path, f"cannot be read: {failure.strerror or 'refused'}")


def _report(call: CallState, top: Path, file: Path, text: str) -> None:
    """Report the read of `file` by its path relative to `top`, the resolved project folder, with the digest of
    the bytes of `text`; a file gone since its read leaves the call unstamped."""
    relative = file.relative_to(top).as_posix()
    try:
        call.report.pre_read_input(None, relative, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())
    except InputOutsideRoots:
        return  # kept as the report's refusal
    except FileNotFoundError:
        call.report.unstampable = "the record file was removed after it was read"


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


def record_read_body(served: ServedDigests | None = None) -> ToolBody:
    """The body of ``record.read``; a server's ``served`` remembers the decision digests it returns, which
    ``record.approve_decision`` asks for (bead bhn-dkzc5)."""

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
        text = _text(file, path)
        if isinstance(text, Finding):
            return _error([text])
        _report(call, top, file, text)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        decision_digest = _decision_sha256(path, text)
        if served is not None and decision_digest is not None:
            served.serve(decision_digest)
        payload = RecordReadPayload(path=path, text=text, sha256=digest, decision_sha256=decision_digest)
        return build(
            ResultParts(status=EnvelopeStatus.ok, payload=payload.model_dump(mode="json", exclude_none=True))
        )

    return body
