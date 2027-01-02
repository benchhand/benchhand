# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The audit step of spec 011 (FR-034, FR-043 to FR-047, FR-066, FR-068; research R9, R16, R21; quickstart.md,
scenario 7; SC-006), through the real chain and on real files: one line per call, an unknown tool without its
name, whole lines under concurrent and torn appends, a warning in place of a lost entry, daily and size rotation,
and pruning by age."""

from __future__ import annotations

import fcntl
import hashlib
import json
import multiprocessing
import os
import shutil
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, tzinfo
from importlib.resources import files
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import platformdirs
import pytest
from benchhand_contracts import AuditEntry, schema_at, violations
from benchhand_contracts.audit import AUDIT_SCHEMA_ID
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.tool.audit_schema import AuditSettings
from benchhand_contracts.models.tool.descriptor_schema import Access, StageGateClass
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_core.middleware import (
    BoundTool,
    CallContext,
    CallState,
    Chain,
    ChainSlots,
    Envelope,
    StageCheckUnavailable,
    Surface,
    findings,
    logs_zone,
)
from benchhand_core.middleware import audit as audit_module
from benchhand_core.middleware.audit import AUDIT_PATH, AuditStep
from benchhand_core.middleware.logs_zone import PROJECT_LOGS
from benchhand_core.middleware.registry import ToolSchemas
from benchhand_core.middleware.step import CallFacts
from benchhand_core.middleware.telemetry import TelemetryRecord

from .conftest import (
    CONTRACTS,
    NO_PAYLOAD_ID,
    encoded,
    no_argument_schemas,
    open_output_schema,
    tool_descriptor,
)
from .test_policy_step import STAND_IN_CODE, ShippedFlowStandIn, ok
from .test_policy_step import descriptor as checked_descriptor

SEED = "s3cr3t-seeded-value-4f1c"
"""A value that no audit line may hold (FR-044)."""
ECHO = "example.echo"
"""A tool whose input contract is the envelope's, so an argument holding ``SEED`` passes validation."""
ENVELOPE_ID = f"{CONTRACTS}envelope/envelope.schema.json"
SEEDED_ARGUMENTS: dict[str, Any] = {
    "status": "ok",
    "warm": False,
    "warm_reason": SEED,
    "findings": [],
    "next_actions": [],
}


class _PinnedDay(datetime):
    """The audit step's clock in a test that names the day's file: a millisecond before UTC midnight, so a test
    that read the real clock would name one file and the call write another."""

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> Self:
        return cls(2026, 11, 29, 23, 59, 59, 999_000, tzinfo=tz or UTC)


PINNED_FILE = "2026-11-29.jsonl"


def pin_day() -> str:
    """Pin the audit step's clock to ``_PinnedDay``, in a process of its own; the name of the day's file."""
    audit_module.datetime = _PinnedDay
    return PINNED_FILE


@pytest.fixture
def day(monkeypatch: pytest.MonkeyPatch) -> str:
    """The name of the audit file every call of the test writes to, its day pinned."""
    monkeypatch.setattr(audit_module, "datetime", _PinnedDay)
    return PINNED_FILE


def context(
    project: Path | None, state_dir: Path | None = None, surface: Surface = Surface.mcp
) -> CallContext:
    return CallContext(
        project_root=project,
        session_id="session",
        call_id="call-1",
        benchhand_version="0.0.0",
        surface=surface,
        state_dir=state_dir,
    )


def failing(call: CallState) -> Envelope:
    raise RuntimeError(SEED)


def bound(name: str, access: Access = Access.read) -> BoundTool:
    return BoundTool(tool_descriptor(name, access), lambda call: ok())


def chain_of(*tools: BoundTool, slots: ChainSlots | None = None) -> Chain:
    schemas = {tool.descriptor.name: no_argument_schemas(tool.descriptor.name) for tool in tools}
    if ECHO in schemas:
        schemas[ECHO] = ToolSchemas(
            input=ContractReference.model_validate({"id": ENVELOPE_ID, "version": "0.1.0"}),
            payload=ContractReference.model_validate({"id": NO_PAYLOAD_ID, "version": "0.1.0"}),
            input_schema=schema_at(ENVELOPE_ID),
            output_schema=open_output_schema(ECHO),
        )
    return Chain({tool.descriptor.name: tool for tool in tools}, slots, schemas=schemas)


def lines_in(folder: Path) -> list[str]:
    return [line for path in sorted(folder.iterdir()) for line in path.read_text("utf-8").splitlines()]


def entries_in(folder: Path) -> list[dict[str, Any]]:
    """Each line of the audit folder, each checked against ``tool/audit`` and its model."""
    found = [json.loads(line) for line in lines_in(folder)]
    for wire in found:
        assert violations(AUDIT_SCHEMA_ID, wire) == []
        AuditEntry.model_validate(wire)
    return found


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "project"
    folder.mkdir()
    return folder


def test_each_call_refused_and_failed_included_writes_one_line_with_its_final_status(project: Path) -> None:
    sealing = BoundTool(checked_descriptor(StageGateClass.seal), lambda call: ok())
    chain = chain_of(
        bound("example.read"),
        bound(ECHO),
        BoundTool(tool_descriptor("example.failing"), failing),
        bound("example.admin", Access.admin),
        sealing,
        slots=ChainSlots(stage_check=ShippedFlowStandIn(Stage.concept)),
    )
    calls = [
        ("example.read", {}),
        (ECHO, SEEDED_ARGUMENTS),  # passes validation
        ("example.read", {"value": SEED}),  # refused by validation
        ("example.failing", {}),
        ("example.admin", {}),  # refused by dispatch on mcp
        (sealing.descriptor.name, {}),  # refused by the stage check
        (f"unknown.{SEED.replace('-', '_')}", {}),
    ]

    results = [chain.call(name, encoded(arguments), context(project)) for name, arguments in calls]

    written = entries_in(project / AUDIT_PATH)
    assert [entry["status"] for entry in written] == [result.status.value for result in results]
    assert [entry["status"] for entry in written] == [
        "ok",
        "ok",
        "error",
        "error",
        "error",
        "refused",
        "error",
    ]
    assert [entry["finding_codes"] for entry in written] == [
        [finding.code for finding in result.findings] for result in results
    ]
    assert [entry.get("reason_code") for entry in written] == [
        None,
        None,
        None,
        None,
        None,
        STAND_IN_CODE,
        None,
    ]
    assert [("access" in entry, "arguments_sha256" in entry) for entry in written] == [
        (True, True),
        (True, True),
        (True, False),
        (True, True),
        (False, False),
        (True, True),
        (False, False),
    ]
    assert "tool" not in written[-1]
    assert all(entry["call_id"] == "call-1" and "job_id" not in entry for entry in written)
    # The accepted argument is in its line only as its digest: RFC 8785 for these strings, booleans and empty
    # arrays is sorted keys, no spaces and UTF-8.
    canonical = json.dumps(SEEDED_ARGUMENTS, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert written[1]["arguments_sha256"] == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert SEED not in "".join(lines_in(project / AUDIT_PATH))


def test_an_unknown_tool_is_recorded_as_unknown_tool_with_no_name_and_no_hash(project: Path) -> None:
    name = f"unknown.{SEED.replace('-', '_')}"

    result = chain_of(bound("example.read")).call(name, encoded({}), context(project))

    [entry] = entries_in(project / AUDIT_PATH)
    assert result.status.value == "error"
    assert entry["unknown_tool"] is True
    assert set(entry) & {"tool", "tool_sha256", "access", "stage_gate_class", "arguments_sha256"} == set()
    assert entry["provenance"]["unknown_tool"] is True
    assert "tool" not in entry["provenance"] and "tool_sha256" not in entry["provenance"]
    text = "".join(lines_in(project / AUDIT_PATH))
    assert SEED not in text
    assert hashlib.sha256(name.encode()).hexdigest() not in text


class _NextDay(datetime):
    """The audit step's clock on the day after ``_PinnedDay``'s."""

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> Self:
        return cls(2026, 11, 30, 0, 0, 0, 1_000, tzinfo=tz or UTC)


def test_each_utc_day_starts_its_own_file(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    chain = chain_of(bound("example.read"))
    monkeypatch.setattr(audit_module, "datetime", _PinnedDay)
    chain.call("example.read", encoded({}), context(project))
    monkeypatch.setattr(audit_module, "datetime", _NextDay)
    chain.call("example.read", encoded({}), context(project))

    assert sorted(path.name for path in (project / AUDIT_PATH).iterdir()) == [
        "2026-11-29.jsonl",
        "2026-11-30.jsonl",
    ]


def test_a_day_rotates_to_the_next_part_when_a_line_would_pass_the_rotation_size(
    project: Path, tmp_path: Path, day: str
) -> None:
    probe = tmp_path / "probe"
    probe.mkdir()
    chain_of(bound("example.read")).call("example.read", encoded({}), context(probe))
    line_bytes = (probe / AUDIT_PATH / day).stat().st_size
    rotate_bytes = 2 * line_bytes + 20  # two lines fit; a third passes the size
    chain = chain_of(bound("example.read"), slots=ChainSlots(audit=AuditSettings(rotate_bytes=rotate_bytes)))

    for _ in range(5):
        chain.call("example.read", encoded({}), context(project))

    folder = project / AUDIT_PATH
    assert sorted(path.name for path in folder.iterdir()) == [
        "2026-11-29.1.jsonl",
        "2026-11-29.2.jsonl",
        "2026-11-29.jsonl",
    ]
    assert [len(path.read_text("utf-8").splitlines()) for path in sorted(folder.iterdir())] == [2, 1, 2]
    assert all(path.stat().st_size <= rotate_bytes for path in folder.iterdir())
    assert len(entries_in(folder)) == 5


def _one_line_bytes(tmp_path: Path, day: str) -> int:
    """The size of one audit line, newline included, as a call of these tests writes it."""
    probe = tmp_path / "probe"
    probe.mkdir()
    chain_of(bound("example.read")).call("example.read", encoded({}), context(probe))
    return (probe / AUDIT_PATH / day).stat().st_size


def test_a_rotation_removes_the_files_past_retention(project: Path, tmp_path: Path, day: str) -> None:
    folder = project / AUDIT_PATH
    folder.mkdir(parents=True)
    rotate_bytes = _one_line_bytes(tmp_path, day) + 10  # each file holds one line
    chain = chain_of(bound("example.read"), slots=ChainSlots(audit=AuditSettings(rotate_bytes=rotate_bytes)))
    chain.call("example.read", encoded({}), context(project))  # the chain's first visit prunes
    aged_later = _aged(folder, "2020-01-02.jsonl", days=40)

    chain.call("example.read", encoded({}), context(project))  # a rotation prunes again

    assert not aged_later.exists()
    assert sorted(path.name for path in folder.iterdir()) == ["2026-11-29.1.jsonl", "2026-11-29.jsonl"]


def test_a_line_that_passes_the_rotation_size_alone_is_dropped_with_the_warning(
    project: Path, day: str
) -> None:
    """The first visit still removes the files past retention, so a too-small rotation size can't stop it."""
    folder = project / AUDIT_PATH
    folder.mkdir(parents=True)
    aged = _aged(folder, "2020-01-01.jsonl", days=40)
    chain = chain_of(bound("example.read"), slots=ChainSlots(audit=AuditSettings(rotate_bytes=1)))

    result = chain.call("example.read", encoded({}), context(project))

    [warning] = result.findings
    assert warning.code == findings.AUDIT_NOT_WRITTEN
    assert "larger than the audit rotation size" in warning.message
    assert not aged.exists()
    assert list(folder.iterdir()) == []


def test_a_line_that_fits_a_file_only_without_the_torn_tail_newline_starts_the_next_part(
    project: Path, tmp_path: Path, day: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe = tmp_path / "probe"
    probe.mkdir()
    chain_of(bound("example.read")).call("example.read", encoded({}), context(probe))
    fixed = AuditEntry.model_validate(entries_in(probe / AUDIT_PATH)[0])
    monkeypatch.setattr(audit_module, "audit_entry", lambda call, ended: fixed)
    line_bytes = len(fixed.to_wire_json().encode("utf-8")) + 1
    folder = project / AUDIT_PATH
    folder.mkdir(parents=True)
    torn = b'{"cut sh'
    (folder / day).write_bytes(torn)
    # The line alone would fit the first file; the newline that ends the torn tail makes it one byte too many.
    rotate_bytes = len(torn) + line_bytes
    chain = chain_of(bound("example.read"), slots=ChainSlots(audit=AuditSettings(rotate_bytes=rotate_bytes)))

    result = chain.call("example.read", encoded({}), context(project))

    assert result.findings == []
    assert (folder / day).read_bytes() == torn
    AuditEntry.model_validate_json((folder / "2026-11-29.1.jsonl").read_text("utf-8"))
    assert all(path.stat().st_size <= rotate_bytes for path in folder.iterdir())


def test_a_day_at_the_part_cap_drops_the_line_with_the_warning(
    project: Path, tmp_path: Path, day: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audit_module, "MAX_PARTS_PER_DAY", 3)
    rotate_bytes = _one_line_bytes(tmp_path, day) + 10  # each file holds one line
    chain = chain_of(bound("example.read"), slots=ChainSlots(audit=AuditSettings(rotate_bytes=rotate_bytes)))

    results = [chain.call("example.read", encoded({}), context(project)) for _ in range(5)]

    folder = project / AUDIT_PATH
    assert len(list(folder.iterdir())) == 3
    assert len(entries_in(folder)) == 3
    assert [[finding.code for finding in result.findings] for result in results] == [
        [],
        [],
        [],
        [findings.AUDIT_NOT_WRITTEN],
        [findings.AUDIT_NOT_WRITTEN],
    ]
    assert "most audit files" in results[3].findings[0].message


def test_a_file_that_cannot_be_pruned_warns_and_the_line_is_still_appended(project: Path, day: str) -> None:
    if os.geteuid() == 0:
        pytest.skip("root removes files through folder modes")
    folder = project / AUDIT_PATH
    chain_of(bound("example.read")).call("example.read", encoded({}), context(project))
    old = _aged(folder, "2020-01-01.jsonl", days=40)
    folder.chmod(0o500)  # today's file exists and can be appended to; nothing can be removed or made
    try:
        result = chain_of(bound("example.read")).call("example.read", encoded({}), context(project))
    finally:
        folder.chmod(0o700)

    [warning] = result.findings
    assert warning.code == findings.AUDIT_NOT_WRITTEN
    assert "EACCES" in warning.message
    assert old.exists()
    assert len((folder / day).read_text("utf-8").splitlines()) == 2


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_a_fifo_in_the_place_of_a_new_part_is_not_used_and_the_line_is_dropped_with_the_warning(
    project: Path, day: str
) -> None:
    folder = project / AUDIT_PATH
    folder.mkdir(parents=True)
    os.mkfifo(folder / day)

    result = chain_of(bound("example.read")).call("example.read", encoded({}), context(project))

    [warning] = result.findings
    assert warning.code == findings.AUDIT_NOT_WRITTEN
    assert "already taken" in warning.message
    assert [path.name for path in folder.iterdir()] == [day]


def test_a_call_with_no_project_writes_under_the_state_directory_the_edge_passes(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"

    chain_of(bound("example.read")).call("example.read", encoded({}), context(None, state_dir))

    assert [entry["tool"] for entry in entries_in(state_dir / "logs" / "audit")] == ["example.read"]


def test_a_call_with_no_project_and_no_state_directory_writes_under_the_platform_folder() -> None:
    # The autouse fixture points HOME and XDG_STATE_HOME at a folder of this test's own.
    folder = platformdirs.user_state_path("benchhand") / "logs" / "audit"
    assert folder.is_relative_to(Path(os.environ["HOME"]))

    chain_of(bound("example.read")).call("example.read", encoded({}), context(None))

    assert [entry["tool"] for entry in entries_in(folder)] == ["example.read"]


def test_an_unwritable_logs_folder_keeps_status_and_payload_and_warns(project: Path, tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root writes through folder modes")
    chain = chain_of(bound("example.read"))
    before = chain.call("example.read", encoded({}), context(project))
    locked = tmp_path / "locked"
    logs = locked / ".benchhand" / "logs"
    logs.mkdir(parents=True)
    logs.chmod(0o500)
    try:
        result = chain.call("example.read", encoded({}), context(locked))
    finally:
        logs.chmod(0o700)

    assert (result.status, result.payload) == (before.status, before.payload)
    [warning] = result.findings
    assert (warning.code, warning.severity.value, warning.subject) == (
        findings.AUDIT_NOT_WRITTEN,
        "warning",
        "chain.audit",
    )
    assert "EACCES" in warning.message
    assert str(tmp_path) not in warning.message
    assert not (locked / AUDIT_PATH).exists()


def test_a_write_that_fails_part_way_warns_and_the_next_entry_starts_its_own_line(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    chain = chain_of(bound("example.read"))
    real_write = os.write

    def half(fd: int, data: bytes) -> int:
        return real_write(fd, data[: len(data) // 2])

    monkeypatch.setattr(audit_module.os, "write", half)
    torn = chain.call("example.read", encoded({}), context(project))
    monkeypatch.setattr(audit_module.os, "write", real_write)
    whole = chain.call("example.read", encoded({}), context(project))

    assert [finding.code for finding in torn.findings] == [findings.AUDIT_NOT_WRITTEN]
    assert "part of the line" in torn.findings[0].message
    assert whole.findings == []
    first, second = lines_in(project / AUDIT_PATH)
    with pytest.raises(json.JSONDecodeError):
        json.loads(first)
    AuditEntry.model_validate_json(second)


def _append_calls(project: str, count: int, start: Any, written: Any) -> None:
    """One process's appends, begun when ``start`` is set, on the pinned day. A call that found the file locked
    gives the warning and writes no line; ``written`` counts the others."""
    pin_day()
    start.wait()
    chain = chain_of(bound("example.read"))
    for _ in range(count):
        result = chain.call("example.read", encoded({}), context(Path(project)))
        if not result.findings:
            with written.get_lock():
                written.value += 1
        else:
            assert [finding.code for finding in result.findings] == [findings.AUDIT_NOT_WRITTEN]


def _processes(project: Path, count: int, processes: int) -> int:
    """Run ``processes`` processes that each append ``count`` entries at once; the number of entries written."""
    spawn = multiprocessing.get_context("spawn")
    start, written = spawn.Event(), spawn.Value("i", 0)
    workers = [
        spawn.Process(target=_append_calls, args=(str(project), count, start, written))
        for _ in range(processes)
    ]
    for worker in workers:
        worker.start()
    start.set()
    for worker in workers:
        worker.join(60)
        assert worker.exitcode == 0
    return int(written.value)


def test_two_processes_appending_at_once_leave_only_whole_lines(project: Path) -> None:
    written = _processes(project, count=25, processes=2)

    assert written > 0
    assert len(entries_in(project / AUDIT_PATH)) == written


def test_after_a_torn_tail_a_fresh_process_writes_a_whole_entry_on_its_own_line(
    project: Path, day: str
) -> None:
    (project / AUDIT_PATH).mkdir(parents=True)
    (project / AUDIT_PATH / day).write_bytes(b'{"time": "2026-11-29T10:00:00Z", "call_id": "cut sh')

    assert _processes(project, count=1, processes=1) == 1

    torn, whole = lines_in(project / AUDIT_PATH)
    assert torn.endswith('"cut sh')
    AuditEntry.model_validate_json(whole)


def test_a_file_another_process_holds_locked_gives_the_warning_at_once_and_no_line(
    project: Path, day: str
) -> None:
    chain = chain_of(bound("example.read"))
    (project / AUDIT_PATH).mkdir(parents=True)
    held = os.open(project / AUDIT_PATH / day, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(held, fcntl.LOCK_EX)
        result = chain.call("example.read", encoded({}), context(project))
    finally:
        os.close(held)

    assert [finding.code for finding in result.findings] == [findings.AUDIT_NOT_WRITTEN]
    assert "lock" in result.findings[0].message
    assert lines_in(project / AUDIT_PATH) == []


class _ObservedLock:
    """The audit folder's own lock, with ``blocked`` set when a thread finds it held and has to wait."""

    def __init__(self, inner: threading.Lock, blocked: threading.Event) -> None:
        self._inner = inner
        self._blocked = blocked

    def __enter__(self) -> None:
        if not self._inner.acquire(blocking=False):
            self._blocked.set()
            self._inner.acquire()

    def __exit__(
        self,
        _kind: type[BaseException] | None,
        _value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self._inner.release()


def test_two_calls_of_one_process_that_end_at_once_both_write_their_line(
    project: Path, day: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job's end and the commit of another call of the same server land together (bead bhn-o3ujq). The first
    call holds the day file's real ``flock`` while the second commits: the second waits for the folder's own lock
    and then writes, and never reads the first one's ``flock`` as another process's."""
    folder = project / AUDIT_PATH
    folder.mkdir(parents=True)
    (folder / day).touch()
    chain = chain_of(bound("example.read"))
    second_reached = threading.Event()  # the second call waits for the folder's lock, or has tried the flock
    started: list[threading.Thread] = []
    second: list[Any] = []
    real_lock = audit_module._directory_lock
    real_flock = fcntl.flock

    def observed_lock(descriptor: int) -> Any:
        return _ObservedLock(real_lock(descriptor), second_reached)

    def second_call() -> None:
        second.append(chain.call("example.read", encoded({}), replace(context(project), call_id="call-2")))

    def flock(descriptor: int, operation: int) -> None:
        if started:  # the second call's own attempt: taken, or refused by the first one's lock
            try:
                real_flock(descriptor, operation)
            finally:
                second_reached.set()
            return
        real_flock(descriptor, operation)  # the first call now holds the day file's lock
        started.append(threading.Thread(target=second_call))
        started[0].start()
        second_reached.wait(timeout=30)

    monkeypatch.setattr(audit_module, "_directory_lock", observed_lock)
    monkeypatch.setattr(fcntl, "flock", flock)

    first = chain.call("example.read", encoded({}), context(project))
    started[0].join(timeout=30)

    assert first.findings == []
    assert second[0].findings == []
    assert sorted(entry["call_id"] for entry in entries_in(folder)) == ["call-1", "call-2"]


def _aged(folder: Path, name: str, days: float) -> Path:
    path = folder / name
    path.write_text("{}\n")
    then = time.time() - days * 86_400
    os.utime(path, (then, then))
    return path


def test_files_older_than_the_retention_setting_are_removed_at_chain_start(project: Path) -> None:
    folder = project / AUDIT_PATH
    folder.mkdir(parents=True)
    old = _aged(folder, "2020-01-01.jsonl", days=3)
    recent = _aged(folder, "2020-01-03.jsonl", days=1)
    other = _aged(folder, "notes.txt", days=3)
    chain = chain_of(bound("example.read"), slots=ChainSlots(audit=AuditSettings(retention_days=2)))

    chain.call("example.read", encoded({}), context(project))
    aged_later = _aged(folder, "2020-01-02.jsonl", days=3)
    chain.call("example.read", encoded({}), context(project))

    assert not old.exists()
    assert recent.exists() and other.exists()
    assert aged_later.exists()  # pruned once, when the chain started


@pytest.mark.parametrize("linked", [".benchhand", ".benchhand/logs", ".benchhand/logs/audit"])
def test_a_linked_logs_or_audit_folder_gets_no_line_and_its_target_keeps_every_file(
    project: Path, tmp_path: Path, linked: str
) -> None:
    """A logs or audit folder that is a link to an archive is refused before anything is made, appended or pruned:
    the archive's day-named file past retention keeps its bytes, the call keeps its status, and a warning says why."""
    archive = tmp_path / "archive"
    archive.mkdir()
    sentinel = _aged(archive, "2020-01-01.jsonl", days=90)
    link = project / linked
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(archive, target_is_directory=True)
    chain = chain_of(bound("example.read"), slots=ChainSlots(audit=AuditSettings(retention_days=2)))

    result = chain.call("example.read", encoded({}), context(project))

    assert result.status.value == "ok"
    [warning] = result.findings
    assert (warning.code, warning.subject) == (findings.AUDIT_NOT_WRITTEN, "chain.audit")
    assert "link" in warning.message
    assert str(tmp_path) not in warning.message
    assert sorted(path.name for path in archive.iterdir()) == ["2020-01-01.jsonl"]
    assert sentinel.read_text() == "{}\n"


def test_a_logs_folder_swapped_for_a_link_after_the_walk_leaves_the_link_target_as_it_is(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The logs folder is moved and a link to an archive put in its place after the zone is walked and before the
    prune: the prune and the append go through the held audit folder, so the archive's file past retention keeps
    its bytes and the line lands in the moved folder."""
    archive = tmp_path / "archive"
    (archive / "audit").mkdir(parents=True)
    sentinel = _aged(archive / "audit", "2020-01-01.jsonl", days=90)
    logs = project / PROJECT_LOGS
    (logs / "audit").mkdir(parents=True)
    moved = project / ".benchhand" / "moved"
    held_prune = audit_module.prune

    def swap_then_prune(*args: Any, **kwargs: Any) -> None:
        logs.rename(moved)
        logs.symlink_to(archive, target_is_directory=True)
        held_prune(*args, **kwargs)

    monkeypatch.setattr(audit_module, "prune", swap_then_prune)
    chain = chain_of(bound("example.read"), slots=ChainSlots(audit=AuditSettings(retention_days=2)))

    result = chain.call("example.read", encoded({}), context(project))

    assert (result.status.value, result.findings) == ("ok", [])
    assert sorted(path.name for path in (archive / "audit").iterdir()) == ["2020-01-01.jsonl"]
    assert sentinel.read_text() == "{}\n"
    assert [entry["tool"] for entry in entries_in(moved / "audit")] == ["example.read"]


def test_a_project_root_swapped_for_a_link_before_the_zone_opens_leaves_the_link_target_as_it_is(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the call is bound to the project, and before its logs zone is opened, the project root is moved and a
    link to another project put in its place: the root is refused as a link, so the other project's audit file past
    retention keeps its bytes, it gains no log, and the call keeps its status with the warning."""
    fixture = tmp_path / "fixture"
    (fixture / AUDIT_PATH).mkdir(parents=True)
    sentinel = _aged(fixture / AUDIT_PATH, "2020-01-01.jsonl", days=90)
    before = sorted(path.relative_to(fixture) for path in fixture.rglob("*"))
    held_walk = logs_zone._walk
    swapped: list[Path] = []

    def swap_then_walk(*args: Any, **kwargs: Any) -> int:
        if not swapped:
            project.rename(tmp_path / "moved")
            project.symlink_to(fixture, target_is_directory=True)
            swapped.append(project)
        return held_walk(*args, **kwargs)

    monkeypatch.setattr(logs_zone, "_walk", swap_then_walk)
    chain = chain_of(bound("example.read"), slots=ChainSlots(audit=AuditSettings(retention_days=2)))

    result = chain.call("example.read", encoded({}), context(project))

    assert swapped and result.status.value == "ok"
    assert sentinel.read_text() == "{}\n"
    assert sorted(path.relative_to(fixture) for path in fixture.rglob("*")) == before
    assert [warning.code for warning in result.findings] == [findings.AUDIT_NOT_WRITTEN]


@pytest.mark.parametrize("aged", [False, True], ids=["fresh", "aged-as-the-scanned-file"])
def test_an_expired_file_replaced_after_the_prune_scan_keeps_its_replacement(
    project: Path, monkeypatch: pytest.MonkeyPatch, aged: bool
) -> None:
    """An expired audit file is replaced by another file with other bytes after the prune's scan and before its
    removal, as an editor or a restore would: the prune checks the name again and leaves the replacement, whether
    it is fresh or as old as the file the scan saw."""
    folder = project / AUDIT_PATH
    folder.mkdir(parents=True)
    expired = _aged(folder, "2020-01-01.jsonl", days=90)
    held_scan = audit_module._audit_files_at
    replaced: list[Path] = []

    def scan_then_replace(descriptor: int) -> Any:
        found = held_scan(descriptor)
        if not replaced:
            staged = folder / "staged"
            staged.write_text("replacement\n")
            if aged:
                then = expired.stat().st_mtime
                os.utime(staged, (then, then))
            staged.replace(expired)
            replaced.append(expired)
        return found

    monkeypatch.setattr(audit_module, "_audit_files_at", scan_then_replace)
    chain = chain_of(bound("example.read"), slots=ChainSlots(audit=AuditSettings(retention_days=2)))

    result = chain.call("example.read", encoded({}), context(project))

    assert replaced and (result.status.value, result.findings) == ("ok", [])
    assert expired.read_text() == "replacement\n"


def test_a_project_call_and_a_call_with_the_project_as_state_directory_each_prune_their_own_folder(
    project: Path,
) -> None:
    folders = [project / AUDIT_PATH, project / "logs" / "audit"]
    for folder in folders:
        folder.mkdir(parents=True)
    old = [_aged(folder, "2020-01-01.jsonl", days=3) for folder in folders]
    chain = chain_of(bound("example.read"), slots=ChainSlots(audit=AuditSettings(retention_days=2)))

    chain.call("example.read", encoded({}), context(project))
    chain.call("example.read", encoded({}), context(None, project))

    assert [path.exists() for path in old] == [False, False]
    assert [len(entries_in(folder)) for folder in folders] == [1, 1]


def test_the_retention_setting_is_held_to_its_ceiling(project: Path) -> None:
    folder = project / AUDIT_PATH
    folder.mkdir(parents=True)
    past = _aged(folder, "2020-01-01.jsonl", days=481)
    within = _aged(folder, "2020-01-02.jsonl", days=479)
    chain = chain_of(bound("example.read"), slots=ChainSlots(audit=AuditSettings(retention_days=10_000)))

    chain.call("example.read", encoded({}), context(project))

    assert (past.exists(), within.exists()) == (False, True)


def test_the_limit_defaults_are_those_of_the_registry_entries() -> None:
    assert (audit_module.RETENTION_DAYS, audit_module.RETENTION_DAYS_CEILING) == (30, 480)
    assert (audit_module.ROTATE_BYTES, audit_module.ROTATE_BYTES_CEILING) == (8_388_608, 134_217_728)
    assert ChainSlots().audit == AuditSettings(retention_days=30, rotate_bytes=8_388_608)


class _StandInCache:
    def lookup(self, call: CallState) -> Envelope | None:
        return None

    def store(self, envelope: Envelope) -> None:
        return None


class _StandInTelemetry:
    def record(self, record: TelemetryRecord) -> None:
        return None


def test_the_audit_slot_is_keyword_only_so_the_positional_slots_keep_their_order() -> None:
    stage_check, cache, telemetry = StageCheckUnavailable(), _StandInCache(), _StandInTelemetry()

    slots = ChainSlots(stage_check, cache, telemetry)

    assert (slots.stage_check, slots.cache, slots.telemetry) == (stage_check, cache, telemetry)
    assert slots.audit == audit_module.audit_defaults()


def _gate_sequence(project: Path) -> list[dict[str, Any]]:
    tools = [BoundTool(checked_descriptor(gate), lambda call: ok()) for gate in StageGateClass]
    results = []
    for stage in (Stage.concept, Stage.layout, Stage.design_freeze, Stage.release):
        chain = chain_of(*tools, slots=ChainSlots(stage_check=ShippedFlowStandIn(stage)))
        for tool in tools:
            name = tool.descriptor.name
            results.append(chain.call(name, encoded({}), context(project)).model_dump(mode="json"))
    return results


def test_deleting_the_audit_folder_before_a_gate_sequence_gives_the_same_envelopes(project: Path) -> None:
    with_folder = _gate_sequence(project)
    shutil.rmtree(project / AUDIT_PATH)

    without_folder = _gate_sequence(project)

    assert without_folder == with_folder
    assert {result["status"] for result in with_folder} == {"ok", "refused"}


def _pending_envelope() -> Envelope:
    """The pending example of the envelope contract's own examples."""
    examples = json.loads(
        (files("benchhand_contracts") / "examples/envelope/envelope.examples.json").read_text()
    )
    instances = [instance for case in examples["cases"] for instance in case["valid"]]
    return Envelope.model_validate(next(item for item in instances if item.get("status") == "pending"))


def test_a_pending_start_and_a_finalised_job_carry_the_job_id(project: Path) -> None:
    pending = _pending_envelope()
    assert pending.job is not None
    chain_of(BoundTool(tool_descriptor("example.start"), lambda call: pending.model_copy(deep=True))).call(
        "example.start", encoded({}), context(project)
    )
    finalised = CallState(
        descriptor=tool_descriptor("example.start"),
        context=context(project),
        facts=CallFacts(finalised_job_id=pending.job.job_id),
        envelope=ok(),
    )

    AuditStep().commit(finalised)

    assert finalised.added == []
    assert [(entry["status"], entry.get("job_id")) for entry in entries_in(project / AUDIT_PATH)] == [
        ("pending", pending.job.job_id),
        ("ok", pending.job.job_id),
    ]
