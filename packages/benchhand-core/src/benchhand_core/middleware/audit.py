# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The audit step (spec 011, FR-034, FR-043 to FR-047, FR-066, FR-068, FR-071; research R9, R16, R21): one JSON
line per call, written at commit, rotated by size and pruned by age.

At commit the step builds one ``AuditEntry`` from its own allowlist (data-model.md, "Audit entry"): codes and
digests only, and the final envelope's status. An unknown tool name is recorded as ``unknown_tool: true``, with no
name and no hash (FR-066). The step writes the generated model's JSON, one line, to
``<logs zone>/audit/<YYYY-MM-DD>.jsonl`` by the UTC day: in the project, or under the user state directory for a
call with no project (``logs_zone``). A line that would take the day's latest file past the rotation size starts
``<YYYY-MM-DD>.<n>.jsonl``, with ``n`` the day's highest part plus one. A day holds at most ``MAX_PARTS_PER_DAY``
parts: once it has that many, a line that needs a new one is dropped with the warning below.

Each append opens the file, takes ``fcntl.flock(LOCK_EX | LOCK_NB)`` on it and never waits: a file another process
holds locked gives the warning below and no line, so the best-effort audit never stalls a tool (FR-068). Under
the lock the step reads the file's last byte with ``os.pread`` and writes a newline first when the file doesn't
end in one, so a torn tail from any process or an earlier run stays one unreadable line and never joins the entry.
It then computes the size the file would have, that newline included: a size past the rotation size means the
file is full and the line goes to the next part, and a line that passes the rotation size alone is dropped. A new
part is created with ``O_CREAT | O_EXCL``, so a name something else already holds (a FIFO, say) is never used.
The line goes out in one ``os.write`` on the file opened ``O_APPEND``. A lock not taken, a name taken, a line too
large or a day with too many parts, a write that fails or writes part of the line adds the warning
``chain.audit.not_written`` and keeps the call's status and payload (FR-034), as does a call that refused to open
a folder holding the user state folder, whose entry would land inside that folder, and a call whose logs or
audit folder is a link, which gets no line and no pruning there (``logs_zone.RedirectedError``). Its message is fixed text and the
errno name, never a path or the OS's text.

The chain's first append in each audit folder, and each rotation, first removes the folder's files last changed
more than the retention setting ago (FR-047). A file that can't be removed is left for the next time, and the
same warning says so while the append goes ahead. The audit is best-effort local history that isn't
tamper-evident, and nothing reads it (FR-046)."""

from __future__ import annotations

import errno
import fcntl
import os
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from benchhand_contracts import AuditEntry
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.tool.audit_schema import AuditSettings

from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.digest import arguments_digest
from benchhand_core.middleware.limits import ENTRIES
from benchhand_core.middleware.logs_zone import (
    AUDIT_LOGS,
    PROJECT_LOGS,
    InsideRefusedError,
    RedirectedError,
    make_dirs,
)
from benchhand_core.middleware.step import CallState, Envelope, JsonObject
from benchhand_core.record.finding import Severity

AUDIT_FOLDER = AUDIT_LOGS.relative_to(PROJECT_LOGS).as_posix()
AUDIT_PATH = AUDIT_LOGS
"""The audit folder, relative to the project root; ``logs/audit/`` under the user state directory for a call with
no project (FR-045)."""

RETENTION_DAYS = ENTRIES["audit.retention_days"].default
RETENTION_DAYS_CEILING = ENTRIES["audit.retention_days"].ceiling
ROTATE_BYTES = ENTRIES["audit.rotate_bytes"].default
ROTATE_BYTES_CEILING = ENTRIES["audit.rotate_bytes"].ceiling
"""Each audit bound's default and ceiling, from its registry entry (``middleware/limits.py``)."""

_AUDIT_FILE = re.compile(r"(?P<day>[0-9]{4}-[0-9]{2}-[0-9]{2})(?:\.(?P<part>[1-9][0-9]*))?\.jsonl\Z")
_SECONDS_PER_DAY = 86_400
_FOLDER_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC

MAX_PARTS_PER_DAY = 1000
"""The most files one UTC day may hold. It bounds the audit folder whatever ``rotate_bytes`` says."""

_LOCKED = "another process holds the audit file's lock"
_PARTIAL = "the append wrote only part of the line"
_TOO_LARGE = "the entry is larger than the audit rotation size"
_TOO_MANY_PARTS = "the day already holds the most audit files"
_NAME_TAKEN = "the name of the next audit file is already taken"
_INSIDE_REFUSED = "the user state folder lies inside the folder this call refused to open"
_REDIRECTED = "a folder of the logs zone is a link, so nothing is written or removed through it"


def audit_defaults() -> AuditSettings:
    """The audit settings a chain takes when its configuration gives none."""
    return AuditSettings(retention_days=RETENTION_DAYS, rotate_bytes=ROTATE_BYTES)


class _NotWritten(Exception):
    """An append that didn't leave the whole line, with the fixed text that says why."""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


class AuditStep:
    """The chain's audit step, over its settings. It keeps nothing of a call: only the audit folders it has
    pruned since the chain started."""

    def __init__(self, settings: AuditSettings | None = None) -> None:
        chosen = settings or audit_defaults()
        self._retention_days = min(chosen.retention_days, RETENTION_DAYS_CEILING)
        self._rotate_bytes = min(chosen.rotate_bytes, ROTATE_BYTES_CEILING)
        self._pruned: set[Path] = set()

    def inbound(self, call: CallState) -> Envelope | None:
        return None  # the entry is built at commit, from the final envelope

    def outbound(self, call: CallState) -> None:
        return None

    def commit(self, call: CallState) -> None:
        ended = datetime.now(UTC)
        line = audit_entry(call, ended).to_wire_json().encode("utf-8") + b"\n"
        try:
            self._append(call, f"{ended:%Y-%m-%d}", line)
        except _NotWritten as failed:
            call.add_finding(_not_written(failed.why))
        except InsideRefusedError:
            call.add_finding(_not_written(_INSIDE_REFUSED))
        except RedirectedError:
            call.add_finding(_not_written(_REDIRECTED))
        except OSError as failed:
            call.add_finding(
                _not_written(f"the audit folder or file refused the write ({_errno_name(failed)})")
            )

    def _append(self, call: CallState, day: str, line: bytes) -> None:
        """Append ``line`` to the audit file of the UTC ``day``: the day's latest file while the line fits the
        rotation size, else the day's next file, after removing the files past retention."""
        folder = make_dirs(call.context, AUDIT_FOLDER, refused=call.refused_folder)
        first_visit = folder not in self._pruned
        if first_visit:
            self._pruned.add(folder)
            self._prune(call, folder)
        if len(line) > self._rotate_bytes:
            raise _NotWritten(_TOO_LARGE)
        files = [file for file in _audit_files(folder) if file.day == day]
        if files and _append_line(folder / files[-1].name, line, self._rotate_bytes, new=False):
            return
        if len(files) >= MAX_PARTS_PER_DAY:
            raise _NotWritten(_TOO_MANY_PARTS)
        if not first_visit:
            self._prune(call, folder)
        name = f"{day}.jsonl" if not files else f"{day}.{files[-1].part + 1}.jsonl"
        _append_line(folder / name, line, self._rotate_bytes, new=True)

    def _prune(self, call: CallState, folder: Path) -> None:
        """Remove the files past retention; a failure adds the warning, and the append goes ahead."""
        try:
            prune(folder, self._retention_days)
        except OSError as failed:
            call.add_finding(_not_written(f"old audit files could not be removed ({_errno_name(failed)})"))


@dataclass(frozen=True)
class _AuditFile:
    """One regular audit file of a folder: its name, its day and part, and its size and last change."""

    name: str
    day: str
    part: int
    size: int
    changed: float


def _audit_files(folder: Path) -> list[_AuditFile]:
    """The regular files in ``folder`` named by a UTC day and part, oldest first by day and then part as numbers.
    A file that goes meanwhile is left out; raises ``OSError`` when the folder can't be read or is a link."""
    descriptor = os.open(folder, _FOLDER_FLAGS)
    try:
        return _audit_files_at(descriptor)
    finally:
        os.close(descriptor)


def _audit_files_at(descriptor: int) -> list[_AuditFile]:
    """The audit files of the folder open at ``descriptor``, as ``_audit_files`` has them."""
    found: list[_AuditFile] = []
    with os.scandir(descriptor) as entries:
        for entry in entries:
            matched = _AUDIT_FILE.match(entry.name)
            try:
                if matched is None or not entry.is_file(follow_symlinks=False):
                    continue
                status = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            part = int(matched["part"] or 0)
            found.append(_AuditFile(entry.name, matched["day"], part, status.st_size, status.st_mtime))
    return sorted(found, key=lambda file: (file.day, file.part))


def prune(folder: Path, retention_days: int) -> None:
    """Remove each audit file in ``folder`` last changed more than ``retention_days`` ago. Only regular files
    named by a UTC day, directly in the folder itself, are removed: a ``folder`` that is a link removes nothing.
    Raises the first ``OSError`` from opening or reading the folder or removing a file, after trying the others."""
    cutoff = time.time() - retention_days * _SECONDS_PER_DAY
    failure: OSError | None = None
    descriptor = os.open(folder, _FOLDER_FLAGS)
    try:
        for file in _audit_files_at(descriptor):
            if file.changed < cutoff:
                try:
                    os.unlink(file.name, dir_fd=descriptor)
                except FileNotFoundError:
                    continue
                except OSError as failed:
                    failure = failure or failed
    finally:
        os.close(descriptor)
    if failure is not None:
        raise failure


def _append_line(path: Path, line: bytes, rotate_bytes: int, *, new: bool) -> bool:
    """Append ``line`` to ``path`` under an exclusive lock taken without waiting; False, with nothing written,
    when the file would then be larger than ``rotate_bytes``. A ``new`` part is created exclusively, and an
    existing file is not created again. Starts a new line first when the file's last byte isn't one, and counts
    that byte, and writes the line in one call. Closing the descriptor lets go of the lock."""
    flags = os.O_RDWR | os.O_APPEND | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        log = os.open(path, flags | os.O_CREAT | os.O_EXCL if new else flags, 0o666)
    except FileExistsError:
        raise _NotWritten(_NAME_TAKEN) from None
    try:
        try:
            fcntl.flock(log, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise _NotWritten(_LOCKED) from None
        size = os.fstat(log).st_size
        if size and os.pread(log, 1, size - 1) != b"\n":
            line = b"\n" + line
        if size + len(line) > rotate_bytes:
            return False
        if os.write(log, line) != len(line):
            raise _NotWritten(_PARTIAL)
        return True
    finally:
        os.close(log)


def audit_entry(call: CallState, ended: datetime) -> AuditEntry:
    """The entry of ``call``, which ended at ``ended``, from the allowlist of FR-043 and FR-066. Raises
    ``ContractRefusal`` when it breaks ``tool/audit``."""
    envelope = call.envelope
    if envelope is None:
        raise RuntimeError("the call has no envelope to audit")
    found = [finding.code for finding in envelope.findings] if isinstance(envelope.findings, list) else []
    wire: JsonObject = {
        "time": ended.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "call_id": call.context.call_id,
        "status": envelope.status.value,
        "finding_codes": found,
        "duration_ms": call.facts.duration_ms(),
    }
    wire.update(_tool_fields(call))
    if envelope.status is EnvelopeStatus.refused and found:
        wire["reason_code"] = found[0]
    job_id = _job_id(call, envelope)
    if job_id is not None:
        wire["job_id"] = job_id
    if envelope.provenance is not None:
        wire["provenance"] = envelope.provenance.model_dump(mode="json", by_alias=True, exclude_none=True)
    return AuditEntry.model_validate(wire)


def _tool_fields(call: CallState) -> JsonObject:
    """The tool, its access and class unless dispatch refused the call, and the arguments digest when validation
    passed; for an unknown tool name only ``unknown_tool: true`` (FR-043, FR-064, FR-066)."""
    descriptor = call.descriptor
    if descriptor is None:
        return {"unknown_tool": True}
    fields: JsonObject = {"tool": descriptor.name}
    if not call.facts.dispatch_refused:
        fields["access"] = descriptor.access.value
        fields["stage_gate_class"] = descriptor.stage_gate_class.value
    if call.arguments is not None:
        fields["arguments_sha256"] = arguments_digest(call.arguments, descriptor.idempotency_key)
    return fields


def _job_id(call: CallState, envelope: Envelope) -> str | None:
    """The job of a pending start, or of the job this pass finalises; None on every other entry (FR-043)."""
    if envelope.status is EnvelopeStatus.pending and envelope.job is not None:
        return envelope.job.job_id
    return call.facts.finalised_job_id


def _errno_name(failed: OSError) -> str:
    return errno.errorcode.get(failed.errno or 0, "no errno")


def _not_written(why: str) -> codes.Finding:
    message = f"The audit did not complete for this call: {why}."
    return codes.chain_finding(codes.AUDIT_NOT_WRITTEN, Severity.warning, "chain.audit", message)
