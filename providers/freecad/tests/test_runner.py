# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runner's result rules on their own (spec 015, FR-028, FR-029, FR-067, FR-068; research R11).

The prototype's runner cases, ported (``reference/skills/cad-motion/tests/test_freecad_assembly.py``): the two
orderings where a job ends between the runner's reads use a job whose ``poll()`` writes the result and reports the
exit, as the prototype's did, because a real process can't be made to hit that window every time. The interrupted
write runs ``job_main`` in a child process that is killed in the middle of writing its result.

The exit's cleanup (``end_jobs``) runs real jobs, whose watchdogs a loaded runner may not reap at once: the tests
make that happen every time by keeping ``SIGKILL`` from their groups, and kill the groups themselves afterwards.
"""

from __future__ import annotations

import errno
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import IO, Any, cast

import pytest
from benchhand_cad_app_freecad import job_main, runner
from benchhand_cad_app_freecad.runner import (
    RESULT_MAX_BYTES,
    ResultRead,
    ValidResult,
    await_result,
    hook_result,
    job_environment,
    job_folders,
    read_result,
)
from benchhand_contracts.models.provider.protocol_schema import HookParamsBase, HookResultBase
from benchhand_provider import Context, ExternalMissing, Provider, RequestCancelled, framing
from benchhand_provider.context import Request
from clock_support import SteppedClock
from freecad_stand_in import make_environment
from wait_support import wait_until

RUN = "race-run"
VALID: dict[str, Any] = {
    "run_id": RUN,
    "status": "ok",
    "result": {"coverage": {"status": "pass"}, "artifacts": []},
}


def never_cancelled(_seconds: float) -> bool:
    return False


class ExitsAfterFirstRead:
    """A job that writes its complete result and exits between the runner's first read and its first poll: the
    ordering a fast FreeCAD job hits under load."""

    def __init__(self, write: Callable[[], object]) -> None:
        self.write = write
        self.returncode: int | None = None

    def poll(self) -> int | None:
        if self.returncode is None:
            self.write()
            self.returncode = 0
        return self.returncode


def run_with_exit_after_first_read(folder: Path, before: bytes | None) -> ResultRead:
    """``await_result`` against that job; ``before`` is what the result path holds at the first read."""
    path = folder / "result.json"
    if before is not None:
        path.write_bytes(before)
    job = ExitsAfterFirstRead(lambda: path.write_text(json.dumps(VALID)))
    return await_result(job, lambda: read_result(path, folder, RUN), never_cancelled)


def test_result_written_at_exit_is_read_again(tmp_path: Path) -> None:
    found = run_with_exit_after_first_read(tmp_path.resolve(), None)
    assert isinstance(found, ValidResult)
    assert found.result.model_dump(mode="json", exclude_none=True) == VALID


def test_partial_result_is_read_again_after_exit(tmp_path: Path) -> None:
    found = run_with_exit_after_first_read(tmp_path.resolve(), b'{"run_id": "race-')
    assert isinstance(found, ValidResult)
    assert found.result.model_dump(mode="json", exclude_none=True) == VALID


def test_a_result_still_invalid_after_exit_is_refused_with_the_reason(tmp_path: Path) -> None:
    folder = tmp_path.resolve()
    path = folder / "result.json"
    job = ExitsAfterFirstRead(lambda: path.write_text('{"run_id": "race-'))
    assert await_result(job, lambda: read_result(path, folder, RUN), never_cancelled) == (
        "the result isn't complete JSON"
    )


@pytest.mark.parametrize(
    ("written", "problem"),
    [
        ({**VALID, "run_id": "old"}, "the result is another run's (old), not this run's (race-run)"),
        ({**VALID, "status": "failed"}, "the result breaks provider/freecad-job"),
        ({"run_id": RUN, "status": "ok"}, "the result breaks provider/freecad-job"),
        ({**VALID, "elapsed_ms": 12}, "the result breaks provider/freecad-job"),
    ],
)
def test_read_result_refuses_a_stale_or_invalid_result(tmp_path: Path, written: Any, problem: str) -> None:
    folder = tmp_path.resolve()
    (folder / "result.json").write_text(json.dumps(written))
    found = read_result(folder / "result.json", folder, RUN)
    assert isinstance(found, str)
    assert found.startswith(problem)


def test_read_result_accepts_a_complete_result_of_this_run(tmp_path: Path) -> None:
    folder = tmp_path.resolve()
    (folder / "result.json").write_text(json.dumps(VALID))
    found = read_result(folder / "result.json", folder, RUN)
    assert isinstance(found, ValidResult)
    assert found.result.run_id == RUN
    assert found.data == json.dumps(VALID).encode()


def test_read_result_refuses_a_link_out_of_the_scratch_folder(tmp_path: Path) -> None:
    folder, outside = (tmp_path / "scratch").resolve(), tmp_path / "outside.json"
    folder.mkdir()
    outside.write_text(json.dumps(VALID))
    (folder / "result.json").symlink_to(outside)
    assert read_result(folder / "result.json", folder, RUN) == "the result is a link, not a regular file"


def test_read_result_refuses_a_result_path_outside_the_scratch_folder(tmp_path: Path) -> None:
    folder = (tmp_path / "scratch").resolve()
    folder.mkdir()
    (tmp_path / "result.json").write_text(json.dumps(VALID))
    found = read_result(tmp_path / "result.json", folder, RUN)
    assert found == f"the result path {tmp_path / 'result.json'} isn't inside the call's scratch folder"


def test_read_result_refuses_a_fifo_without_blocking(tmp_path: Path) -> None:
    folder = tmp_path.resolve()
    os.mkfifo(folder / "result.json")
    assert read_result(folder / "result.json", folder, RUN) == "the result isn't a regular file"


def test_read_result_refuses_a_result_over_the_cap(tmp_path: Path) -> None:
    folder = tmp_path.resolve()
    body = json.dumps(VALID).encode()
    (folder / "result.json").write_bytes(body + b" " * (RESULT_MAX_BYTES + 1 - len(body)))
    assert read_result(folder / "result.json", folder, RUN) == f"the result is over {RESULT_MAX_BYTES} bytes"


INTERRUPTED = textwrap.dedent(
    """
    import os, signal, sys
    from benchhand_cad_app_freecad import job_main
    from benchhand_contracts.models.provider.protocol_schema import HookResultBase

    def stop_mid_write(fd):
        os.kill(os.getpid(), signal.SIGKILL)  # the job ends with its bytes written but not yet renamed

    os.fsync = stop_mid_write
    sys.exit(job_main.main(lambda spec: HookResultBase.model_validate(
        {"coverage": {"status": "pass"}, "artifacts": []})))
    """
)


def test_interrupted_job_leaves_no_partial_result(tmp_path: Path) -> None:
    folder = tmp_path.resolve()
    spec = {
        "run_id": RUN,
        "hook": "cad-app/drawing",
        "params": {"projectRoot": str(folder), "outDir": str(folder / "out"), "input": {}},
        "result_path": str(folder / "result.json"),
    }
    (folder / "spec.json").write_text(json.dumps(spec))
    done = subprocess.run(
        [sys.executable, "-c", INTERRUPTED],
        env={**os.environ, job_main.JOB_SPEC_VARIABLE: str(folder / "spec.json")},
        capture_output=True,
        timeout=60,
        check=False,
    )

    assert done.returncode == -9, done.stderr
    assert not (folder / "result.json").exists()
    assert [
        path.name for path in folder.iterdir() if path.name.startswith(".result.")
    ] != []  # it was mid-write


def test_job_main_writes_the_bodys_result_for_the_specs_run(tmp_path: Path) -> None:
    folder = tmp_path.resolve()
    spec = {
        "run_id": RUN,
        "hook": "cad-app/drawing",
        "params": {"projectRoot": str(folder), "outDir": str(folder / "out"), "input": {}},
        "result_path": str(folder / "result.json"),
    }
    (folder / "spec.json").write_text(json.dumps(spec))
    status = job_main.main(
        lambda _spec: job_main.HookResultBase.model_validate(
            {"coverage": {"status": "pass"}, "artifacts": []}
        ),
        {job_main.JOB_SPEC_VARIABLE: str(folder / "spec.json")},
    )
    assert status == 0
    assert json.loads((folder / "result.json").read_text()) == VALID
    assert sorted(path.name for path in folder.iterdir()) == ["result.json", "spec.json"]


def test_job_main_without_a_spec_writes_nothing_and_exits_non_zero(tmp_path: Path) -> None:
    assert job_main.main(lambda _spec: pytest.fail("the body ran"), {}) == job_main.EXIT_NO_SPEC


def test_job_environment_drops_every_python_and_freecad_variable_of_the_provider(tmp_path: Path) -> None:
    """FR-067: the provider's own environment, as spec 010 gave it, less ``PYTHON*`` and ``FREECAD*``, then the
    job's own values."""
    environment = make_environment(tmp_path / "env")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    folders = job_folders(scratch, environment)
    provider = {
        "PATH": "/usr/bin",
        "HOME": "/home/ada",
        "BENCHHAND_ENV_KEY": "k",
        "PYTHONPATH": "/server/site",
        "PYTHONHOME": "/server",
        "PYTHONSTARTUP": "/server/startup.py",
        "FREECADCMD": "/opt/freecad/bin/freecadcmd",
        "FREECAD_USER_HOME": "/home/ada/.FreeCAD",
        "FREECAD_USER_DATA": "/home/ada/.local/share/FreeCAD",
    }

    assert job_environment(provider, folders, scratch / "spec.json", environment) == {
        "PATH": "/usr/bin",
        "HOME": "/home/ada",
        "BENCHHAND_ENV_KEY": "k",
        "PYTHONPATH": str(environment / "site"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "FREECAD_USER_HOME": str(scratch / "user"),
        "FREECAD_USER_DATA": str(scratch / "data"),
        "FREECAD_USER_TEMP": str(scratch / "temp"),
        "TMPDIR": str(scratch / "temp"),
        "BENCHHAND_FREECAD_JOB_SPEC": str(scratch / "spec.json"),
        "QT_QPA_PLATFORM": "offscreen",
    }


def test_job_folders_of_a_built_environment_copy_the_user_template_and_link_mod(tmp_path: Path) -> None:
    """FR-069: in a built ``freecad`` environment the job's user folder starts from ``user/`` and its data folder's
    ``Mod`` is ``Mod/``; the environment itself isn't written."""
    environment = make_environment(tmp_path / "env")
    (environment / "user" / "user.cfg").write_text("<FCParameters/>\n")
    (environment / "Mod" / "SheetMetal").mkdir(parents=True)
    before = sorted(path.relative_to(environment).as_posix() for path in environment.rglob("*"))
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    folders = job_folders(scratch, environment)

    assert (folders["FREECAD_USER_HOME"] / "user.cfg").read_text() == "<FCParameters/>\n"
    assert (folders["FREECAD_USER_DATA"] / "Mod").resolve() == (environment / "Mod").resolve()
    assert sorted(path.relative_to(environment).as_posix() for path in environment.rglob("*")) == before


@pytest.mark.parametrize("missing", ["site", "user", "Mod"])
def test_a_folder_that_is_not_a_built_environment_runs_no_job(tmp_path: Path, missing: str) -> None:
    """Fail closed: a folder without ``site/``, ``user/`` or ``Mod/`` isn't a selected environment."""
    environment = make_environment(tmp_path / "env")
    shutil.rmtree(environment / missing)
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    with pytest.raises(ValueError, match=f"no {missing}/ folder"):
        job_folders(scratch, environment)


SLEEPS = [sys.executable, "-c", "import time; time.sleep(60)"]
"""A job that runs until its group is ended."""


def params_in(folder: Path) -> HookParamsBase:
    return HookParamsBase.model_validate(
        {"projectRoot": str(folder), "outDir": str(folder / "out"), "input": {}}
    )


@pytest.fixture(autouse=True)
def _no_cleanup_thread_outlives_its_test() -> Iterator[None]:
    """``end_jobs`` leaves its cleanup thread running when a stalled removal outlasts the deadline. That thread looks up
    the runner's ``time`` and ``remove_scratch`` when it resumes, so one left running into a later test would call that
    test's replacements and add its own calls to the later test's record. Each test waits for its threads to end."""
    yield
    wait_until(
        lambda: not any(each.name == "freecad-job-cleanup" for each in threading.enumerate()),
        30,
        what="the exit's cleanup thread to end",
    )


@pytest.fixture
def scratch_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The provider's temp folder, where the runner makes each call's scratch folder."""
    folder = tmp_path / "tmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def environment(tmp_path: Path) -> Path:
    """The selected environment the jobs of these tests run under."""
    return make_environment(tmp_path / "selected")


@pytest.mark.parametrize("starting", [False, True], ids=["idle", "a start in progress"])
def test_end_jobs_signals_four_jobs_before_the_first_reap_though_no_watchdog_is_reaped(
    scratch_in: Path,
    environment: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    starting: bool,
) -> None:
    """Four running jobs whose watchdogs aren't reaped in time, while another call's start holds the lock or not:
    every group is signalled before the first reap, and the wait for the lock, the reaps and the removals share one
    deadline, so the exit cleanup ends within the host's exit timer (spec 010 FR-022). Each scratch folder is removed
    or named on stderr: under load the removals may not fit what is left of the deadline, which the test below proves
    with a controlled clock."""
    events: list[tuple[str, int]] = []
    deadlines: list[float] = []
    kill, reap = runner._kill_group, runner._Job.reap
    monkeypatch.setattr(runner, "_kill_group", lambda pid: events.append(("signal", pid)))
    clock, real_time = (
        SteppedClock(),
        runner.time,
    )  # a reap that waits moves the clock: one never satisfied ends at its deadline
    monkeypatch.setattr(runner, "time", clock)

    def reaps(job: runner._Job, deadline: float) -> None:
        events.append(("reap", job._process.pid))
        deadlines.append(deadline)
        reap(job, deadline)

    monkeypatch.setattr(runner._Job, "reap", reaps)
    jobs = runner._Jobs()
    started = [jobs.start("cad-app/drawing", SLEEPS, params_in(scratch_in), environment)[1] for _ in range(4)]
    release = threading.Event()
    if starting:
        held = threading.Event()
        threading.Thread(target=_hold, args=(jobs, held, release), daemon=True).start()
        held.wait()
    began = clock.now
    try:
        jobs.end_all()
        ended = list(events)  # what the exit did, before the cleanup below signals what is left
    finally:
        monkeypatch.setattr(runner, "time", real_time)
        release.set()
        for job in started:
            kill(job._process.pid)
            job.stop()

    assert (
        deadlines == [began + runner.EXIT_SECONDS - runner.REMOVE_SECONDS] * 4
    )  # one deadline for all four reaps
    kinds = [kind for kind, _ in ended]
    assert "reap" in kinds and "signal" not in kinds[kinds.index("reap") :]
    signalled = sorted(pid for kind, pid in ended if kind == "signal")
    assert signalled == sorted(job._process.pid for job in started)
    named = capsys.readouterr().err
    assert all(not job.folder.exists() or str(job.folder) in named for job in started)


class _Ending:
    """A running job for ``_Jobs.end_all`` that records its calls and, reaped, uses up the reaps' time."""

    def __init__(self, folder: Path, events: list[tuple[str, str]], now: list[float]) -> None:
        self.folder, self._events, self._now = folder, events, now

    def kill(self) -> None:
        self._events.append(("signal", self.folder.name))

    def reap(self, deadline: float) -> None:
        self._events.append(("reap", self.folder.name))
        self._now[0] = deadline


@pytest.mark.parametrize("b_left", [True, False], ids=["b still there", "b removed by its call"])
def test_end_jobs_keeps_the_last_part_of_its_deadline_for_the_removals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], b_left: bool
) -> None:
    """With a controlled clock: every job is signalled, then reaped until the deadline less ``REMOVE_SECONDS``; the
    removals still run after that, and the folder whose turn comes once the deadline has passed is left and named,
    unless its call's finish removed it meanwhile."""
    now, events = [0.0], list[tuple[str, str]]()
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: now[0]))
    if b_left:
        (tmp_path / "b").mkdir()

    joining, left = threading.Event(), runner._left

    def left_for_the_join(deadline: float) -> float:
        """The exit's wait for the cleanup thread is measured before the removal uses up the deadline, not after."""
        remaining = left(deadline)
        if any(each.name == "freecad-job-cleanup" for each in threading.enumerate()):
            joining.set()
        return remaining

    def removes(folder: Path) -> bool:
        events.append(("remove", folder.name))
        assert joining.wait(30), "the exit never waited for the cleanup thread"
        now[0] = runner.EXIT_SECONDS  # this removal uses up the rest of the deadline
        return True

    monkeypatch.setattr(runner, "_left", left_for_the_join)
    monkeypatch.setattr(runner, "remove_scratch", removes)
    jobs = runner._Jobs()
    jobs._running.extend(cast(runner._Job, _Ending(tmp_path / name, events, now)) for name in ("a", "b"))
    jobs.end_all()

    assert events == [("signal", "a"), ("signal", "b"), ("reap", "a"), ("reap", "b"), ("remove", "a")]
    named = f"benchhand-freecad: scratch folders left at exit: {tmp_path / 'b'}\n" if b_left else ""
    assert capsys.readouterr().err == named


def _hold(jobs: runner._Jobs, held: threading.Event, release: threading.Event) -> None:
    with jobs._lock:
        held.set()
        release.wait()


IN_PLACE = textwrap.dedent(
    """
    import json, os, signal, time

    spec = json.load(open(os.environ["BENCHHAND_FREECAD_JOB_SPEC"]))
    document = {{"run_id": spec["run_id"], "status": "ok", "result": {{"coverage": {{"status": "pass"}},
                "artifacts": [], "output": {{"flag": True}}}}}}
    body = json.dumps(document).encode()
    result = open(spec["result_path"], "wb", buffering=0)

    def then(_number, _frame):
        {then}
        os._exit(0)

    signal.signal(signal.SIGTERM, then)
    result.write(body)  # complete and valid: the runner reads it and stops the job
    while True:
        time.sleep(0.05)
    """
)
"""A job that writes its result in place, against FR-028, and goes on writing it when the runner stops it."""
GROWS = f"result.write(b' ' * ({RESULT_MAX_BYTES} + 1 - len(body)))"
CHANGES = (
    "result.seek(0); result.truncate(); "
    "result.write(json.dumps({**document, 'result': {**document['result'], 'output': {'second': True}}}).encode())"
)
RETYPES = "result.seek(0); result.truncate(); result.write(body.replace(b'true', b'1'))"
"""Rewrites ``output.flag`` from ``true`` to ``1``: another valid result that a model comparison takes as equal."""
PADS = "result.write(b' ')"
"""Appends a space: the same JSON document, other bytes."""


def context() -> Context:
    return Context(Request(1, Path("/out"), frozenset(), threading.Event()), lambda _method, _params: None)


@pytest.fixture
def jobs_of(scratch_in: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], Path]:
    """A runner of its own whose jobs run ``python <script>``; the script's path for its source."""
    monkeypatch.setattr(runner, "_JOBS", runner._Jobs())
    monkeypatch.setenv("FREECADCMD", sys.executable)

    def script(source: str) -> Path:
        path = tmp_path / "job.py"
        path.write_text(source)
        return path

    return script


@pytest.mark.parametrize(
    ("then", "problem"),
    [
        (GROWS, f"the result is over {RESULT_MAX_BYTES} bytes"),
        (CHANGES, "the result changed after it was read"),
        (RETYPES, "the result changed after it was read"),
        (PADS, "the result changed after it was read"),
    ],
    ids=["oversized", "changed", "retyped", "padded"],
)
def test_a_result_read_while_the_job_still_writes_it_is_refused(
    jobs_of: Callable[[str], Path], scratch_in: Path, environment: Path, then: str, problem: str
) -> None:
    """The runner reads a complete, valid result while the job writes it in place, and stops the job; the job's
    ``SIGTERM`` handler then pads it past the cap, or rewrites it, even to a result that parses to an equal model.
    The file the job leaves, byte for byte, is the result: one that changed after its read is never PASS (FR-029,
    FR-068)."""
    script = jobs_of(IN_PLACE.format(then=then))

    found = runner.run_job("cad-app/drawing", script, params_in(scratch_in), context(), environment)

    assert found.model_dump(mode="json", exclude_none=True) == {
        "run_id": found.run_id,
        "status": "failed",
        "finding": {
            "code": "freecad.job_result_invalid",
            "severity": "error",
            "message": f"The cad-app/drawing job gave no valid result: {problem}.",
            "subject": "cad-app/drawing",
        },
    }
    assert hook_result(found).coverage.status.value == "unknown"
    assert list(scratch_in.iterdir()) == []


def _call_on_thread(
    script: Path, scratch_in: Path, environment: Path
) -> tuple[threading.Thread, list[object]]:
    """A call of ``run_job`` on a thread of its own, not yet started, and what it gives or raises once it ends."""
    ended: list[object] = []

    def call() -> None:
        try:
            ended.append(
                runner.run_job("cad-app/drawing", script, params_in(scratch_in), context(), environment)
            )
        except RequestCancelled as cancelled:
            ended.append(cancelled)

    return threading.Thread(target=call, daemon=True), ended


def _wait_for_a_running_job(jobs: runner._Jobs) -> None:
    wait_until(lambda: jobs._running, 30, what="the job to start")


def test_a_call_whose_job_the_exit_ends_is_cancelled_not_refused(
    jobs_of: Callable[[str], Path], scratch_in: Path, environment: Path
) -> None:
    """The provider's exit (``end_jobs``) kills a running job that wrote no result: its call raises
    ``RequestCancelled``, so no result claims what the job left in ``outDir`` (FR-047, FR-068)."""
    script = jobs_of("import time\ntime.sleep(60)\n")
    jobs = runner._JOBS
    calling, ended = _call_on_thread(script, scratch_in, environment)
    calling.start()
    _wait_for_a_running_job(jobs)
    jobs.end_all()
    calling.join(30)

    assert [type(each) for each in ended] == [RequestCancelled]
    assert list(scratch_in.iterdir()) == []


def test_a_call_that_reads_the_exits_mark_before_the_exits_kill_returns_is_cancelled(
    jobs_of: Callable[[str], Path], scratch_in: Path, environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The exit marks the job it kills in the same hold of the job's lock as the signal. Its kill here returns only
    once the call has answered, so the call sees its job ended, and reads the mark, before the exit's kill is done:
    it is still cancelled, never ``freecad.job_result_invalid``."""
    script = jobs_of("import time\ntime.sleep(60)\n")
    jobs = runner._JOBS
    calling, ended = _call_on_thread(script, scratch_in, environment)
    kill_running = runner._Job._kill_running

    def answers_first(job: runner._Job, *args: Any, **kwargs: Any) -> bool:
        killed = kill_running(job, *args, **kwargs)
        if threading.current_thread() is not calling:
            calling.join(30)
        return killed

    monkeypatch.setattr(runner._Job, "_kill_running", answers_first)
    calling.start()
    _wait_for_a_running_job(jobs)
    jobs.end_all()
    calling.join(30)

    assert [type(each) for each in ended] == [RequestCancelled]
    assert list(scratch_in.iterdir()) == []


def test_an_exit_after_a_job_failed_keeps_its_failure(
    jobs_of: Callable[[str], Path], scratch_in: Path, environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The provider's exit begins once a call's job has exited without a result and been cleaned up, before the
    call answers: the exit stopped nothing of that job, so the call keeps its ``freecad.job_result_invalid``."""
    script = jobs_of("pass\n")
    jobs = runner._JOBS
    finish = jobs.finish

    def finish_then_exit(job: runner._Job) -> None:
        finish(job)
        jobs.end_all()

    monkeypatch.setattr(jobs, "finish", finish_then_exit)

    found = runner.run_job("cad-app/drawing", script, params_in(scratch_in), context(), environment)

    assert found.model_dump(mode="json", exclude_none=True) == {
        "run_id": found.run_id,
        "status": "failed",
        "finding": {
            "code": "freecad.job_result_invalid",
            "severity": "error",
            "message": "The cad-app/drawing job gave no valid result: the job wrote no result.",
            "subject": "cad-app/drawing",
        },
    }
    assert list(scratch_in.iterdir()) == []


def test_end_jobs_names_the_folders_it_leaves(
    scratch_in: Path, environment: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """When the deadline passes before the removals, the folders stay and one stderr line names them."""
    monkeypatch.setattr(runner, "EXIT_SECONDS", 0.0)
    jobs = runner._Jobs()
    started = [jobs.start("cad-app/drawing", SLEEPS, params_in(scratch_in), environment)[1] for _ in range(2)]
    try:
        jobs.end_all()
    finally:
        for job in started:
            job.stop()

    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert all(str(job.folder) in lines[0] for job in started)


@pytest.mark.parametrize("ending", ["finish", "end_jobs"])
def test_a_read_only_folder_copied_from_the_user_template_goes_with_the_scratch_folder(
    tmp_path: Path, scratch_in: Path, ending: str
) -> None:
    """A read-only folder holding a file in the user template is copied with its mode (FR-069); the scratch folder
    is still removed whole, when the call ends and at the exit (FR-068)."""
    environment = make_environment(tmp_path / "env")
    locked = environment / "user" / "locked"
    locked.mkdir()
    (locked / "user.cfg").write_text("<FCParameters/>\n")
    locked.chmod(0o555)
    jobs = runner._Jobs()
    try:
        _, job = jobs.start("cad-app/drawing", SLEEPS, params_in(scratch_in), environment)
        assert stat.S_IMODE((job.folder / "user" / "locked").stat().st_mode) == 0o555
        if ending == "finish":
            jobs.finish(job)
        else:
            jobs.end_all()
            job.stop()
    finally:
        locked.chmod(0o755)

    assert list(scratch_in.iterdir()) == []


class _Outcome:
    """What a call of ``_Jobs.start`` on a thread of its own gave: its job, or what it raised."""

    def __init__(self, jobs: runner._Jobs, params: HookParamsBase, environment: Path) -> None:
        self.job: runner._Job | None = None
        self.raised: BaseException | None = None
        self._thread = threading.Thread(target=self._start, args=(jobs, params, environment), daemon=True)
        self._thread.start()

    def _start(self, jobs: runner._Jobs, params: HookParamsBase, environment: Path) -> None:
        try:
            self.job = jobs.start("cad-app/drawing", SLEEPS, params, environment)[1]
        except BaseException as error:
            self.raised = error

    def join(self) -> None:
        self._thread.join(30)
        assert not self._thread.is_alive()


def _launches(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Record every job launch, in the folder it runs in."""
    launched: list[Path] = []
    launch = runner._Job.start

    def records(command: list[str], folder: Path, environment: dict[str, str]) -> runner._Job:
        launched.append(folder)
        return launch(command, folder, environment)

    monkeypatch.setattr(runner._Job, "start", staticmethod(records))
    return launched


@pytest.mark.parametrize("released", ["after the exit", "during the exit"])
def test_a_start_still_copying_its_folders_at_the_exit_never_launches_and_removes_its_folder(
    scratch_in: Path,
    environment: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    released: str,
) -> None:
    """A start whose template copy is slow has its folder registered before the copy and checks the exit again
    before the launch: the exit doesn't wait for the copy, the start raises ``RequestCancelled`` without launching,
    and its folder goes. When the copy outlasts the exit's deadline, the exit names the folder."""
    copying, release, copied = threading.Event(), threading.Event(), threading.Event()
    folders = runner.job_folders

    def slow_copy(scratch: Path, selected: Path) -> dict[str, Path]:
        copying.set()
        release.wait(30)
        copied.set()
        return folders(scratch, selected)

    monkeypatch.setattr(runner, "job_folders", slow_copy)
    clock = SteppedClock()  # stopped: the exit's deadline is the same whatever the host's load
    monkeypatch.setattr(runner, "time", clock)
    waits: list[float] = []
    left = runner._left

    def noting(deadline: float) -> float:
        remaining = left(deadline)
        if threading.current_thread().name == "freecad-job-cleanup":
            waits.append(remaining)
        return remaining

    monkeypatch.setattr(runner, "_left", noting)
    launched = _launches(monkeypatch)
    jobs = runner._Jobs()
    outcome = _Outcome(jobs, params_in(scratch_in), environment)
    assert copying.wait(30)
    (folder,) = scratch_in.iterdir()
    if released == "during the exit":
        threading.Thread(target=lambda: _release_once_ended(jobs, release), daemon=True).start()
    jobs.end_all()
    if released == "after the exit":
        assert not copied.is_set()  # the exit didn't wait for the copy
    release.set()
    outcome.join()

    assert isinstance(outcome.raised, runner.RequestCancelled)
    assert launched == []
    assert list(scratch_in.iterdir()) == []
    named = capsys.readouterr().err
    if released == "during the exit":
        assert named == ""
        # the exit waited for the start's own removal for what the one deadline left it, less the probe's share
        assert waits[0] == pytest.approx(runner.EXIT_SECONDS - runner.PROBE_SECONDS)
    else:
        assert named == f"benchhand-freecad: scratch folders left at exit: {folder}\n"


def _release_once_ended(jobs: runner._Jobs, release: threading.Event) -> None:
    wait_until(lambda: jobs._ended, 30, what="the exit to end")
    release.set()


def test_a_launch_that_outlasts_the_exits_wait_for_the_lock_kills_its_own_job(
    scratch_in: Path, environment: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A launch that holds the lock past the exit's wait for it sees the exit once it has launched, and kills its
    job's group at once; the exit names the folder, which the call's finish then removes."""
    launched, release = threading.Event(), threading.Event()
    launch = runner._Job.start

    def slow_launch(command: list[str], folder: Path, environment: dict[str, str]) -> runner._Job:
        job = launch(command, folder, environment)
        launched.set()
        release.wait(30)
        return job

    monkeypatch.setattr(runner._Job, "start", staticmethod(slow_launch))
    jobs = runner._Jobs()
    outcome = _Outcome(jobs, params_in(scratch_in), environment)
    assert launched.wait(30)
    jobs.end_all()
    release.set()
    outcome.join()
    assert outcome.job is not None
    try:
        assert outcome.job._process.wait(10) == -9
    finally:
        jobs.finish(outcome.job)

    assert (
        capsys.readouterr().err == f"benchhand-freecad: scratch folders left at exit: {outcome.job.folder}\n"
    )
    assert list(scratch_in.iterdir()) == []


class _Tries:
    """A job's lock that notes, for each thread, whether its first try found the lock free."""

    def __init__(self, lock: threading.Lock, watched: str) -> None:
        self._lock, self._watched = lock, watched
        self.free: dict[str, bool] = {}
        self.tried = threading.Event()
        """Set once the thread named ``watched`` has tried the lock."""

    def __enter__(self) -> None:
        free = self._lock.acquire(blocking=False)
        name = threading.current_thread().name
        self.free.setdefault(name, free)
        if name == self._watched:
            self.tried.set()
        if not free:
            self._lock.acquire()

    def __exit__(self, kind: object, value: object, trace: object) -> None:
        self._lock.release()


def test_no_reap_frees_the_watchdogs_id_between_the_check_and_the_signal_to_its_group(
    scratch_in: Path, environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``kill`` checks that the watchdog runs and signals its group under the job's lock, and every reap takes that
    lock: a reap on another thread, tried once the watchdog has exited, finds the lock held and waits until the
    signal is sent, so the group's id isn't freed for reuse first."""
    jobs = runner._Jobs()
    _, job = jobs.start("cad-app/drawing", SLEEPS, params_in(scratch_in), environment)
    tries = _Tries(job._reaping, "reaper")
    cast(Any, job)._reaping = tries
    events: list[tuple[str, int | None]] = []

    def signals(leader: int) -> None:
        os.killpg(leader, 9)
        os.waitid(os.P_PID, leader, os.WEXITED | os.WNOWAIT)  # the watchdog has exited and waits to be reaped
        reaper = threading.Thread(
            target=lambda: events.append(("reaped", job.poll())), name="reaper", daemon=True
        )
        reaper.start()
        assert tries.tried.wait(30), "the reap was never tried"
        events.append(("signalled", leader))

    monkeypatch.setattr(runner, "_kill_group", signals)
    try:
        job.kill()
        wait_until(lambda: len(events) >= 2, 30, what="the reap and the signal")
    finally:
        jobs.finish(job)

    assert tries.free["reaper"] is False
    assert events == [("signalled", job._process.pid), ("reaped", -9)]


def test_a_job_that_ends_once_the_exit_has_begun_answers_request_cancelled(
    scratch_in: Path, tmp_path: Path, environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The exit kills a running job; its hook, which then finds no result, raises ``RequestCancelled`` instead of
    answering with ``freecad.job_result_invalid``, and its folder goes."""
    script = tmp_path / "job.py"
    script.write_text("import time\ntime.sleep(60)\n")
    monkeypatch.setenv(runner.FREECADCMD_VARIABLE, sys.executable)
    jobs = runner._Jobs()
    monkeypatch.setattr(runner, "_JOBS", jobs)

    exits: list[float] = []

    def exit_begins(seconds: float) -> bool:
        if not exits:
            exits.append(seconds)
            jobs.end_all()
        return False

    ctx = cast(runner.Context, SimpleNamespace(wait_cancelled=exit_begins, raise_if_cancelled=lambda: None))
    with pytest.raises(runner.RequestCancelled):
        runner.run_job("cad-app/drawing", script, params_in(tmp_path), ctx, environment)

    assert list(scratch_in.iterdir()) == []


def test_the_retry_of_a_removal_never_follows_a_folder_swapped_for_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The removal's retry opens each folder from its parent without following a link: a read-only folder swapped
    for a link to a folder outside the scratch folder, just before the retry reaches it, leaves that folder as it
    was."""
    scratch, outside = tmp_path / "scratch", tmp_path / "outside"
    locked = scratch / "locked"
    locked.mkdir(parents=True)
    (locked / "user.cfg").write_text("<FCParameters/>\n")
    locked.chmod(0o555)
    outside.mkdir()
    outside.chmod(0o500)
    armed = [False]

    def swap() -> None:
        if armed[0]:
            armed[0] = False
            locked.rename(scratch / "moved")
            locked.symlink_to(outside, target_is_directory=True)

    lstat, opens, make_writable = os.lstat, os.open, runner._make_writable

    def lstats(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        found = lstat(path, *args, **kwargs)
        if str(path) == str(locked):
            swap()
        return found

    def opening(path: Any, *args: Any, **kwargs: Any) -> int:
        if path == "locked" and kwargs.get("dir_fd") is not None:
            swap()
        return opens(path, *args, **kwargs)

    def arms(top: Path) -> None:
        armed[0] = True
        make_writable(top)

    monkeypatch.setattr(os, "lstat", lstats)
    monkeypatch.setattr(os, "open", opening)
    monkeypatch.setattr(runner, "_make_writable", arms)
    try:
        assert runner.remove_scratch(scratch) is False
        assert stat.S_IMODE(outside.stat().st_mode) == 0o500
    finally:
        monkeypatch.undo()
        outside.chmod(0o700)
        (scratch / "moved").chmod(0o700)


class _Killed:
    """A running job for ``_Jobs.end_all`` whose kill and reap take no time."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def kill(self) -> None:
        pass

    def reap(self, deadline: float) -> None:
        pass


def test_end_jobs_names_a_folder_whose_removal_outlasts_its_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A removal that runs past the exit's deadline doesn't hold ``end_jobs`` past it: the folder it is removing,
    and the folders after it, are named as left."""
    removing, release, stall_over = threading.Event(), threading.Event(), threading.Event()

    def stalls(folder: Path) -> bool:
        removing.set()
        release.wait(30)
        stall_over.set()
        return True

    monkeypatch.setattr(runner, "remove_scratch", stalls)
    jobs = runner._Jobs()
    jobs._running.extend(cast(runner._Job, _Killed(tmp_path / name)) for name in ("a", "b"))
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    try:
        jobs.end_all()
        assert not stall_over.is_set()  # the exit didn't wait for the stalled removal
    finally:
        release.set()

    assert removing.is_set()
    assert capsys.readouterr().err == (
        f"benchhand-freecad: scratch folders left at exit: {tmp_path / 'a'}, {tmp_path / 'b'}\n"
    )


def test_end_jobs_names_a_folder_its_calls_finish_is_still_removing(
    scratch_in: Path, environment: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A call's finish removes its folder without the lock, with the folder pending: the exit, which no longer holds
    the job as running, waits for that removal while its deadline lasts and names the folder still there then."""
    removing, release, stall_over = threading.Event(), threading.Event(), threading.Event()
    remove = runner.remove_scratch

    def stalls(folder: Path) -> bool:
        removing.set()
        release.wait(30)
        stall_over.set()
        return remove(folder)

    jobs = runner._Jobs()
    _, job = jobs.start("cad-app/drawing", SLEEPS, params_in(scratch_in), environment)
    monkeypatch.setattr(runner, "remove_scratch", stalls)
    finishing = threading.Thread(target=jobs.finish, args=(job,), daemon=True)
    finishing.start()
    assert removing.wait(30)
    jobs.end_all()
    assert not stall_over.is_set()  # the exit didn't wait for the stalled removal
    release.set()
    finishing.join(30)

    assert capsys.readouterr().err == f"benchhand-freecad: scratch folders left at exit: {job.folder}\n"
    assert list(scratch_in.iterdir()) == []


def test_end_jobs_names_a_folder_whose_existence_check_outlasts_its_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The check that a folder is still there is bounded by the exit's deadline too: a lookup that stalls on the
    filesystem, as the removal checks that its folder is gone, doesn't hold ``end_jobs`` past it, and the folder it couldn't confirm
    gone is named as left."""
    probing, release, stall_over = threading.Event(), threading.Event(), threading.Event()
    is_gone = runner._is_gone
    folder = tmp_path / "a"
    folder.mkdir()

    def stalls(path: Path) -> bool:
        if path == folder:
            probing.set()
            release.wait(30)
            stall_over.set()
        return is_gone(path)

    monkeypatch.setattr(runner, "_is_gone", stalls)
    jobs = runner._Jobs()
    jobs._running.append(cast(runner._Job, _Killed(folder)))
    try:
        jobs.end_all()
        assert not stall_over.is_set()  # the exit didn't wait for the stalled probe
    finally:
        release.set()

    assert probing.is_set()
    assert capsys.readouterr().err == f"benchhand-freecad: scratch folders left at exit: {folder}\n"


@pytest.mark.parametrize(
    "failure", [PermissionError(errno.EACCES, "denied"), OSError(errno.EIO, "I/O error")]
)
def test_end_jobs_names_a_folder_whose_lookup_fails_other_than_not_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], failure: OSError
) -> None:
    """A folder is confirmed gone only when its lookup says not found: one that fails with a permission or I/O error
    says nothing about the folder, so ``end_jobs`` names it as left."""
    lstat = os.lstat
    folder = tmp_path / "a"
    folder.mkdir()

    def fails(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if str(path) == str(folder):
            raise failure
        return lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", fails)
    jobs = runner._Jobs()
    jobs._running.append(cast(runner._Job, _Killed(folder)))
    jobs.end_all()

    assert capsys.readouterr().err == f"benchhand-freecad: scratch folders left at exit: {folder}\n"


def test_end_jobs_omits_a_folder_its_calls_finish_removed_but_has_not_yet_settled(
    scratch_in: Path, environment: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A call's finish whose removal is done, but which hasn't yet said so, is parked: the exit waits for it until
    its deadline, sees the folder gone and names nothing."""
    removed, release, parked_over = threading.Event(), threading.Event(), threading.Event()
    remove = runner.remove_scratch

    def parks_after(folder: Path) -> bool:
        gone = remove(folder)
        removed.set()
        release.wait(30)
        parked_over.set()
        return gone

    jobs = runner._Jobs()
    _, job = jobs.start("cad-app/drawing", SLEEPS, params_in(scratch_in), environment)
    monkeypatch.setattr(runner, "remove_scratch", parks_after)
    finishing = threading.Thread(target=jobs.finish, args=(job,), daemon=True)
    finishing.start()
    assert removed.wait(30)
    jobs.end_all()
    assert not parked_over.is_set()  # the exit saw the folder gone without waiting for the finish to settle
    release.set()
    finishing.join(30)

    assert capsys.readouterr().err == ""
    assert list(scratch_in.iterdir()) == []


def test_end_jobs_names_a_folder_a_finished_call_failed_to_remove(
    scratch_in: Path, environment: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A call whose finish couldn't remove its folder leaves it pending, so a later exit names it as left."""
    remove = runner.remove_scratch
    jobs = runner._Jobs()
    _, job = jobs.start("cad-app/drawing", SLEEPS, params_in(scratch_in), environment)
    monkeypatch.setattr(runner, "remove_scratch", lambda folder: False)
    jobs.finish(job)
    jobs.end_all()

    assert capsys.readouterr().err == f"benchhand-freecad: scratch folders left at exit: {job.folder}\n"
    assert remove(job.folder)


PUBLISHES = textwrap.dedent(
    """
    import json, os, signal, time
    from pathlib import Path

    spec = json.load(open(os.environ["BENCHHAND_FREECAD_JOB_SPEC"]))
    stopped = Path(spec["params"]["outDir"]) / "stopped"
    signal.signal(signal.SIGTERM, lambda _number, _frame: stopped.write_text(""))
    document = {"run_id": spec["run_id"], "status": "ok",
                "result": {"coverage": {"status": "pass"}, "artifacts": []}}
    written = Path(spec["result_path"] + ".tmp")
    written.write_text(json.dumps(document))
    written.rename(spec["result_path"])
    while True:
        time.sleep(0.05)
    """
)
"""A job that publishes a valid PASS result, then notes the runner's ``SIGTERM`` in ``outDir`` and runs on."""


def _wire(*messages: dict[str, Any]) -> bytes:
    return b"".join(framing.encode_frame(framing.dumps(message)) for message in messages)


def _responses(data: bytes) -> list[dict[str, Any]]:
    stream, found = io.BytesIO(data), []
    while (body := framing.read_frame(stream, lambda: framing.DEFAULT_MAX_MESSAGE_BYTES)) is not None:
        message = framing.loads_strict(body)
        if "method" not in message:
            found.append(message)
    return found


def _hook_thread(request_id: int) -> threading.Thread:
    (thread,) = [each for each in threading.enumerate() if each.name == f"hook-{request_id}"]
    return thread


def _close_wire(
    provider: Provider, in_write: int, stdin: IO[bytes], stdout: IO[bytes], out_read: IO[bytes]
) -> tuple[bool, bytes]:
    """Tear down a provider served over pipes, whatever the test did: close the input first, so a serving thread
    still reading it ends; stop the writer, bounded; close the output's write end, then read what was written and
    close the read end. Return whether the writer stopped, and the bytes written."""
    os.close(in_write)
    stdin.close()
    writer = provider._writer
    stopped = writer is None or writer.stop(30)
    stdout.close()
    with out_read:
        return stopped, out_read.read()


def test_a_call_whose_valid_result_was_read_before_a_bare_exit_sends_no_reply(
    jobs_of: Callable[[str], Path],
    scratch_in: Path,
    environment: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On the wire: the runner has read a job's valid PASS result when ``exit`` comes without ``shutdown``. The hook
    is parked just after that read and released only once the provider's exit transition is made, and the at-exit
    functions have run, so no timer decides the order. ``end_jobs`` kills the job, and the call then answers; the
    provider writes no reply to it after the exit transition, so the host fails it with ``provider-exited`` (spec 010
    FR-023), and no scratch folder is left."""
    script = jobs_of(PUBLISHES)
    parked, resume = threading.Event(), threading.Event()
    read: list[Any] = []
    await_result = runner.await_result

    def parks_after_read(*args: Any, **kwargs: Any) -> Any:
        found = await_result(*args, **kwargs)
        read.append(found)
        parked.set()
        assert resume.wait(30), "the hook was never released"
        return found

    monkeypatch.setattr(runner, "await_result", parks_after_read)
    (tmp_path / "code").mkdir()
    provider = Provider("freecad-exit", "0", code_roots=[tmp_path / "code"])

    @provider.hook("cad-app", "drawing")
    def drawing(params: HookParamsBase, ctx: Context) -> HookResultBase:
        return hook_result(runner.run_job("cad-app/drawing", script, params, ctx, environment))

    provider.at_exit(runner.end_jobs)
    params = params_in(tmp_path)
    Path(params.out_dir).mkdir()
    host = {"name": "benchhand", "version": "0"}
    capabilities = {"hooks": ["cad-app"], "features": []}
    initialize = {"protocolVersion": 1, "host": host, "capabilities": capabilities, "limits": {}}
    in_read, in_write = os.pipe()
    out_read_fd, out_write = os.pipe()
    out_read = os.fdopen(out_read_fd, "rb")
    stdin, stdout = os.fdopen(in_read, "rb"), os.fdopen(out_write, "wb", buffering=0)
    serving = threading.Thread(target=provider._serve, args=(stdin, stdout), daemon=True)
    serving.start()
    try:
        os.write(
            in_write,
            _wire(
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": initialize},
                {"jsonrpc": "2.0", "method": "initialized"},
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "cad-app/drawing",
                    "params": params.model_dump(mode="json", by_alias=True, exclude_none=True),
                },
            ),
        )
        assert parked.wait(30), "the runner never read the job's result"
        assert [type(each) for each in read] == [ValidResult]
        hook = _hook_thread(2)
        os.write(in_write, _wire({"jsonrpc": "2.0", "method": "exit"}))
        serving.join(30)
        assert not serving.is_alive()
        provider._run_at_exit()
        resume.set()
        hook.join(30)
        assert not hook.is_alive()
    finally:
        resume.set()
        stopped, written = _close_wire(provider, in_write, stdin, stdout, out_read)
    assert stopped, "the provider's writer did not stop"
    responses = _responses(written)

    assert [(each["id"], "result" in each) for each in responses] == [(1, True)]
    assert list(scratch_in.iterdir()) == []


# ---- the watchdog's Python under FreeCAD ---------------------------------------------------------------------------


def freecad_install(root: Path, *pythons: str) -> Path:
    """A FreeCAD install's ``bin`` folder under ``root``: ``freecadcmd`` and the Pythons named, each executable."""
    folder = root / "usr" / "bin"
    folder.mkdir(parents=True)
    for name in ("freecadcmd", *pythons):
        (folder / name).write_text("#!/bin/sh\n")
        (folder / name).chmod(0o755)
    return folder


def test_under_freecad_the_watchdog_runs_under_the_python_freecad_bundles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under FreeCAD, ``sys.executable`` is ``freecadcmd``, which refuses the watchdog's ``-I``."""
    folder = freecad_install(tmp_path, "python")
    monkeypatch.setattr(sys, "executable", str(folder / "freecadcmd"))
    monkeypatch.setattr(sys, "exec_prefix", str(tmp_path / "usr"))

    assert runner.watchdog_python() == str(folder / "python")


def test_a_freecad_with_no_bundled_python_runs_no_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = freecad_install(tmp_path)
    monkeypatch.setattr(sys, "executable", str(folder / "freecadcmd"))
    monkeypatch.setattr(sys, "exec_prefix", str(tmp_path / "usr"))

    with pytest.raises(ExternalMissing, match="no Python to run the job's watchdog"):
        runner.watchdog_python()
