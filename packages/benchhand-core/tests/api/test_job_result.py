# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The jobs.result operation, job_result (spec 004 FR-032, FR-049, FR-051, FR-055, FR-059; critique C3, C4;
spec 011 A5): the kept result of a finished job, served from its file by a fresh service after a restart, over real
processes and the project's real state database, run in process.

Every case of the finding table that jobs.result reaches is answered with an outcome whose finding carries that
code and the table's result, and none raises.
"""

from __future__ import annotations

import gc
import hashlib
import io
import json
import os
import re
import select
import subprocess
import weakref
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Envelope as CheckedEnvelope
from benchhand_contracts import ProvenanceStamp, violations
from benchhand_contracts.models.jobs.job_schema import JobStatus, ReRunCall
from benchhand_contracts.provenance import PROVENANCE_SCHEMA_ID
from benchhand_core.jobs import (
    Delivered,
    JobService,
    JobSpec,
    JobStart,
    Refused,
    Started,
    cancel_job,
    job_result,
)
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.finalise import ResultFinaliser
from benchhand_core.jobs.journal import JobJournal, RowRefused, RowRule
from benchhand_core.jobs.limits import RESULT_MAX_BYTES
from benchhand_core.middleware.digest import canonical_json
from job_support import (
    EMPTY_RESULT,
    STARTUP_SECONDS,
    ServiceChild,
    journal_row,
    python,
    rows,
    wait_until,
)
from pydantic import JsonValue
from repo_support import CHECKOUT

from api.chain_jobs import (
    NO_ARGUMENTS,
    SYNTHETIC_START,
    Counted,
    audit_entries,
    call_audit,
    completion_entry,
    start_job,
    waiting_call,
)

Pids = Any  # tests/conftest.py's Pids fixture, which tests/api can't import by name
DATA_MODEL = CHECKOUT / "specs" / "004-jobs" / "data-model.md"
SLEEP = python("import time; time.sleep(600)")
WRITES_OUTPUT = "import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write('{\"answer\": 42}')"
WRITES_FLOATS_PAST_2_53 = (
    "import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w')"
    '.write(\'{"big": 9007199254740992.0, "bigger": -1152921504606846976.0}\')'
)
FAILS = python("raise SystemExit(3)")
KEY = "build:LMP-0003"
CALL: dict[str, JsonValue] = {
    "kind": "kernel/build",
    "arguments": {"version": "LMP-0003"},
    "idempotency_key": KEY,
}
SEAL_RECOVERY = ReRunCall(tool="version.seal", arguments={"version": "LMP-0003"})
MARKER = "content-of-the-linked-file"


@pytest.fixture
def services() -> Iterator[ExitStack]:
    with ExitStack() as stack:
        yield stack


def open_service(project: Path, services: ExitStack) -> JobService:
    return services.enter_context(JobService(project, grace_seconds=0.5))


def start_of(
    argv: list[str],
    *,
    arguments: dict[str, JsonValue] | None = None,
    recovery: ReRunCall | None = None,
) -> JobStart:
    """A jobs.start of the command `argv`, with `arguments` (an unkeyed call by default). `start_job` here gives the
    job the chain's finaliser."""
    return JobStart(
        "jobs.start",
        NO_ARGUMENTS if arguments is None else arguments,
        JobSpec("kernel/build", argv),
        recovery,
        finaliser=EMPTY_RESULT,
    )


def run_to_end(service: JobService, start: JobStart, counted: Counted | None = None) -> str:
    started = start_job(service, start, wrap=counted)
    assert isinstance(started, Started), started
    job_id = started.handle.job_id
    assert wait_until(
        lambda: service.status(job_id).status not in (JobStatus.queued, JobStatus.running), STARTUP_SECONDS
    )
    return job_id


def kept(project: Path, job_id: str) -> Path:
    return project.resolve() / ".benchhand" / "logs" / "jobs" / f"{job_id}.result.json"


def delivered(outcome: object) -> bytes:
    """The RFC 8785 bytes of a delivered result."""
    assert isinstance(outcome, Delivered), outcome
    return canonical_json(outcome.payload.result)


def refused(outcome: object, code: str) -> Refused:
    """`outcome` as a refusal with `code`, whose result is the finding table's."""
    assert isinstance(outcome, Refused), outcome
    assert (outcome.code, outcome.status.value) == (code, finding_table()[code])
    assert outcome.finding.subject == "jobs.result"
    return outcome


def finding_table() -> dict[str, str]:
    """Each code of data-model.md's finding table, with its result: `error`, `refused` or `none`."""
    section = DATA_MODEL.read_text().split("## Finding codes", 1)[1].split("\n## ", 1)[0]
    return dict(re.findall(r"^\| `(jobs\.[a-z_]+)` \| [^|]+ \| `?(error|refused|none)", section, re.M))


def test_the_finding_table_refuses_each_code_that_jobs_result_answers() -> None:
    table = finding_table()
    assert {
        code: table[code] for code in ("jobs.not_finalised", "jobs.result_missing", "jobs.result_too_large")
    } == {
        "jobs.not_finalised": "refused",
        "jobs.result_missing": "refused",
        "jobs.result_too_large": "refused",
    }
    assert table["jobs.result_changed"] == "none"  # superseded: a read doesn't compare the digest


# -- the kept result -----------------------------------------------------------------------------------------------


def test_a_fresh_service_serves_each_finished_jobs_kept_result_unchanged_on_every_lookup(
    project: Path,
) -> None:
    """FR-049, FR-059, spec 011 A5: a succeeded, a failed (no worker output) and a cancelled job each have a kept
    result, and so does a job whose output holds floats past 2^53, which RFC 8785 writes in integer form. After the
    service that ran them is closed, a fresh one returns the bytes the chain's finaliser returned beside the job's
    handle, which names the kept file, and two further lookups return the same bytes."""
    counted = Counted()
    with JobService(project, grace_seconds=0.5) as first:
        succeeded = run_to_end(first, start_of(python(WRITES_OUTPUT)), counted)
        in_session = job_result(first, succeeded)
        assert isinstance(in_session, Delivered), in_session
        assert in_session.payload.job.result_path == str(kept(project, succeeded))
        failed = run_to_end(first, start_of(FAILS), counted)
        large = run_to_end(first, start_of(python(WRITES_FLOATS_PAST_2_53)), counted)
        started = start_job(first, start_of(SLEEP), wrap=counted)
        assert isinstance(started, Started)
        cancel_job(first, started.handle.job_id)
        cancelled = started.handle.job_id
    jobs = {
        succeeded: JobStatus.succeeded,
        failed: JobStatus.failed,
        large: JobStatus.succeeded,
        cancelled: JobStatus.cancelled,
    }
    returned = counted.returned
    assert set(returned) == set(jobs)
    assert json.loads(returned[failed])["findings"][0]["code"] == "chain.job.output_invalid"
    assert b'"big":9007199254740992,"bigger":-1152921504606847000' in returned[large]
    with JobService(project, grace_seconds=0.5) as fresh:
        for job_id, status in jobs.items():
            lookups = [job_result(fresh, job_id) for _ in range(3)]
            assert [delivered(outcome) for outcome in lookups] == [returned[job_id]] * 3
            payload = lookups[0].payload  # type: ignore[union-attr]
            assert (payload.job.job_id, payload.job.status) == (job_id, status)
            assert payload.job.result_path == str(kept(project, job_id))
            assert hashlib.sha256(delivered(lookups[0])).hexdigest() == rows(project)[job_id]["resultSha256"]


def test_a_kept_result_whose_bytes_changed_is_served_as_it_now_reads(
    project: Path, services: ExitStack
) -> None:
    """FR-032, FR-051: a read doesn't compare the file's sha256 with the row's, so an edited file is served as it
    reads, and the row keeps the digest written at finalisation."""
    service = open_service(project, services)
    job_id = run_to_end(service, start_of(python(WRITES_OUTPUT)))
    digest = rows(project)[job_id]["resultSha256"]
    edited = canonical_json({"edited": True})
    kept(project, job_id).write_bytes(edited)
    assert delivered(job_result(service, job_id)) == edited
    assert rows(project)[job_id]["resultSha256"] == digest


# -- the chain's finaliser ------------------------------------------------------------------------------------------

WRITES_BAD_PAYLOAD = (
    "import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write('{\"answer\": \"forty-two\"}')"
)
ANSWER_PAYLOAD = {
    "type": "object",
    "required": ["answer"],
    "properties": {"answer": {"type": "integer"}},
}
"""The payload contract of the synthetic start tool in the tests that check a job's result against it."""


def kept_envelope(counted: Counted, job_id: str) -> dict[str, Any]:
    """The envelope a job was finalised to, checked against the envelope contract and its stamp against the
    provenance contract."""
    wire = json.loads(counted.returned[job_id])
    CheckedEnvelope.model_validate(wire)
    assert violations(PROVENANCE_SCHEMA_ID, wire["provenance"]) == []
    ProvenanceStamp.model_validate(wire["provenance"])
    return wire


def test_each_finished_job_is_finalised_once_under_the_starting_tools_descriptor_and_audited_once(
    project: Path, services: ExitStack
) -> None:
    """Spec 011 FR-062, FR-023: a succeeded, a cancelled and a failed job with no output are each handed to the
    chain's finaliser once. Each result is an envelope that names the starting tool, carries its provenance stamp
    and validates against the tool's payload contract; each writes exactly one completion audit entry, whose job
    id is the job's; and the row's resultSha256 is the sha256 of the bytes the finaliser returned."""
    service = open_service(project, services)
    counted = Counted()
    succeeded = run_to_end(service, start_of(python(WRITES_OUTPUT), arguments=dict(CALL)), counted)
    failed = run_to_end(service, start_of(FAILS), counted)
    started = start_job(service, start_of(SLEEP), wrap=counted)
    assert isinstance(started, Started)
    cancelled = started.handle.job_id
    cancel_job(service, cancelled)

    assert sorted(finished.job_id for finished in counted.handed) == sorted([succeeded, failed, cancelled])
    expected = {succeeded: "ok", failed: "error", cancelled: "error"}
    for job_id, status in expected.items():
        wire = kept_envelope(counted, job_id)
        assert (wire["status"], wire["provenance"]["tool"]) == (status, SYNTHETIC_START)
        entry = completion_entry(service, job_id)
        assert (entry["status"], entry["tool"]) == (status, SYNTHETIC_START)
        assert rows(project)[job_id]["resultSha256"] == hashlib.sha256(counted.returned[job_id]).hexdigest()
    assert wire_codes(counted, failed) == ["chain.job.output_invalid"]
    assert wire_codes(counted, cancelled) == ["chain.job.output_invalid"]
    assert json.loads(counted.returned[succeeded])["payload"] == {"answer": 42}


def wire_codes(counted: Counted, job_id: str) -> list[str]:
    return [finding["code"] for finding in json.loads(counted.returned[job_id])["findings"]]


def test_a_job_result_is_validated_against_the_starting_tools_payload_contract(
    project: Path, services: ExitStack
) -> None:
    """Spec 011 FR-023: the finaliser runs the tool's outbound validation, so output the payload contract refuses
    ends as an error whose finding says so, and output it accepts ends ok."""
    service = open_service(project, services)
    counted = Counted()
    good = start_job(service, start_of(python(WRITES_OUTPUT)), wrap=counted, payload=ANSWER_PAYLOAD)
    bad = start_job(service, start_of(python(WRITES_BAD_PAYLOAD)), wrap=counted, payload=ANSWER_PAYLOAD)
    assert isinstance(good, Started) and isinstance(bad, Started)
    for started in (good, bad):
        job_id = started.handle.job_id
        assert wait_until(
            lambda job_id=job_id: service.status(job_id).status not in (JobStatus.queued, JobStatus.running),
            STARTUP_SECONDS,
        )
    assert kept_envelope(counted, good.handle.job_id)["status"] == "ok"
    refused_wire = kept_envelope(counted, bad.handle.job_id)
    assert refused_wire["status"] == "error"
    assert [finding["code"] for finding in refused_wire["findings"]] == ["chain.validation.result_invalid"]


CHAIN_SERVICE_CHILD = """
import json, sys, time
from api.chain_jobs import start_job
from benchhand_core.jobs import JobService, JobSpec, JobStart
from job_support import EMPTY_RESULT
service = JobService(sys.argv[1])
arguments, argv = json.loads(sys.argv[2]), json.loads(sys.argv[3])
start = JobStart("jobs.start", arguments, JobSpec("kernel/build", argv), finaliser=EMPTY_RESULT)
print(start_job(service, start).handle.job_id, flush=True)
time.sleep(600)
"""
"""A job service in a child process that starts one job through the chain, as ``start_job`` does, with the chain's
finaliser, prints its job id, and keeps running until it is killed."""
WRITES_OUTPUT_AND_SLEEPS = python(
    "import os, time\n"
    "path = os.environ['BENCHHAND_JOB_RESULT']\n"
    "with open(path + '.part', 'w') as output:\n"
    "    output.write('{\"answer\": 42}')\n"
    "os.replace(path + '.part', path)\n"
    "time.sleep(600)"
)


def chain_service_child(project: Path, arguments: dict[str, JsonValue], argv: list[str]) -> ServiceChild:
    """Run ``CHAIN_SERVICE_CHILD`` for `project`, which starts the job `argv` of a jobs.start call with `arguments`.
    Returns once the child reported the job id; the caller kills it."""
    tests = str(Path(__file__).resolve().parents[1])
    process = subprocess.Popen(
        python(CHAIN_SERVICE_CHILD, str(project), json.dumps(arguments), json.dumps(argv)),
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, [tests, os.environ.get("PYTHONPATH")]))},
    )
    assert process.stdout is not None
    child = ServiceChild(process, [])
    try:
        ready, _, _ = select.select([process.stdout], [], [], STARTUP_SECONDS)
        assert ready, "the service child did not report its job in time"
        child.job_ids = [process.stdout.readline().strip()]
        assert child.job_ids[0], "the service child did not report its job"
    except BaseException:
        child.kill()
        raise
    return child


def test_a_job_started_through_the_chain_and_interrupted_is_not_finalised_and_writes_no_completion_entry(
    project: Path, pids: Pids, services: ExitStack
) -> None:
    """Spec 011 FR-062, spec 004 FR-057: a job started through the chain, with its pending audit entry written and
    its worker's output on disk, whose owner is then killed, is judged interrupted by the next service. It has no
    result, so the finaliser never ran and no completion audit entry is written."""
    jobs = project.resolve() / ".benchhand" / "logs" / "jobs"
    owner = chain_service_child(project, dict(CALL), WRITES_OUTPUT_AND_SLEEPS)
    [job_id] = owner.job_ids
    try:
        pids.known += [owner.process.pid, rows(project)[job_id]["process"]["pid"]]
        assert wait_until(lambda: (jobs / f"{job_id}.output.json").exists(), STARTUP_SECONDS)
    finally:
        owner.kill()

    service = open_service(project, services)
    refused(job_result(service, job_id), "jobs.not_finalised")
    row = rows(project)[job_id]
    assert row["status"] == "interrupted"
    assert (row.get("resultPath"), row.get("resultSha256")) == (None, None)
    assert not kept(project, job_id).exists()
    audit = call_audit(service, job_id)
    assert (audit.pending["status"], audit.pending["tool"]) == ("pending", SYNTHETIC_START)
    assert audit.completions == []
    assert len(audit_entries(service)) == 1


def test_lookups_after_the_job_ended_finalise_nothing_more_and_add_no_audit_entry(project: Path) -> None:
    """FR-059, spec 011 FR-062: two lookups, and one more from a fresh service, read the kept file. The finaliser
    isn't called again, and no completion entry is added."""
    counted = Counted()
    with JobService(project, grace_seconds=0.5) as first:
        job_id = run_to_end(first, start_of(python(WRITES_OUTPUT), arguments=dict(CALL)), counted)
        entries = audit_entries(first)
        assert len(counted.handed) == 1
        kept_bytes = [delivered(job_result(first, job_id)) for _ in range(2)]
    with JobService(project, grace_seconds=0.5) as fresh:
        kept_bytes.append(delivered(job_result(fresh, job_id)))
        assert audit_entries(fresh) == entries
    assert kept_bytes == [counted.returned[job_id]] * 3
    assert len(counted.handed) == 1


def test_a_keyed_starts_inputs_digest_is_the_arguments_digest_of_its_audit_entry(
    project: Path, services: ExitStack
) -> None:
    """Spec 011 FR-020, spec 004 S6: the journal row's inputsDigest and the call's audit entry arguments_sha256 are
    the one digest, the call's arguments without its idempotency key."""
    service = open_service(project, services)
    job_id = run_to_end(service, start_of(python(WRITES_OUTPUT), arguments=dict(CALL)))
    audit = call_audit(service, job_id)
    pending, [completion] = audit.pending, audit.completions
    assert (
        rows(project)[job_id]["inputsDigest"] == pending["arguments_sha256"] == completion["arguments_sha256"]
    )


def test_the_service_releases_a_finaliser_once_its_result_is_kept(project: Path, services: ExitStack) -> None:
    """The finaliser keeps the bytes of its job, so neither the service nor the job's start may keep the finaliser
    once the result is on disk."""
    service = open_service(project, services)
    held: list[weakref.ref[ResultFinaliser]] = []

    def watch(inner: ResultFinaliser) -> ResultFinaliser:
        held.append(weakref.ref(inner))
        return inner

    job_id = run_to_end(service, start_of(python(WRITES_OUTPUT), arguments=dict(CALL)), watch)  # type: ignore[arg-type]
    gc.collect()
    assert [ref() for ref in held] == [None]
    assert delivered(job_result(service, job_id))


def test_the_service_releases_the_finaliser_of_a_job_whose_launch_failed(
    project: Path, services: ExitStack, tmp_path: Path
) -> None:
    """A job that failed to launch is never reaped, so the service must release its finaliser when it fails the
    launch: the call's report and chain stay alive otherwise, for as long as the service does."""
    service = open_service(project, services)
    held: list[weakref.ref[ResultFinaliser]] = []

    def watch(inner: ResultFinaliser) -> ResultFinaliser:
        held.append(weakref.ref(inner))
        return inner

    outcome = start_job(service, start_of([str(tmp_path / "no-such-program")]), wrap=watch)  # type: ignore[arg-type]
    assert isinstance(outcome, Refused)
    assert outcome.code == "jobs.launch_failed"
    gc.collect()
    assert [ref() for ref in held] == [None]


def test_the_service_releases_the_finaliser_of_a_failed_launch_whose_failed_row_the_journal_refuses(
    project: Path, services: ExitStack, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#309 r2: the release comes before the failed row's write, so a refused write still lets the finaliser go."""
    service = open_service(project, services)
    held: list[weakref.ref[ResultFinaliser]] = []
    write = JobJournal.write

    def refuse_failed(journal: JobJournal, entry: Any) -> Any:
        if entry.status is JobStatus.failed:
            raise RowRefused(RowRule.valid_entry)
        return write(journal, entry)

    def watch(inner: ResultFinaliser) -> ResultFinaliser:
        held.append(weakref.ref(inner))
        return inner

    monkeypatch.setattr(JobJournal, "write", refuse_failed)
    outcome = start_job(service, start_of([str(tmp_path / "no-such-program")]), wrap=watch)  # type: ignore[arg-type]
    monkeypatch.setattr(JobJournal, "write", write)
    assert isinstance(outcome, Refused)
    assert outcome.code != "jobs.launch_failed"
    gc.collect()
    assert [ref() for ref in held] == [None]


# -- no result to serve --------------------------------------------------------------------------------------------


def test_a_running_job_is_not_finalised_with_a_status_next_action(project: Path, services: ExitStack) -> None:
    """FR-049, critique C4."""
    service = open_service(project, services)
    started = start_job(service, start_of(SLEEP))
    assert isinstance(started, Started)
    outcome = refused(job_result(service, started.handle.job_id), "jobs.not_finalised")
    assert [(action.tool, action.arguments) for action in outcome.next_actions] == [
        ("jobs.status", {"job_id": started.handle.job_id})
    ]


def test_an_interrupted_job_is_not_finalised_with_the_call_that_started_it(
    project: Path, pids: Pids, services: ExitStack
) -> None:
    """FR-012, FR-049: a row whose owner is gone is judged interrupted by a fresh service, which has no result for
    it and names the call that started it."""
    row = journal_row(project, pids, arguments={"version": "LMP-0003"})
    outcome = refused(job_result(open_service(project, services), row["jobId"]), "jobs.not_finalised")
    assert rows(project)[row["jobId"]]["status"] == "interrupted"
    assert [(action.tool, action.arguments) for action in outcome.next_actions] == [
        (row["tool"], {"version": "LMP-0003"})
    ]


def link_to_a_file(path: Path) -> None:
    linked = path.with_name("elsewhere.json")
    linked.write_text(f'{{"{MARKER}": true}}')
    path.unlink()
    path.symlink_to(linked)


def a_directory(path: Path) -> None:
    path.unlink()
    path.mkdir()
    (path / "inner.json").write_text(MARKER)


def a_fifo(path: Path) -> None:
    path.unlink()
    os.mkfifo(path)


def not_json(path: Path) -> None:
    path.write_bytes(b"\xff" + MARKER.encode())


def holds(constant: str) -> Callable[[Path], None]:
    """Replaces the kept result with an object holding `constant`, which Python's JSON reads by default."""

    def replace(path: Path) -> None:
        path.write_text(f'{{"{MARKER}": {constant}}}')

    return replace


@pytest.mark.parametrize(
    "replace",
    [
        Path.unlink,
        link_to_a_file,
        a_directory,
        a_fifo,
        not_json,
        holds("NaN"),
        holds("Infinity"),
        holds("-Infinity"),
        holds("1" + "0" * 309),
        holds("1e400"),
    ],
    ids=[
        "gone",
        "link",
        "directory",
        "fifo",
        "not-json",
        "nan",
        "infinity",
        "minus-infinity",
        "integer-past-binary64",
        "float-past-binary64",
    ],
)
def test_a_kept_result_that_is_gone_or_not_a_regular_file_is_missing_and_its_content_not_served(
    project: Path, services: ExitStack, replace: Callable[[Path], None]
) -> None:
    """FR-051: the file is opened without following a link and read only as a regular file. Anything else is
    jobs.result_missing, whose outcome holds nothing of what is there; a FIFO isn't waited on."""
    service = open_service(project, services)
    job_id = run_to_end(service, start_of(python(WRITES_OUTPUT), arguments=dict(CALL)))
    replace(kept(project, job_id))
    outcome = refused(job_result(service, job_id), "jobs.result_missing")
    assert MARKER not in repr(outcome)
    assert len(outcome.next_actions) == 1


def test_a_missing_result_of_a_repeatable_kind_reruns_the_original_call_under_a_fresh_key(
    project: Path, services: ExitStack
) -> None:
    """FR-032, critique C3: a null recoveryAction names the original call under another key, so following it
    starts a fresh run rather than replaying the job that lost its result. Each lookup names the same call."""
    with JobService(project, grace_seconds=0.5) as first:
        job_id = run_to_end(first, start_of(python(WRITES_OUTPUT), arguments=dict(CALL)))
    kept(project, job_id).unlink()
    service = open_service(project, services)
    lookups = [refused(job_result(service, job_id), "jobs.result_missing") for _ in range(2)]
    assert lookups[0].next_actions == lookups[1].next_actions
    (action,) = lookups[0].next_actions
    assert action.tool == SYNTHETIC_START
    arguments = dict(action.arguments or {})
    key = arguments.pop("idempotency_key")
    assert key != KEY
    assert arguments == {"kind": "kernel/build", "arguments": {"version": "LMP-0003"}}
    rerun = start_of(python(WRITES_OUTPUT), arguments=arguments | {"idempotency_key": key})
    assert isinstance(start_job(service, rerun), Started)


def test_a_missing_result_of_a_kind_that_isnt_repeatable_names_the_recovery_action_recorded_at_start(
    project: Path, services: ExitStack
) -> None:
    """FR-032, critique C3: the starting service is closed, so no JobStart is in memory. A fresh service answers
    the next action from the row's recoveryAction alone."""
    with JobService(project, grace_seconds=0.5) as first:
        job_id = run_to_end(first, start_of(FAILS, arguments=dict(CALL), recovery=SEAL_RECOVERY))
    kept(project, job_id).unlink()
    outcome = refused(job_result(open_service(project, services), job_id), "jobs.result_missing")
    assert [(action.tool, action.arguments) for action in outcome.next_actions] == [
        ("version.seal", {"version": "LMP-0003"})
    ]


# -- the result cap ------------------------------------------------------------------------------------------------


def test_a_kept_file_over_the_cap_is_too_large_and_not_read(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-055: the fixed 8 MiB cap is checked before the read. A kept file within the cap is read, which shows the
    spy sees the read; one over it isn't."""
    service = open_service(project, services)
    job_id = run_to_end(service, start_of(python(WRITES_OUTPUT)))
    reads: list[int] = []

    class RecordedReads(io.BufferedReader):
        def read(self, size: int | None = -1, /) -> bytes:
            reads.append(-1 if size is None else size)
            return super().read(size)

    monkeypatch.setattr(
        service_module,
        "open",
        lambda fd, mode: RecordedReads(io.FileIO(fd, mode.replace("b", ""))),
        raising=False,
    )
    assert isinstance(job_result(service, job_id), Delivered)
    assert reads
    reads.clear()
    kept(project, job_id).write_bytes(b"{" + b" " * RESULT_MAX_BYTES + b"}")
    outcome = refused(job_result(service, job_id), "jobs.result_too_large")
    assert outcome.next_actions == ()
    assert reads == []


def test_a_result_over_the_cap_when_finalised_is_too_large_before_and_after_a_restart(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-049, FR-055: a finalised result over the cap isn't kept; its row has resultSha256 and no resultPath, and
    jobs.result answers jobs.result_too_large for it, never jobs.result_missing, in the session and after it."""
    monkeypatch.setattr(service_module, "RESULT_MAX_BYTES", 8)
    with JobService(project, grace_seconds=0.5) as first:
        job_id = run_to_end(first, start_of(FAILS, arguments=dict(CALL)))
        row = rows(project)[job_id]
        assert row["resultPath"] is None and row["resultSha256"] is not None
        refused(job_result(first, job_id), "jobs.result_too_large")
    monkeypatch.undo()
    with JobService(project, grace_seconds=0.5) as fresh:
        refused(job_result(fresh, job_id), "jobs.result_too_large")


# -- a failed job's failure report -------------------------------------------------------------------------------

REPORTED_FINDING = {
    "code": "kernel.part.failed",
    "severity": "error",
    "path": "design/parts/LMP-0001/part.py",
    "line": 12,
    "message": "LMP-0001 failed at line 12: the sketch isn't closed.",
}
REPORTED_DETAIL = {"parts": [{"part": "LMP-0001", "built": False}, {"part": "LMP-0002", "built": True}]}
FAILS_WITH_A_REPORT = python(
    "import json, os, sys\n"
    f"report = {{'findings': [{REPORTED_FINDING!r}], 'payload': {REPORTED_DETAIL!r}}}\n"
    "open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write(json.dumps(report))\n"
    "sys.exit(3)"
)


def test_a_failed_jobs_report_reaches_jobs_result_while_the_job_stays_failed(
    project: Path, services: ExitStack
) -> None:
    """Spec 011 FR-062 (bhn-rv7g0): a failed worker's findings and detail are in the kept envelope, which a fresh
    service's jobs.result serves unchanged, with the job's own finding first and the job's status still failed."""
    service = open_service(project, services)
    counted = Counted()
    failed = run_to_end(service, start_of(FAILS_WITH_A_REPORT), counted)

    wire = kept_envelope(counted, failed)
    assert wire["status"] == "error"
    assert [finding["code"] for finding in wire["findings"]] == [
        "kernel.part.failed",
        "chain.job.not_succeeded",
    ]
    assert wire["findings"][0] == REPORTED_FINDING
    assert wire["payload"] == REPORTED_DETAIL
    assert service.status(failed).status is JobStatus.failed
    with JobService(project, grace_seconds=0.5) as fresh:
        outcome = job_result(fresh, failed)
        assert delivered(outcome) == counted.returned[failed]
        assert outcome.payload.job.status is JobStatus.failed  # type: ignore[union-attr]


def test_a_waiting_call_returns_the_failed_jobs_report_as_jobs_result_keeps_it(
    project: Path, services: ExitStack
) -> None:
    """Spec 011 FR-062, spec 016 FR-016: the call that waits for a failed job returns the job's finalised result,
    so what it sends is what jobs.result serves for the same job. The report's findings are in severity order, the
    chain's ``chain.job.not_succeeded`` among its errors, and the worker's own ``after_cut`` is gone from both."""
    service = open_service(project, services)
    counted = Counted()
    warning = {**REPORTED_FINDING, "code": "kernel.part.slow", "severity": "warning", "after_cut": True}
    report = {"findings": [warning, {**REPORTED_FINDING, "after_cut": True}], "payload": REPORTED_DETAIL}
    worker = python(
        "import json, os, sys\n"
        f"open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write(json.dumps({report!r}))\n"
        "sys.exit(3)"
    )

    answered, failed = waiting_call(service, start_of(worker), wrap=counted)

    served = json.loads(delivered(job_result(service, failed)))
    sent = answered.to_wire()
    assert service.status(failed).status is JobStatus.failed
    assert [finding["code"] for finding in served["findings"]] == [
        "kernel.part.failed",
        "chain.job.not_succeeded",
        "kernel.part.slow",
        "chain.provenance.not_stamped",  # the job ended before the waiting call's body returned
    ]
    assert all("after_cut" not in finding for finding in served["findings"])
    assert {key: sent[key] for key in ("status", "findings", "payload", "guidance")} == {
        key: served[key] for key in ("status", "findings", "payload", "guidance")
    }
    assert served["payload"] == REPORTED_DETAIL


def test_a_keyed_retry_of_a_job_that_failed_with_a_report_starts_fresh(
    project: Path, services: ExitStack
) -> None:
    """Spec 004 FR-024, FR-028 with spec 011 FR-062: keeping the report leaves the job failed, so its key starts a
    fresh run with a new job id, and the old job keeps its report."""
    service = open_service(project, services)
    counted = Counted()
    old = run_to_end(service, start_of(FAILS_WITH_A_REPORT, arguments=dict(CALL)), counted)

    retry = run_to_end(service, start_of(python(WRITES_OUTPUT), arguments=dict(CALL)), counted)

    assert retry != old
    assert service.status(retry).status is JobStatus.succeeded
    assert json.loads(counted.returned[retry])["payload"] == {"answer": 42}
    assert json.loads(delivered(job_result(service, old)))["payload"] == REPORTED_DETAIL
    assert service.status(old).status is JobStatus.failed


# -- a fresh run under the key -------------------------------------------------------------------------------------


def test_a_failed_jobs_kept_result_outlives_a_fresh_run_of_its_key_that_fails_to_launch(
    project: Path, services: ExitStack, tmp_path: Path
) -> None:
    """FR-024, FR-050: the key of a failed job starts a fresh run. That run's launch fails, and the old job still
    serves its kept result with its original sha256."""
    service = open_service(project, services)
    counted = Counted()
    old = run_to_end(service, start_of(FAILS, arguments=dict(CALL)), counted)
    relaunch = start_job(service, start_of([str(tmp_path / "no-such-program")], arguments=dict(CALL)))
    assert isinstance(relaunch, Refused) and relaunch.code == "jobs.launch_failed"
    assert relaunch.finding.subject == SYNTHETIC_START
    returned = counted.returned[old]
    assert delivered(job_result(service, old)) == returned
    assert rows(project)[old]["resultSha256"] == hashlib.sha256(returned).hexdigest()
