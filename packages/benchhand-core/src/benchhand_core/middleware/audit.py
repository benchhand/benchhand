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
holds locked gives the warning below and no line, so the best-effort audit never stalls a tool (FR-068). The
threads of one process take the lock of the audit folder first (``_directory_lock``), one at a time per folder: a
``flock`` conflicts between two opens of one file, so without it a job that ends while another call of the same
server commits (a start and its job's end, a poll and a job's end) would read the other's lock as "another
process" and lose its line. The folder is found, and made when missing, before that lock is taken, so slow
storage under one project never holds up another's. What runs under the lock is the folder's first pruning, the
scan of the day's files, the retention pruning of a rotation and the append itself, and it waits for no other
process, so a thread waits as long as one such pass of its own folder. Under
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
import stat
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from benchhand_contracts import AuditEntry
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.tool.audit_schema import AuditSettings

from benchhand_core.config import in_force
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.digest import arguments_digest
from benchhand_core.middleware.limits import ENTRIES
from benchhand_core.middleware.logs_zone import (
    AUDIT_LOGS,
    PROJECT_LOGS,
    InsideRefusedError,
    RedirectedError,
    open_zone,
)
from benchhand_core.middleware.step import CallState, Envelope, JsonObject
from benchhand_core.record.finding import Severity

AUDIT_FOLDER = AUDIT_LOGS.relative_to(PROJECT_LOGS).as_posix()
AUDIT_PATH = AUDIT_LOGS
"""The audit folder, relative to the project root; ``logs/audit/`` under the user state directory for a call with
no project (FR-045)."""

RETENTION_ENTRY = ENTRIES["audit.retention_days"]
ROTATE_ENTRY = ENTRIES["audit.rotate_bytes"]
RETENTION_DAYS = ENTRIES["audit.retention_days"].default
RETENTION_DAYS_CEILING = ENTRIES["audit.retention_days"].ceiling
ROTATE_BYTES = ENTRIES["audit.rotate_bytes"].default
ROTATE_BYTES_CEILING = ENTRIES["audit.rotate_bytes"].ceiling
"""Each audit bound's default and ceiling, from its registry entry (``middleware/limits.py``)."""

_AUDIT_FILE = re.compile(r"(?P<day>[0-9]{4}-[0-9]{2}-[0-9]{2})(?:\.(?P<part>[1-9][0-9]*))?\.jsonl\Z")
_SECONDS_PER_DAY = 86_400

MAX_PARTS_PER_DAY = 1000
"""The most files one UTC day may hold. It bounds the audit folder whatever ``rotate_bytes`` says."""

_DIRECTORY_LOCKS: dict[tuple[int, int], threading.Lock] = {}
_DIRECTORY_LOCKS_GUARD = threading.Lock()


def _directory_lock(descriptor: int) -> threading.Lock:
    """The lock of the audit folder open at ``descriptor``, by its device and inode. Held for one pass of the
    folder (its first pruning, the scan, a rotation's pruning and the append), so the threads of this process
    never meet at a file's ``flock``, while another folder's threads go on. One lock is kept per folder seen."""
    status = os.fstat(descriptor)
    with _DIRECTORY_LOCKS_GUARD:
        return _DIRECTORY_LOCKS.setdefault((status.st_dev, status.st_ino), threading.Lock())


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
        rotation size, else the day's next file, after removing the files past retention. All of it goes through
        the audit folder's held descriptor. The folder is opened, and made when missing, outside the folder's
        lock; the rest of the pass runs under it."""
        with open_zone(call.context, AUDIT_FOLDER, refused=call.refused_folder) as zone:
            with _directory_lock(zone.descriptor):
                self._append_at(call, zone.path, zone.descriptor, day, line)

    def _rotate(self) -> int:
        """The rotation size of this call: the limit in force for it (``config.in_force``), else the step's own."""
        found = in_force.current()
        return (
            self._rotate_bytes
            if found is None
            else min(found.values[ROTATE_ENTRY.name].value, ROTATE_BYTES_CEILING)
        )

    def _retention(self) -> int:
        """The retention of this call, as ``_rotate`` gives the rotation size."""
        found = in_force.current()
        return (
            self._retention_days
            if found is None
            else min(found.values[RETENTION_ENTRY.name].value, RETENTION_DAYS_CEILING)
        )

    def _append_at(self, call: CallState, folder: Path, descriptor: int, day: str, line: bytes) -> None:
        rotate = self._rotate()
        first_visit = folder not in self._pruned
        if first_visit:
            self._pruned.add(folder)
            self._prune(call, descriptor)
        if len(line) > rotate:
            raise _NotWritten(_TOO_LARGE)
        files = [file for file in _audit_files_at(descriptor) if file.day == day]
        if files and _append_line(descriptor, files[-1].name, line, rotate, new=False):
            return
        if len(files) >= MAX_PARTS_PER_DAY:
            raise _NotWritten(_TOO_MANY_PARTS)
        if not first_visit:
            self._prune(call, descriptor)
        name = f"{day}.jsonl" if not files else f"{day}.{files[-1].part + 1}.jsonl"
        _append_line(descriptor, name, line, rotate, new=True)

    def _prune(self, call: CallState, descriptor: int) -> None:
        """Remove the files past retention; a failure adds the warning, and the append goes ahead."""
        try:
            prune(descriptor, self._retention())
        except OSError as failed:
            call.add_finding(_not_written(f"old audit files could not be removed ({_errno_name(failed)})"))


@dataclass(frozen=True)
class _AuditFile:
    """One regular audit file of a folder: its name, its day and part, its size and last change, and the device
    and inode the scan found it as."""

    name: str
    day: str
    part: int
    size: int
    changed: float
    device: int
    inode: int


def _audit_files_at(descriptor: int) -> list[_AuditFile]:
    """The regular files in the folder open at ``descriptor`` named by a UTC day and part, oldest first by day and
    then part as numbers. A file that goes meanwhile is left out; raises ``OSError`` when the folder can't be read."""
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
            found.append(
                _AuditFile(
                    entry.name,
                    matched["day"],
                    part,
                    status.st_size,
                    status.st_mtime,
                    status.st_dev,
                    status.st_ino,
                )
            )
    return sorted(found, key=lambda file: (file.day, file.part))


def prune(descriptor: int, retention_days: int) -> None:
    """Remove each audit file in the folder open at ``descriptor`` last changed more than ``retention_days`` ago.
    Only regular files named by a UTC day, directly in that folder, are removed. Raises the first ``OSError`` from
    reading the folder or removing a file, after trying the others."""
    cutoff = time.time() - retention_days * _SECONDS_PER_DAY
    failure: OSError | None = None
    for file in _audit_files_at(descriptor):
        if file.changed < cutoff and _unchanged(descriptor, file, cutoff):
            try:
                os.unlink(file.name, dir_fd=descriptor)
            except FileNotFoundError:
                continue
            except OSError as failed:
                failure = failure or failed
    if failure is not None:
        raise failure


def _unchanged(descriptor: int, file: _AuditFile, cutoff: float) -> bool:
    """Whether the name ``file`` was found under, in the folder open at ``descriptor``, still holds that same
    regular file and it is still past ``cutoff``. Checked just before the unlink, so an entry replaced since the
    scan, by a fresh file, a link or a FIFO, is left alone. The check isn't atomic with the unlink (ADR-0026)."""
    try:
        status = os.stat(file.name, dir_fd=descriptor, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return (
        stat.S_ISREG(status.st_mode)
        and (status.st_dev, status.st_ino) == (file.device, file.inode)
        and status.st_mtime < cutoff
    )


def _append_line(folder: int, name: str, line: bytes, rotate_bytes: int, *, new: bool) -> bool:
    """Append ``line`` to the file ``name`` in the folder open at ``folder``, under an exclusive lock taken without
    waiting; False, with nothing written, when the file would then be larger than ``rotate_bytes``. A ``new`` part
    is created exclusively, and an existing file is not created again; a link in the file's place is not followed.
    Starts a new line first when the file's last byte isn't one, and counts that byte, and writes the line in one
    call. Closing the descriptor lets go of the lock."""
    flags = os.O_RDWR | os.O_APPEND | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        log = os.open(name, flags | os.O_CREAT | os.O_EXCL if new else flags, 0o666, dir_fd=folder)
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
