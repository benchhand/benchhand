# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.list`` tool body (bead bhn-gwdn1, from bhn-ph5oq F7): the files of the open project's record, each
with the sha256 of its bytes, so a host that has only MCP tools learns what ``record.read`` can read.

The record is the project's source as a save keeps it, judged by the capture's own rules
(:class:`~benchhand_core.project.capture.SourceRules`, taken from the project's ``benchhand.toml``): the named
project files, the glob matches and the ``[build.inputs]`` files, never ``.git/``, ``.benchhand/``, ``exports/`` or
junk. The repository's ignore rules aren't applied, so a glob match that a rule hides is listed.

A file is listed with the sha256 of its bytes, streamed so no text decoding or size bound of ``record.read`` applies:
the digest is what ``record.edit`` takes as ``start`` for a file it edits, and what changes when any file does. Text
files are the ones ``record.read`` gives; a binary asset is listed but not read. A link, a file that isn't a regular
file, one past :data:`~benchhand_core.project.capture.SOURCE_CAP_BYTES` (a size no save keeps) or one the system
won't read is left out with a warning that names it, never silently. The walk follows no link and lists in path order.
A project with more than :data:`MOST_FILES` such files lists the first, and one that the walk or the bytes hashed stop
at a bound of the call lists what it reached; ``record.list_capped`` says so. Each listed file is reported through the call's
``ToolReport``, so the stamp names the bytes the digests describe (spec 011, FR-051). Nothing is written and no lock
is taken."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import pydantic
from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.list_schema import RecordListedFile, RecordListInput, RecordListPayload

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolBody, stampable
from benchhand_core.project.capture import SOURCE_CAP_BYTES, SourceRules, source_rules
from benchhand_core.project.read import Refused, missing_finding, read_bytes, too_large_finding
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.record.finding import Severity, error, warning
from benchhand_core.storage.inside import NotRegularFileError, sha256_regular

__all__ = ["LIST_CAPPED", "MOST_BYTES", "MOST_ENTRIES", "MOST_FILES", "TOOL", "record_list_body"]

TOOL = "record.list"
LIST_CAPPED = "record.list_capped"
MOST_FILES: Final = 2000
"""The most files the call lists, which its contract's ``files`` holds: the first in path order."""
MOST_BYTES: Final = 1024 * 1024 * 1024
"""The most bytes the call hashes, all files together."""
MOST_ENTRIES: Final = 100_000
"""The most folder entries the walk looks at, so a folder of a million files is never walked to its end."""
_NOT_LISTED = "record.path_refused"
_UNREADABLE = "record.unreadable"
_NO_PROJECT = "the call names no project, so there is no record to list"


@dataclass
class _Candidates:
    """What a walk found: each source path, the links among them, and whether it stopped at its entry bound."""

    paths: list[str] = field(default_factory=list)
    links: set[str] = field(default_factory=set)
    stopped: bool = False


def _is_source(rules: SourceRules, path: str) -> bool:
    return rules.named(path) or rules.glob_matched(path)


def _walk(top: Path, rules: SourceRules) -> _Candidates:
    """The source paths below ``top``, no link entered. A folder that can't be listed has no files here, which
    ``record.read`` of one of its paths would say as ``record.missing``."""
    found = _Candidates()
    pending = [""]
    looked = 0
    while pending:
        base = pending.pop()
        try:
            with os.scandir(top / base) as scanned:
                children = list(scanned)
        except OSError:
            continue
        looked += len(children)
        if looked > MOST_ENTRIES:
            found.stopped = True
            break
        for child in children:
            path = f"{base}/{child.name}" if base else child.name
            _visit(child, path, rules, found, pending)
    found.paths.sort()
    return found


def _visit(
    child: os.DirEntry[str], path: str, rules: SourceRules, found: _Candidates, pending: list[str]
) -> None:
    if child.is_symlink():
        if _is_source(rules, path):
            found.paths.append(path)
            found.links.add(path)
    elif child.is_dir(follow_symlinks=False):
        if rules.may_hold(path):
            pending.append(path)
    elif _is_source(rules, path):
        found.paths.append(path)


def _rules(root: Path) -> SourceRules:
    """The source rules of the project's ``benchhand.toml``; none when it can't be read."""
    data = read_bytes(root, CONFIG_FILE)
    return source_rules(None if isinstance(data, Refused) else data)


def _skipped(finding: Finding) -> Finding:
    """The refusal ``finding`` of a file left out, as the warning it is here."""
    return finding.model_copy(update={"severity": Severity.warning})


def _left_out(path: str, reason: str) -> Finding:
    return warning(_NOT_LISTED, path, f"{path} {reason}, so it isn't listed")


def _hashed(top: Path, path: str, room: int) -> tuple[str, int] | Finding | None:
    """The sha256 of the regular file ``path`` below ``top`` and its size, the warning that leaves it out, or None
    when its size passes the ``room`` of bytes left to hash."""
    file = top / path
    try:
        size = file.lstat().st_size
        if size > SOURCE_CAP_BYTES:
            return _skipped(too_large_finding(path, SOURCE_CAP_BYTES))
        if size > room:
            return None
        return sha256_regular(file), size
    except FileNotFoundError:
        return _skipped(missing_finding(path))
    except NotRegularFileError:
        return _left_out(path, "isn't a regular file")
    except OSError as refusal:
        return warning(_UNREADABLE, path, f"{path} can't be read: {refusal.strerror or 'refused'}")


def _listed(path: str, digest: str) -> RecordListedFile | Finding:
    """The entry of ``path``, or the warning when the contract or the provenance stamp can't name the path."""
    try:
        entry = RecordListedFile(path=path, sha256=digest)
    except pydantic.ValidationError:
        return _left_out(path, "has a name the record's paths can't hold")
    if not stampable(None, path):
        return _left_out(path, "has a name the provenance stamp can't hold")
    return entry


def _reported(call: CallState, entry: RecordListedFile) -> Finding | None:
    """Report the read of ``entry`` to the call's stamp; the warning that leaves it out when it can't be."""
    try:
        call.report.pre_read_input(None, entry.path, sha256=entry.sha256)
    except FileNotFoundError:
        return _left_out(entry.path, "was removed after it was read")
    except InputOutsideRoots:
        return _left_out(entry.path, "lies outside the project folder")
    return None


def _capped(message: str) -> Finding:
    return warning(LIST_CAPPED, ".", message)


def _hash_all(top: Path, found: _Candidates) -> tuple[list[tuple[str, str]], list[Finding], bool]:
    """Each candidate's digest in path order, the warnings of those left out, and whether the bytes hashed reached
    their bound."""
    kept: list[tuple[str, str]] = []
    findings: list[Finding] = []
    total = 0
    for path in found.paths[:MOST_FILES]:
        if path in found.links:
            findings.append(_left_out(path, "is a link"))
            continue
        hashed = _hashed(top, path, MOST_BYTES - total)
        if hashed is None:
            return kept, findings, True
        if isinstance(hashed, Finding):
            findings.append(hashed)
            continue
        total += hashed[1]
        kept.append((path, hashed[0]))
    return kept, findings, False


def _entries(call: CallState, kept: list[tuple[str, str]]) -> tuple[list[RecordListedFile], list[Finding]]:
    """The entries of ``kept``, each reported to the call's stamp, and the warnings of those left out."""
    files: list[RecordListedFile] = []
    findings: list[Finding] = []
    for path, digest in kept:
        entry = _listed(path, digest)
        left = entry if isinstance(entry, Finding) else _reported(call, entry)
        if left is not None:
            findings.append(left)
        elif isinstance(entry, RecordListedFile):
            files.append(entry)
    return files, findings


def _list(call: CallState, root: Path) -> tuple[list[RecordListedFile], list[Finding]]:
    top = root.resolve()
    found = _walk(top, _rules(root))
    kept, findings, bytes_stopped = _hash_all(top, found)
    files, left_out = _entries(call, kept)
    return files, [*findings, *left_out, *_bounds(found, bytes_stopped)]


def _bounds(found: _Candidates, bytes_stopped: bool) -> list[Finding]:
    """The ``record.list_capped`` warnings for each bound the call reached."""
    findings: list[Finding] = []
    if len(found.paths) > MOST_FILES:
        left = len(found.paths) - MOST_FILES
        findings.append(_capped(f"the record holds more than {MOST_FILES:,} files; {left:,} were left out"))
    if found.stopped:
        findings.append(
            _capped(f"the walk stopped after {MOST_ENTRIES:,} folder entries, so more files may be left out")
        )
    if bytes_stopped:
        findings.append(
            _capped(f"the files hashed passed {MOST_BYTES:,} bytes together, so later files are left out")
        )
    return findings


def record_list_body() -> ToolBody:
    """The body of ``record.list``."""

    def body(call: CallState) -> Envelope:
        if not isinstance(call.input, RecordListInput):
            raise TypeError("record.list runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            return build(
                ResultParts(status=EnvelopeStatus.error, findings=[error(NO_PROJECT, ".", _NO_PROJECT)])
            )
        files, findings = _list(call, root)
        payload = RecordListPayload(files=files)
        return build(
            ResultParts(status=EnvelopeStatus.ok, payload=payload.model_dump(mode="json"), findings=findings)
        )

    return body
