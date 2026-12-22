# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job service: start, progress, status, result, cancellation and reaping, with real processes."""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import sqlite3
import threading
from contextlib import closing
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import ContractRefusal
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobSettings, JobStatus, ReRunCall
from benchhand_core.jobs import (
    JobError,
    JobNotSucceeded,
    JobService,
    JobSpec,
    JobStart,
    LegacyRunFolder,
    UnknownJob,
)
from benchhand_core.jobs import journal as journal_module
from benchhand_core.jobs import process as process_module
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.errors import JobResultTooLarge
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.journal import JobJournal, OutcomesUnwritten, RowRefused, RowRule
from benchhand_core.jobs.limits import RESULT_MAX_BYTES
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.middleware.digest import arguments_digest, canonical_sha256
from conftest import Pids
from job_support import (
    EMPTY_RESULT,
    FAMILY,
    LEAVER,
    LINGERER,
    python,
    read_only_write,
    rows,
    running,
    unkeyed,
)
from wait_support import wait_until

STARTUP_SECONDS = 120.0


def finished(service: JobService, job_id: str) -> JobHandle:
    wait_until(
        lambda: service.status(job_id).status not in (JobStatus.queued, JobStatus.running),
        STARTUP_SECONDS,
        what="service.status(job_id).status not in (JobStatus.queued, JobStatus.running)",
    )
    return service.status(job_id)


def test_start_records_a_running_job_in_its_own_group(service: JobService, project: Path, pids: Pids) -> None:
    marker = project / "pids"
    handle = service.start(unkeyed(JobSpec("kernel/build", python(FAMILY, str(marker)))))
    child, _ = pids.family(marker)
    assert (handle.status, handle.kind) == (JobStatus.running, "kernel/build")
    row = rows(project)[handle.job_id]
    supervisor = row["process"]["pid"]
    assert row["owner"]["pid"] == os.getpid()
    assert os.getsid(child) == supervisor  # under the supervisor...
    assert os.getpgid(child) not in (supervisor, os.getpgrp())  # ...in a process group of its own


def test_a_job_that_exits_zero_succeeds_with_its_result(service: JobService, project: Path) -> None:
    code = "import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write('{\"ok\": true}')"
    handle = service.start(unkeyed(JobSpec("kernel/build", python(code))))
    done = finished(service, handle.job_id)
    assert (done.status, done.exit_code, done.error) == (JobStatus.succeeded, 0, None)
    assert done.finished_at is not None
    result = service.result(handle.job_id)
    assert json.loads(service.read_result(handle.job_id)) == {"ok": True}
    assert done.result_path == str(result)


def test_a_kind_of_its_own_tool_can_choose_its_result_path(service: JobService, project: Path) -> None:
    target = project / "out" / "answer.txt"
    target.parent.mkdir()
    code = "import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write('42')"
    handle = service.start(unkeyed(JobSpec("version/seal", python(code), result_path=target), "version.seal"))
    finished(service, handle.job_id)
    assert service.result(handle.job_id) == target.resolve()


def test_success_without_a_result_file_has_no_result_path(service: JobService) -> None:
    handle = service.start(unkeyed(JobSpec("kernel/build", python("pass"))))
    assert finished(service, handle.job_id).result_path is None
    with pytest.raises(JobNotSucceeded):
        service.result(handle.job_id)


def test_a_job_that_exits_nonzero_or_dies_of_a_signal_fails(service: JobService) -> None:
    failing = service.start(unkeyed(JobSpec("kernel/build", python("import sys; sys.exit(3)"))))
    done = finished(service, failing.job_id)
    assert (done.status, done.exit_code, done.error) == (JobStatus.failed, 3, "the job exited with status 3")
    killed = service.start(
        unkeyed(JobSpec("kernel/build", python("import os, signal; os.kill(os.getpid(), signal.SIGUSR1)")))
    )
    done = finished(service, killed.job_id)
    assert (done.status, done.exit_code) == (JobStatus.failed, -signal.SIGUSR1)
    with pytest.raises(JobNotSucceeded):
        service.result(failing.job_id)


def test_output_goes_to_the_log_not_to_the_service(service: JobService) -> None:
    handle = service.start(
        unkeyed(JobSpec("kernel/build", python("import sys; print('out'); print('err', file=sys.stderr)")))
    )
    done = finished(service, handle.job_id)
    assert sorted(Path(done.log_path).read_text().split()) == ["err", "out"]


def test_progress_is_recorded_while_running_and_dropped_after(service: JobService, project: Path) -> None:
    handle = service.start(unkeyed(JobSpec("kernel/build", python("import time; time.sleep(600)"))))
    job_id = handle.job_id
    assert (handle.progress.fraction, handle.progress.message) == (None, None)
    service.report_progress(job_id, fraction=0.25, message="building")
    expected = {"fraction": 0.5, "message": "building"}
    assert service.report_progress(job_id, fraction=0.5).progress.model_dump() == expected
    assert service.status(job_id).progress.model_dump() == expected
    with pytest.raises(ValueError):
        service.report_progress(job_id, fraction=1.5)
    with pytest.raises(ValueError):
        service.report_progress(job_id, message="x" * 501)
    service.cancel(job_id)
    assert service.report_progress(job_id, fraction=0.9).progress.fraction == 0.5
    with pytest.raises(UnknownJob):
        service.report_progress("nonexistent", fraction=0.1)


def test_cancel_kills_a_family_that_ignores_sigterm(service: JobService, project: Path, pids: Pids) -> None:
    marker = project / "pids"
    handle = service.start(unkeyed(JobSpec("collision/sweep", python(FAMILY, str(marker)))))
    child, grandchild = pids.family(marker)
    cancelled = service.cancel(handle.job_id)
    assert (cancelled.status, cancelled.exit_code) == (JobStatus.cancelled, -signal.SIGKILL)
    pids.assert_gone(child, grandchild)
    assert service.cancel(handle.job_id) == cancelled  # idempotent
    assert service.status(handle.job_id).status == JobStatus.cancelled


def test_cancel_of_a_job_that_ended_keeps_its_status(service: JobService) -> None:
    handle = service.start(unkeyed(JobSpec("kernel/build", python("pass"))))
    done = finished(service, handle.job_id)
    assert service.cancel(handle.job_id) == done
    assert done.status == JobStatus.succeeded


def test_a_process_left_behind_by_a_finished_job_is_killed(
    service: JobService, project: Path, pids: Pids
) -> None:
    marker = project / "grandchild"
    handle = service.start(unkeyed(JobSpec("kernel/build", python(LEAVER, str(marker)))))
    assert finished(service, handle.job_id).status == JobStatus.succeeded
    grandchild = int(marker.read_text())
    pids.known.append(grandchild)
    pids.assert_gone(grandchild)


def test_a_group_that_outlives_its_command_is_killed_on_cancel(
    service: JobService, project: Path, pids: Pids
) -> None:
    marker = project / "pids"
    handle = service.start(unkeyed(JobSpec("kernel/build", python(LINGERER, str(marker)))))
    child, grandchild = pids.family(marker)
    service.cancel(handle.job_id)
    pids.assert_gone(child, grandchild)


def test_reap_finishes_ended_jobs_without_being_asked_about_them(service: JobService) -> None:
    handle = service.start(unkeyed(JobSpec("kernel/build", python("pass"))))
    reaped: list[JobHandle] = []
    wait_until(
        lambda: reaped.extend(service.reap()) or reaped,
        STARTUP_SECONDS,
        what="reaped.extend(service.reap()) or reaped",
    )
    assert [(h.job_id, h.status) for h in reaped] == [(handle.job_id, JobStatus.succeeded)]


def test_closing_the_service_cancels_running_jobs(project: Path, pids: Pids) -> None:
    marker = project / "pids"
    with JobService(project, grace_seconds=0.2) as service:
        handle = service.start(unkeyed(JobSpec("kernel/build", python(FAMILY, str(marker)))))
        child, grandchild = pids.family(marker)
    pids.assert_gone(child, grandchild)
    assert JobService(project).status(handle.job_id).status == JobStatus.cancelled


def test_closing_stops_every_job_even_when_one_row_is_lost(project: Path, pids: Pids) -> None:
    service = JobService(project, grace_seconds=0.2)
    markers = [project / "first", project / "second"]
    handles = [service.start(unkeyed(JobSpec("kernel/build", python(FAMILY, str(m))))) for m in markers]
    family = [pids.family(marker) for marker in markers]
    database = sqlite3.connect(project / ".benchhand" / "state.sqlite")
    with database:
        database.execute("DELETE FROM jobs WHERE job_id = ?", (handles[0].job_id,))
    database.close()
    with pytest.raises(ExceptionGroup) as raised:
        service.close()
    [refused] = raised.value.exceptions
    assert isinstance(refused, RowRefused) and refused.rule is RowRule.no_row
    pids.assert_gone(*family[0], *family[1])  # the lost row spared neither job
    assert [service.status(h.job_id).status for h in handles] == [JobStatus.cancelled] * 2  # kept in memory
    assert rows(project)[handles[1].job_id]["status"] == "cancelled"


def test_closing_names_the_jobs_whose_final_write_the_journal_has_not_taken(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-008: a writer that holds the database through a job's final write and the close leaves that outcome
    unwritten. The close says so, naming the job, and closing again writes it."""
    monkeypatch.setattr(
        service_module, "JobJournal", partial(JobJournal, settings=JobSettings(writer_wait_ms=50))
    )
    service = JobService(project, grace_seconds=0.2)
    handle = service.start(unkeyed(JobSpec("kernel/build", python("import time; time.sleep(600)"))))
    with closing(sqlite3.connect(project / ".benchhand" / "state.sqlite")) as writer:
        writer.execute("BEGIN IMMEDIATE")
        assert service.cancel(handle.job_id).status is JobStatus.cancelled
        with pytest.raises(ExceptionGroup) as raised:
            service.close()
        writer.execute("COMMIT")
    [unwritten] = raised.value.exceptions
    assert isinstance(unwritten, OutcomesUnwritten) and unwritten.job_ids == (handle.job_id,)
    assert rows(project)[handle.job_id]["status"] == "running"
    service.close()
    assert rows(project)[handle.job_id]["status"] == "cancelled"


def test_closing_names_a_job_whose_final_write_turned_the_journal_off(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-007: a read-only database at an owned job's final write turns the journal off, so the outcome lives in
    memory only. The close says so, naming the job, and its row stays as it was."""
    service = JobService(project, grace_seconds=0.2)
    handle = service.start(unkeyed(JobSpec("kernel/build", python("import time; time.sleep(600)"))))
    monkeypatch.setattr(journal_module, "_write", read_only_write)
    with pytest.raises(ExceptionGroup) as raised:
        service.close()
    [unwritten] = raised.value.exceptions
    assert isinstance(unwritten, OutcomesUnwritten) and unwritten.job_ids == (handle.job_id,)
    assert service.status(handle.job_id).status is JobStatus.cancelled  # kept in memory
    assert rows(project)[handle.job_id]["status"] == "running"


def test_closing_names_a_queued_final_write_that_turning_the_journal_off_dropped(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-007: a final write queued behind a writer, then dropped when the close's flush finds the database
    read-only, is named by the close too."""
    monkeypatch.setattr(
        service_module, "JobJournal", partial(JobJournal, settings=JobSettings(writer_wait_ms=50))
    )
    service = JobService(project, grace_seconds=0.2)
    handle = service.start(unkeyed(JobSpec("kernel/build", python("import time; time.sleep(600)"))))
    with closing(sqlite3.connect(project / ".benchhand" / "state.sqlite")) as writer:
        writer.execute("BEGIN IMMEDIATE")
        assert service.cancel(handle.job_id).status is JobStatus.cancelled  # its final write is queued
        writer.execute("COMMIT")
    monkeypatch.setattr(journal_module, "_write", read_only_write)
    with pytest.raises(ExceptionGroup) as raised:
        service.close()
    [unwritten] = raised.value.exceptions
    assert isinstance(unwritten, OutcomesUnwritten) and unwritten.job_ids == (handle.job_id,)
    assert rows(project)[handle.job_id]["status"] == "running"


def test_list_jobs_and_unknown_ids(service: JobService) -> None:
    first = service.start(unkeyed(JobSpec("kernel/build", python("pass"))))
    second = service.start(unkeyed(JobSpec("kernel/build", python("pass"))))
    assert {h.job_id for h in service.list_jobs()} == {first.job_id, second.job_id}
    with pytest.raises(UnknownJob):
        service.status("nonexistent")


def test_concurrent_starts_get_distinct_rows(service: JobService, project: Path) -> None:
    handles: list[JobHandle] = []

    def start() -> None:
        handles.append(service.start(unkeyed(JobSpec("kernel/build", python("pass")))))

    threads = [threading.Thread(target=start) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len({h.job_id for h in handles}) == 6
    assert set(rows(project)) == {h.job_id for h in handles}


def test_a_program_that_cannot_start_ends_its_row_failed(service: JobService, project: Path) -> None:
    """FR-050: the row is committed before the spawn, so a spawn that fails marks it failed with
    jobs.launch_failed, and nothing runs."""
    with pytest.raises(FileNotFoundError):
        service.start(unkeyed(JobSpec("kernel/build", ["benchhand-no-such-program"])))
    [row] = rows(project).values()
    assert (row["status"], row["process"], row["error"]) == ("failed", None, service_module.LAUNCH_FAILED)
    assert row["finishedAt"] is not None
    assert [h.status for h in service.list_jobs()] == [JobStatus.failed]


def _refused_start(
    root: Path, monkeypatch: pytest.MonkeyPatch, result_path: Path | None = None
) -> ContractRefusal:
    """Start a job in a service of `root` and return the refusal, checking that no worker was spawned and
    no row was committed."""
    spawned: list[object] = []
    monkeypatch.setattr(process_module, "SupervisedProcess", lambda *args, **kwargs: spawned.append(args))
    root.mkdir(parents=True)
    with JobService(root, grace_seconds=0.5) as jobs:
        with pytest.raises(ContractRefusal) as refused:
            jobs.start(
                unkeyed(JobSpec("version/seal", python("pass"), result_path=result_path), "version.seal")
            )
        assert jobs.list_jobs() == []
        journaled = jobs.start_report.journal_available
    assert spawned == []
    assert not journaled or rows(root) == {}
    assert not (root / ".benchhand" / "logs" / "jobs").exists()
    return refused.value


@pytest.mark.parametrize("name", ["project\nwith-a-newline", "p" * 200 + "/" + "q" * 200 + "/" + "r" * 100])
def test_a_log_path_the_handle_refuses_starts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    refusal = _refused_start(tmp_path / name, monkeypatch)
    assert {violation.pointer for violation in refusal.violations} == {"/logPath", "/resultPath"}
    assert name.split("/")[0] not in str(refusal) and name.split("/")[0] not in refusal.json()


def test_a_result_path_the_handle_refuses_starts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refusal = _refused_start(tmp_path / "project", monkeypatch, result_path=tmp_path / "result\n.json")
    assert [(violation.pointer, violation.message) for violation in refusal.violations] == [
        ("/resultPath", "pattern")
    ]
    assert "result\n.json" not in str(refusal)


def test_a_kept_result_path_over_the_bound_starts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project whose log path just fits the 512 characters but whose kept <jobId>.result.json doesn't is refused
    at the start, before its row is committed or its worker spawned, even with a short output path."""
    jobs_folder = len("/.benchhand/logs/jobs/") + service_module.JOB_ID_LENGTH
    padding = 512 - len(".log") - jobs_folder - len(str(tmp_path.resolve())) - 1
    folders = (padding - 1) // 201
    name = ("p" * 200 + "/") * folders + "q" * (padding - 201 * folders)
    root = tmp_path / name
    assert len(str(root.resolve())) + jobs_folder + len(".log") == 512
    refusal = _refused_start(root, monkeypatch, result_path=tmp_path / "out.json")
    assert [violation.pointer for violation in refusal.violations] == ["/resultPath"]


def test_a_job_needs_a_valid_kind_and_a_command(service: JobService, project: Path) -> None:
    with pytest.raises(ValueError, match="kind"):
        service.start(unkeyed(JobSpec("Render", python("pass"))))
    with pytest.raises(ValueError):
        service.start(unkeyed(JobSpec("kernel/build", [])))
    assert rows(project) == {}


def test_a_job_it_does_not_own_cannot_be_cancelled_while_its_owner_runs(
    service: JobService, project: Path
) -> None:
    handle = service.start(unkeyed(JobSpec("kernel/build", python("import time; time.sleep(600)"))))
    other = JobService(project)
    with pytest.raises(JobError, match="owned by process"):
        other.cancel(handle.job_id)
    assert other.status(handle.job_id).status is JobStatus.running


def test_progress_after_the_command_exited_is_dropped_even_if_nobody_reaped_it(
    service: JobService, project: Path
) -> None:
    handle = service.start(unkeyed(JobSpec("kernel/build", python("pass"))))
    supervisor = rows(project)[handle.job_id]["process"]["pid"]
    wait_until(lambda: not running(supervisor), STARTUP_SECONDS, what="not running(supervisor)")
    after = service.report_progress(handle.job_id, fraction=0.9)
    assert (after.status, after.progress.fraction) == (JobStatus.succeeded, None)


def test_a_directory_is_no_result(service: JobService, project: Path) -> None:
    target = project / "out"
    target.mkdir()
    handle = service.start(
        unkeyed(JobSpec("version/seal", python("pass"), result_path=target), "version.seal")
    )
    assert finished(service, handle.job_id).result_path is None
    with pytest.raises(JobNotSucceeded):
        service.result(handle.job_id)


def test_a_result_over_the_fixed_cap_is_refused_before_it_is_read(service: JobService) -> None:
    """FR-055: a result file over 8 MiB, the fixed cap that replaced jobs.result_max_bytes, is refused by name; one
    of exactly the cap is returned. A worker output over the cap fails its job at the reap, so the read meets one
    only when the file grew after it."""
    assert RESULT_MAX_BYTES == 8 * 1024 * 1024
    code = "import os, sys; open(os.environ['BENCHHAND_JOB_RESULT'], 'wb').truncate(int(sys.argv[1]))"
    at_cap = service.start(unkeyed(JobSpec("kernel/build", python(code, str(RESULT_MAX_BYTES)))))
    over = service.start(unkeyed(JobSpec("kernel/build", python(code, str(RESULT_MAX_BYTES + 1)))))

    assert finished(service, at_cap.job_id).status is JobStatus.succeeded
    assert service.result(at_cap.job_id).stat().st_size == RESULT_MAX_BYTES
    assert finished(service, over.job_id).status is JobStatus.failed
    os.truncate(service.result(at_cap.job_id), RESULT_MAX_BYTES + 1)
    with pytest.raises(JobResultTooLarge, match=f"over {RESULT_MAX_BYTES} bytes") as refused:
        service.result(at_cap.job_id)
    assert refused.value.code == "jobs.result_too_large"


def test_the_result_read_returns_a_result_of_exactly_the_cap(service: JobService) -> None:
    code = f"import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'wb').write(b'x' * {RESULT_MAX_BYTES})"
    handle = service.start(unkeyed(JobSpec("kernel/build", python(code))))
    assert finished(service, handle.job_id).status is JobStatus.succeeded
    assert service.read_result(handle.job_id) == b"x" * RESULT_MAX_BYTES


def test_an_oversized_result_is_refused_before_its_content_is_read(
    service: JobService, monkeypatch: pytest.MonkeyPatch
) -> None:
    code = "import os, sys; open(os.environ['BENCHHAND_JOB_RESULT'], 'wb').truncate(int(sys.argv[1]))"
    handle = service.start(unkeyed(JobSpec("kernel/build", python(code, str(RESULT_MAX_BYTES)))))
    assert finished(service, handle.job_id).status is JobStatus.succeeded
    os.truncate(service.result(handle.job_id), RESULT_MAX_BYTES + 1)  # grown after the reap
    reads: list[int] = []
    real_open = open

    def spying_open(path: Any, mode: str, **options: Any) -> Any:
        stream = real_open(path, mode, **options)
        read = stream.read
        stream.read = lambda size=-1: reads.append(size) or read(size)  # type: ignore[method-assign]
        return stream

    monkeypatch.setattr(service_module, "open", spying_open, raising=False)
    with pytest.raises(JobResultTooLarge) as refused:
        service.read_result(handle.job_id)
    assert refused.value.code == "jobs.result_too_large"
    assert reads == []


def test_the_result_read_is_bounded_even_when_the_file_grew_after_the_size_check(
    service: JobService, monkeypatch: pytest.MonkeyPatch
) -> None:
    code = "import os, sys; open(os.environ['BENCHHAND_JOB_RESULT'], 'wb').truncate(int(sys.argv[1]))"
    handle = service.start(unkeyed(JobSpec("kernel/build", python(code, str(RESULT_MAX_BYTES)))))
    assert finished(service, handle.job_id).status is JobStatus.succeeded
    os.truncate(service.result(handle.job_id), RESULT_MAX_BYTES + 1)  # grown after the reap
    real_fstat = os.fstat

    def zero_size(fd: int) -> os.stat_result:
        info = list(real_fstat(fd))
        info[6] = 0  # st_size
        return os.stat_result(info)

    monkeypatch.setattr(service_module.os, "fstat", zero_size)
    with pytest.raises(JobResultTooLarge):
        service.read_result(handle.job_id)


def test_a_result_replaced_by_a_fifo_is_refused_without_blocking(
    service: JobService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #228 review r2: the read opens non-blocking and refuses a path that isn't a regular file (FR-051), so a
    FIFO with no writer, swapped in after the handle saw a regular file, doesn't hang it."""
    code = "import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write('{}')"
    handle = service.start(unkeyed(JobSpec("kernel/build", python(code))))
    done = finished(service, handle.job_id)
    assert done.status is JobStatus.succeeded
    delivered = service._delivered_result

    def swapped(job_id: str) -> Path:
        path = delivered(job_id)  # the handle saw a regular file here
        path.unlink()
        os.mkfifo(path)
        return path

    monkeypatch.setattr(service, "_delivered_result", swapped)
    with pytest.raises(JobNotSucceeded, match="isn't a regular file"):
        service.read_result(handle.job_id)


def test_a_result_replaced_by_a_directory_is_refused_and_its_descriptor_closed(
    service: JobService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #228 r2 delta check: a directory swapped in after the handle check is refused as not a regular file, and
    the descriptor the read opened is closed."""
    code = "import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write('{}')"
    handle = service.start(unkeyed(JobSpec("kernel/build", python(code))))
    assert finished(service, handle.job_id).status is JobStatus.succeeded
    delivered = service._delivered_result

    def swapped(job_id: str) -> Path:
        path = delivered(job_id)
        path.unlink()
        path.mkdir()
        return path

    monkeypatch.setattr(service, "_delivered_result", swapped)
    opened: list[int] = []
    real_os_open = os.open

    def recording_open(path: Any, flags: int, *args: Any) -> int:
        fd = real_os_open(path, flags, *args)
        opened.append(fd)
        return fd

    # Scoped to the call: `os.open` is process-wide, so it must be restored before tmp_path's cleanup opens
    # directories with `dir_fd=`, which a recorder taking no keywords refuses.
    with monkeypatch.context() as patched:
        patched.setattr(service_module.os, "open", recording_open)
        with pytest.raises(JobNotSucceeded, match="isn't a regular file"):
            service.read_result(handle.job_id)
    [fd] = opened
    with pytest.raises(OSError):
        os.fstat(fd)


def test_a_job_id_that_is_a_path_names_no_job(service: JobService, project: Path) -> None:
    (project / ".benchhand" / "secret.json").write_text("{}")
    with pytest.raises(UnknownJob):
        service.status("../secret")
    with pytest.raises(UnknownJob):
        service.cancel("../secret")


# -- the job log and the result file hold the worker's text as written (FR-055; owner item 62) ----------------

CREDENTIAL_SHAPED = "Bearer abc.def.ghi\napi_key=sk-live-0123456789abcdef\npassword: hunter2"  # gitleaks:allow (a seeded fake credential the job must keep verbatim)


def test_a_log_over_the_bound_keeps_its_leading_text_then_one_truncation_line(project: Path) -> None:
    bound = 1000
    code = "import sys; sys.stdout.write('line of worker output\\n' * 500)"
    with JobService(project, grace_seconds=0.5, log_max_bytes=bound) as service:
        done = finished(service, service.start(unkeyed(JobSpec("kernel/build", python(code)))).job_id)
    log = Path(done.log_path).read_bytes()
    notice = f"benchhand: log truncated at {bound} bytes\n".encode()
    expected_head = (b"line of worker output\n" * 500)[:bound]
    assert log == expected_head + b"\n" + notice  # the cut falls inside a line
    assert len(log) <= bound + 1 + len(notice)
    assert log.count(b"truncated") == 1


def test_a_log_is_bounded_while_the_job_still_runs(project: Path) -> None:
    bound = 1000
    marker = project / "written"
    code = (
        "import pathlib, sys, time\n"
        "sys.stdout.write('line of worker output\\n' * 500)\n"
        "sys.stdout.write('x' * (200 * 1024))\n"  # well past the bound and one pipe buffer
        "sys.stdout.flush()\n"
        f"pathlib.Path({str(marker)!r}).touch()\n"
        "time.sleep(600)\n"
    )
    notice = f"benchhand: log truncated at {bound} bytes\n".encode()
    expected = (b"line of worker output\n" * 500)[:bound] + b"\n" + notice
    with JobService(project, grace_seconds=0.5, log_max_bytes=bound) as service:
        handle = service.start(unkeyed(JobSpec("kernel/build", python(code))))
        log = Path(handle.log_path)
        wait_until(
            marker.exists, 120, what="marker.exists"
        )  # the worker has written everything and is still alive
        wait_until(lambda: log.read_bytes().endswith(notice), 60, what="log.read_bytes().endswith(notice)")
        assert service.status(handle.job_id).status is JobStatus.running
        assert log.read_bytes() == expected
        assert log.read_bytes().count(b"truncated") == 1
        service.cancel(handle.job_id)


def test_a_job_that_writes_past_the_bound_still_succeeds(project: Path) -> None:
    code = "import sys; sys.stdout.write('a' * (300 * 1024)); sys.stderr.write('b' * (300 * 1024))"
    with JobService(project, grace_seconds=0.5, log_max_bytes=100) as service:
        done = finished(service, service.start(unkeyed(JobSpec("kernel/build", python(code)))).job_id)
    assert done.status is JobStatus.succeeded
    assert done.exit_code == 0
    assert len(Path(done.log_path).read_bytes()) <= 100 + 1 + len(b"benchhand: log truncated at 100 bytes\n")


@pytest.mark.parametrize("bad", [0, -1, True, 1.5, "10", None])
def test_a_log_bound_below_the_contract_minimum_is_refused_before_any_io(project: Path, bad: Any) -> None:
    before = sorted(project.rglob("*"))
    with pytest.raises(ValueError, match="log_max_bytes"):
        JobService(project, log_max_bytes=bad)
    assert sorted(project.rglob("*")) == before


def test_a_log_within_the_bound_is_left_as_written(project: Path) -> None:
    with JobService(project, grace_seconds=0.5, log_max_bytes=1000) as service:
        done = finished(
            service, service.start(unkeyed(JobSpec("kernel/build", python("print('x' * 999)")))).job_id
        )
    assert Path(done.log_path).read_text() == "x" * 999 + "\n"  # exactly 1000 bytes: not over


def test_the_default_log_bound_is_the_contracts_16_mib(project: Path) -> None:
    code = "import sys; sys.stdout.write('a' * (16 * 1024 * 1024 + 5))"
    with JobService(project, grace_seconds=0.5) as service:
        done = finished(service, service.start(unkeyed(JobSpec("kernel/build", python(code)))).job_id)
    log = Path(done.log_path).read_bytes()
    assert log.startswith(b"a" * 16 * 1024 * 1024 + b"\nbenchhand: log truncated at 16777216 bytes\n")
    assert len(log) == 16 * 1024 * 1024 + 1 + len(b"benchhand: log truncated at 16777216 bytes\n")


def test_a_log_keeps_a_credential_shaped_string_byte_for_byte(service: JobService) -> None:
    code = f"import sys; sys.stdout.write({CREDENTIAL_SHAPED!r} + '\\n')"
    done = finished(service, service.start(unkeyed(JobSpec("kernel/build", python(code)))).job_id)
    assert Path(done.log_path).read_text() == CREDENTIAL_SHAPED + "\n"


def test_a_result_keeps_a_credential_shaped_string_byte_for_byte(service: JobService) -> None:
    body = '{"note": "Bearer abc.def.ghi", "api_key": "sk-live-0123456789abcdef"}'  # gitleaks:allow (a seeded fake credential)
    code = f"import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write({body!r})"
    job_id = service.start(unkeyed(JobSpec("kernel/build", python(code)))).job_id
    finished(service, job_id)
    assert service.read_result(job_id) == body.encode()
    mode = service.result(job_id).stat().st_mode & 0o777
    assert (
        mode == 0o666 & ~_current_umask()
    )  # the file has the mode its writer's umask gave: the host sets none


def _current_umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


def test_the_job_package_never_reaches_the_storage_log_writer() -> None:
    package = Path(service_module.__file__).parent
    for source in package.glob("*.py"):
        assert "StorageLog" not in source.read_text(), source.name
        assert "storage.log" not in source.read_text(), source.name


# -- the journal row of each job (bhn-5qa: FR-001 to FR-006, FR-050, SC-001) ---------------------------------


def test_a_run_of_jobs_writes_no_run_folder_and_one_row_per_job(service: JobService, project: Path) -> None:
    """SC-001, for jobs started while the journal is available."""
    assert service.start_report.journal_available
    handles = [service.start(unkeyed(JobSpec("kernel/build", python(f"print({n})")))) for n in range(3)]
    handles.append(service.start(unkeyed(JobSpec("kernel/build", python("import time; time.sleep(600)")))))
    for handle in handles[:3]:
        finished(service, handle.job_id)
    service.cancel(handles[3].job_id)
    assert not (project / ".benchhand" / "runs").exists()
    database = sqlite3.connect(project / ".benchhand" / "state.sqlite")
    try:
        ids = [job_id for (job_id,) in database.execute("SELECT job_id FROM jobs")]
    finally:
        database.close()
    assert sorted(ids) == sorted(h.job_id for h in handles)


def test_the_start_row_is_committed_whole_by_the_time_start_returns(
    service: JobService, project: Path, pids: Pids
) -> None:
    """FR-003 to FR-006: the committed row, field by field, when `start` returns."""
    marker = project / "pids"
    arguments = {"kind": "kernel/build", "arguments": {"version": "LMP-0003"}, "idempotency_key": "build:1"}
    recovery = ReRunCall(tool="version.seal", arguments={"version": "LMP-0003"})
    start = JobStart(
        "jobs.start",
        arguments,
        JobSpec("kernel/build", python(FAMILY, str(marker))),
        recovery,
        finaliser=EMPTY_RESULT,
    )
    handle = service.start(start)
    row = rows(project)[handle.job_id]
    pids.family(marker)
    supervisor = row["process"]["pid"]
    assert row == {
        "jobId": handle.job_id,
        "tool": "jobs.start",
        "kind": "kernel/build",
        "arguments": arguments,
        "idempotencyKey": "build:1",
        "inputsDigest": arguments_digest(arguments, "idempotency_key"),
        "status": "running",
        "host": socket.gethostname(),
        "owner": {"pid": os.getpid(), "identity": process_identity(os.getpid())},
        "process": {"pid": supervisor, "identity": process_identity(supervisor)},
        "logPath": str(project.resolve() / ".benchhand" / "logs" / "jobs" / f"{handle.job_id}.log"),
        "resultPath": None,
        "resultSha256": None,
        "recoveryAction": {"tool": "version.seal", "arguments": {"version": "LMP-0003"}},
        "exitCode": None,
        "error": None,
        "createdAt": handle.created_at,
        "startedAt": handle.started_at,
        "finishedAt": None,
    }
    assert handle.started_at is not None
    assert (handle.idempotency_key, handle.inputs_digest) == ("build:1", row["inputsDigest"])


def test_a_start_without_a_recovery_action_journals_null(service: JobService, project: Path) -> None:
    handle = service.start(unkeyed(JobSpec("kernel/build", python("pass"))))
    row = rows(project)[handle.job_id]
    assert (row["recoveryAction"], row["idempotencyKey"], row["arguments"]) == (None, None, {})


def test_the_row_is_committed_queued_before_the_worker_is_spawned(
    service: JobService, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-050: the spawn sees the committed `queued` row, read by another connection."""
    seen: list[dict[str, Any]] = []
    real = process_module.SupervisedProcess

    def spawn_after_reading(*args: Any, **kwargs: Any) -> SupervisedProcess:
        [row] = rows(project).values()
        seen.append(row)
        return real(*args, **kwargs)

    monkeypatch.setattr(process_module, "SupervisedProcess", spawn_after_reading)
    handle = service.start(unkeyed(JobSpec("kernel/build", python("pass"))))
    [row] = seen
    assert (row["jobId"], row["status"], row["process"], row["startedAt"]) == (
        handle.job_id,
        "queued",
        None,
        None,
    )
    assert row["owner"]["pid"] == os.getpid()


def test_the_final_row_adds_the_outcome(service: JobService, project: Path) -> None:
    """The final row adds status, exit code, error and finish time, and the kept result's path and sha256
    (test_job_reap_finalise.py), while the handle still names the worker's result file."""
    code = "import os, sys; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write('{}'); sys.exit(0)"
    succeeded = finished(service, service.start(unkeyed(JobSpec("kernel/build", python(code)))).job_id)
    failed = finished(
        service, service.start(unkeyed(JobSpec("kernel/build", python("raise SystemExit(3)")))).job_id
    )
    journaled = rows(project)
    for handle in (succeeded, failed):
        row = journaled[handle.job_id]
        ended = (row["status"], row["exitCode"], row["error"], row["finishedAt"])
        assert ended == (handle.status.value, handle.exit_code, handle.error, handle.finished_at)
        kept = project.resolve() / ".benchhand" / "logs" / "jobs" / f"{handle.job_id}.result.json"
        assert (row["resultPath"], row["resultSha256"] is not None) == (str(kept), True)
    assert journaled[failed.job_id]["error"] == "the job exited with status 3"
    assert succeeded.result_path == str(
        project.resolve() / ".benchhand" / "logs" / "jobs" / f"{succeeded.job_id}.output.json"
    )


def test_the_row_holds_the_log_path_and_no_log_content(service: JobService, project: Path) -> None:
    """FR-006."""
    done = finished(
        service, service.start(unkeyed(JobSpec("kernel/build", python("print('worker-said-this')")))).job_id
    )
    assert Path(done.log_path).read_text() == "worker-said-this\n"
    database = sqlite3.connect(project / ".benchhand" / "state.sqlite")
    try:
        [(entry,)] = database.execute("SELECT entry FROM jobs").fetchall()
    finally:
        database.close()
    assert json.loads(entry)["logPath"] == done.log_path
    assert "worker-said-this" not in entry


def test_the_inputs_digest_is_the_arguments_digest_without_the_key(
    service: JobService, project: Path
) -> None:
    """Lead decision 004-Q5: the value spec 011 puts in the audit's arguments_sha256 (middleware.digest)."""
    keyed = {"idempotency_key": "sweep-2026-01", "version": "LMP-0003", "nested": {"idempotency_key": "kept"}}
    other_key = {**keyed, "idempotency_key": "sweep-2026-02"}
    first = service.start(
        JobStart("jobs.start", keyed, JobSpec("kernel/build", python("pass")), finaliser=EMPTY_RESULT)
    )
    second = service.start(
        JobStart("jobs.start", other_key, JobSpec("kernel/build", python("pass")), finaliser=EMPTY_RESULT)
    )
    journaled = rows(project)
    expected = canonical_sha256({"version": "LMP-0003", "nested": {"idempotency_key": "kept"}})
    assert journaled[first.job_id]["inputsDigest"] == expected == arguments_digest(keyed, "idempotency_key")
    assert journaled[second.job_id]["inputsDigest"] == expected
    assert journaled[first.job_id]["arguments"] == keyed  # the key stays in the arguments


def test_a_leftover_run_folder_is_named_in_the_start_report_and_left_untouched(project: Path) -> None:
    """Lead decision 004-Q1, research R17."""
    runs = project / ".benchhand" / "runs"
    runs.mkdir(parents=True)
    (runs / "3f9c1a7b02de.json").write_text('{"jobId": "3f9c1a7b02de"}')
    (runs / "3f9c1a7b02de.log").write_text("old output")
    before = {path: path.read_bytes() for path in runs.iterdir()}
    with JobService(project, grace_seconds=0.5) as service:
        report = service.start_report
        finished(service, service.start(unkeyed(JobSpec("kernel/build", python("pass")))).job_id)
        with pytest.raises(UnknownJob):
            service.status("3f9c1a7b02de")  # never read
    assert report.legacy_run_folder == LegacyRunFolder(runs.resolve())
    assert "delete .benchhand/runs/" in report.legacy_run_folder.action  # pyright: ignore[reportOptionalMemberAccess]
    assert {path: path.read_bytes() for path in runs.iterdir()} == before
    with JobService(project) as clean_project_service:
        assert (
            clean_project_service.start_report.legacy_run_folder is not None
        )  # named at every start it exists
    shutil.rmtree(runs)
    with JobService(project) as cleaned:
        assert cleaned.start_report.legacy_run_folder is None


def test_a_log_file_has_the_default_mode(service: JobService) -> None:
    """Lead ruling 2026-12-08: job files use default modes (ADR-0026), not 0600."""
    done = finished(service, service.start(unkeyed(JobSpec("kernel/build", python("print(1)")))).job_id)
    assert Path(done.log_path).stat().st_mode & 0o777 == 0o666 & ~_current_umask()
