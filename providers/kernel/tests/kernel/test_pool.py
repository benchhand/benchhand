# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The per-part worker pool (spec 016, FR-011, FR-018, FR-019, FR-066 to FR-068; research R8; bead bhn-kiv76).

The six cases of the prototype's ``test_runner_parallel.py`` are ported by name, and the analyze cases of FR-066 to
FR-068 follow. Each runs real workers through ``benchhand_kernel.pool`` with the suite's own kernel
(``task kernel-test -- cadquery|build123d``), and a worker writes its part's STEP file through the kernel's adapter.

Two names keep their prototype wording and mean what the spec now says. ``test_default_is_half_the_cpus...`` holds
the lead's ruling: the default is 4, capped by the CPU count and the parts, no longer half the CPUs. And
``test_a_worker_that_dies_fails_only_the_parts_it_did_not_finish`` holds FR-068: after a crash the part that was
running fails with ``kernel.worker_died``, and its queued siblings run on a replacement worker."""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from benchhand_kernel import adapters
from benchhand_kernel.pool import PartJob, PartOutcome, Pool, PoolCancelled, worker_count
from repo_support import CHECKOUT
from wait_support import poll, wait_until
from worker_groups import append_to, recorded, recording_popen

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
HERE = Path(__file__).resolve().parent
WAIT_SUPPORT = CHECKOUT / "tools" / "pytest_env"
"""The folder of ``wait_support``, which the parts' models import: the pool puts it on each worker's path."""
IMPORTS = {"cadquery": "import cadquery as cq\n", "build123d": "from build123d import Box\n"}
SHAPES = {
    "cadquery": "cq.Workplane('XY').box({size}, {size} + 1, {size} + 2)",
    "build123d": "Box({size}, {size} + 1, {size} + 2)",
}
SYNC = (
    "import os\n"
    "from wait_support import wait_until\n"
    "open(MARKS + '/tmp-' + PN, 'w').write(str(os.getpid()))\n"
    "os.replace(MARKS + '/tmp-' + PN, MARKS + '/' + PN)\n"
    "wait_until(lambda: len([n for n in os.listdir(MARKS) if not n.startswith('tmp-')]) >= 2, 30,"
    " what='the other part to start')"
)
# HOLD parks its worker for good, on purpose: the test ends the worker (a kill, a cancel, the provider's death), and
# what it ends is the behaviour under test. The helper ignores SIGTERM so only the group kill reaches it.
HOLD = (
    "import os, subprocess, sys, time\n"
    "helper = subprocess.Popen([sys.executable, '-c',\n"
    "    'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(300)'])\n"
    "open(MARKS + '/tmp-' + PN, 'w').write(f'{os.getpid()} {helper.pid}')\n"
    "os.replace(MARKS + '/tmp-' + PN, MARKS + '/' + PN)\n"
    "time.sleep(300)"
)
CRASH = "import os\nos._exit(3)"
BROKEN = "raise ValueError('no good')"


def _model(
    folder: Path, statements: str = "", size: int = 10, marks: Path | None = None, pn: str = ""
) -> Path:
    """A ``model.py`` whose ``build`` runs ``statements`` first. ``MARKS`` and ``PN`` name the folder a test reads
    its pids from and the part."""
    lines = [f"MARKS = {str(marks)!r}", f"PN = {pn!r}"] if marks is not None else []
    body = "".join(f"    {line}\n" for line in [*lines, *statements.splitlines()])
    source = (
        f"{IMPORTS[SUITE]}\nPARAMS = {{}}\n\n\ndef build(params):\n{body}"
        f"    return {SHAPES[SUITE].format(size=size)}\n"
    )
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "model.py"
    path.write_text(source, encoding="utf-8")
    return path


def _jobs(
    root: Path, models: dict[str, str], *, marks: Path | None = None, sizes: dict[str, int] | None = None
) -> list[PartJob]:
    jobs = []
    for pn, statements in models.items():
        path = _model(root / "models" / pn, statements, (sizes or {}).get(pn, 10), marks, pn)
        step = root / "out" / "parts" / pn / f"{pn}.step"
        jobs.append(PartJob(pn, {"kernel": SUITE, "model": str(path), "step": str(step)}))
    return jobs


def _run(
    root: Path,
    jobs: Sequence[PartJob],
    workers: int | None,
    on_done: Callable[[PartOutcome], None] | None = None,
) -> list[PartOutcome]:
    out = root / "out"
    out.mkdir(parents=True, exist_ok=True)
    return Pool(
        out, "pool_work:build_part", workers=workers, sys_path=[HERE, WAIT_SUPPORT], on_done=on_done
    ).run(jobs)


def _step(root: Path, pn: str) -> bytes:
    """The STEP bytes with the FILE_NAME header's wall-clock timestamp masked (K4a fixes it)."""
    data = (root / "out" / "parts" / pn / f"{pn}.step").read_bytes()
    data = re.sub(rb"(FILE_NAME\('[^']*',')[^']*'", rb"\1<time>'", data)
    # OCCT's writer names an unnamed product "Open CASCADE STEP translator 7.9 <n>" from a process-wide counter.
    # K4a writes every product name itself (FR-022), so this test, which exports without one, masks the counter.
    return re.sub(rb"(Open CASCADE STEP translator [0-9.]+ )[0-9]+", rb"\1<n>", data)


def _state(pid: int) -> str | None:
    """The process state letter of ``pid``, ``Z`` for a zombie, or None once it is gone: from ``/proc`` where the
    host has it (Linux), else from ``ps`` (macOS). A host with neither can't tell a zombie apart, and says ``R``."""
    if Path("/proc/self/stat").exists():
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            return None  # it went between the signal and the read
    try:
        found = subprocess.run(  # noqa: S603 - the host's own ps, with a pid
            ["ps", "-o", "stat=", "-p", str(pid)],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except FileNotFoundError:
        return "R"
    return found.stdout.strip()[:1] or None


def _alive(pid: int) -> bool:
    """Whether ``pid`` still runs: a signal reaches it and it isn't a zombie waiting for its parent."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return _state(pid) not in (None, "Z")


def _wait_gone(pids: Sequence[int], seconds: float = 20.0) -> list[int]:
    """The pids of ``pids`` still running once they are all gone or ``seconds`` pass: empty when they all went."""
    poll(lambda: not any(_alive(pid) for pid in pids), seconds)
    return [pid for pid in pids if _alive(pid)]


def _marks(marks: Path, count: int, seconds: float = 120.0) -> list[list[int]]:
    def written() -> list[Path]:
        return [path for path in marks.iterdir() if not path.name.startswith("tmp-")]

    wait_until(lambda: len(written()) >= count, seconds, what="the workers to start")
    return [[int(each) for each in path.read_text().split()] for path in sorted(written())]


def _kill_leftovers(pids: Sequence[int]) -> None:
    """SIGKILL each pid, and each pid's group when it leads one (a worker's guard does). One that is gone, or isn't
    ours to signal, is skipped."""
    for pid in pids:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pid, signal.SIGKILL)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)


@pytest.mark.parametrize(
    ("cpus", "parts", "want"),
    [(16, 20, 4), (16, 3, 3), (8, 20, 4), (4, 20, 4), (2, 20, 2), (1, 20, 1), (16, 1, 1), (64, 5000, 4)],
)
def test_default_is_half_the_cpus_capped_by_parts_and_four(cpus: int, parts: int, want: int) -> None:
    assert worker_count(parts, None, cpus) == want == min(4, cpus, parts)


@pytest.mark.parametrize(
    ("granted", "parts", "cpus", "want"),
    [(1, 5, 16, 1), (3, 5, 16, 3), (12, 5, 16, 5), (12, 20, 8, 8), (64, 20, 64, 20)],
)
def test_the_granted_workers_are_capped_by_the_parts_and_the_cpu_count(
    granted: int, parts: int, cpus: int, want: int
) -> None:
    assert worker_count(parts, granted, cpus) == want


LATER_DONE = "later-done"
WAIT_FOR_LATER = (
    "import os\n"
    "from wait_support import wait_until\n"
    "wait_until(lambda: os.path.exists(MARKS + '/later-done'), 60, what='the later parts to finish')"
)


@pytest.mark.usefixtures("two_slots")
def test_results_follow_request_order_not_completion_order(tmp_path: Path) -> None:
    """The first part holds its worker on a mark the pool's ``on_done`` publishes once both later parts are done, so
    it finishes last by construction, not by a delay. The results still come back first-requested first."""
    marks = tmp_path / "marks"
    marks.mkdir()
    models = {"TST-0001": WAIT_FOR_LATER, "TST-0002": "", "TST-0003": ""}
    finished: list[str] = []

    def on_done(outcome: PartOutcome) -> None:
        finished.append(outcome.pn)  # one thread at a time appends or reads: a list's append is atomic
        if len([pn for pn in finished if pn != "TST-0001"]) == 2:
            (marks / LATER_DONE).touch()

    outcomes = _run(tmp_path, _jobs(tmp_path, models, marks=marks), 3, on_done)

    assert [each.pn for each in outcomes] == ["TST-0001", "TST-0002", "TST-0003"]
    assert all(each.ok for each in outcomes), [each.error for each in outcomes]
    assert finished[-1] == "TST-0001"  # the first part is requested first and completed last
    reversed_jobs = list(reversed(_jobs(tmp_path, models, marks=marks)))
    assert [each.pn for each in _run(tmp_path, reversed_jobs, 3)] == ["TST-0003", "TST-0002", "TST-0001"]


def test_a_failing_part_fails_alone_with_the_serial_error(tmp_path: Path) -> None:
    models = {"TST-0001": "", "TST-0002": BROKEN, "TST-0003": "", "TST-0004": ""}
    jobs = _jobs(tmp_path, models)

    serial, pooled = _run(tmp_path, jobs, 1), _run(tmp_path, jobs, 3)

    for outcomes in (serial, pooled):
        assert [(each.pn, each.ok) for each in outcomes] == [
            ("TST-0001", True),
            ("TST-0002", False),
            ("TST-0003", True),
            ("TST-0004", True),
        ]
    assert pooled[1].error == serial[1].error
    failure = pooled[1].error
    assert failure is not None
    assert (failure.code, failure.type, failure.message, failure.where) == (
        None,
        "ValueError",
        "no good",
        "model.py:7 in build",
    )


def test_one_job_and_several_give_the_same_results_and_step_bytes(tmp_path: Path) -> None:
    models = {"TST-0001": "", "TST-0002": BROKEN, "TST-0003": "", "TST-0004": "", "TST-0005": ""}
    sizes = {"TST-0001": 10, "TST-0003": 20, "TST-0004": 30, "TST-0005": 40}
    jobs = _jobs(tmp_path, models, sizes=sizes)

    serial = _run(tmp_path, jobs, 1)
    serial_steps = {each.pn: _step(tmp_path, each.pn) for each in serial if each.ok}
    for pn in serial_steps:
        (tmp_path / "out" / "parts" / pn / f"{pn}.step").unlink()
    pooled = _run(tmp_path, jobs, 4)

    def stable(outcomes: list[PartOutcome]) -> list[tuple[object, ...]]:
        return [(each.pn, each.ok, each.value, each.error) for each in outcomes]

    assert stable(pooled) == stable(serial)
    assert sorted(serial_steps) == ["TST-0001", "TST-0003", "TST-0004", "TST-0005"]
    for pn, data in serial_steps.items():
        assert _step(tmp_path, pn) == data


@pytest.mark.usefixtures("two_slots")
def test_parts_build_at_the_same_time_in_different_workers(tmp_path: Path) -> None:
    marks = tmp_path / "marks"
    marks.mkdir()

    outcomes = _run(tmp_path, _jobs(tmp_path, {"TST-0001": SYNC, "TST-0002": SYNC}, marks=marks), 2)

    assert [each.ok for each in outcomes] == [True, True]
    pids = {each.pid for each in outcomes}
    assert len(pids) == 2
    assert os.getpid() not in pids


def test_a_worker_that_dies_fails_only_the_parts_it_did_not_finish(tmp_path: Path) -> None:
    models = {"TST-0001": "", "TST-0002": CRASH, "TST-0003": ""}

    outcomes = _run(tmp_path, _jobs(tmp_path, models), 1)

    assert [(each.pn, each.ok) for each in outcomes] == [
        ("TST-0001", True),
        ("TST-0002", False),
        ("TST-0003", True),
    ]
    assert outcomes[1].pid == outcomes[0].pid  # the first worker took the second part and died with it
    assert outcomes[2].pid not in (outcomes[0].pid, outcomes[1].pid)  # the third part ran on a replacement


def test_a_worker_that_dies_with_queued_siblings_fails_only_its_part_with_kernel_worker_died(
    tmp_path: Path,
) -> None:
    models = {f"TST-000{n}": CRASH if n == 2 else "" for n in range(1, 6)}

    outcomes = _run(tmp_path, _jobs(tmp_path, models), 2)

    assert [(each.pn, each.ok) for each in outcomes] == [(f"TST-000{n}", n != 2) for n in range(1, 6)]
    failure = outcomes[1].error
    assert failure is not None
    assert (failure.code, failure.type) == ("kernel.worker_died", "WorkerDied")
    assert failure.message.startswith("the worker running TST-0002 died: ")
    assert all(each.error is None for each in outcomes if each.pn != "TST-0002")
    assert not (tmp_path / "out" / "scratch").exists()


@pytest.mark.usefixtures("two_slots")
def test_two_parts_writing_the_same_scratch_name_do_not_collide_and_no_scratch_reaches_the_reply(
    tmp_path: Path,
) -> None:
    marks = tmp_path / "marks"
    marks.mkdir()
    write = SYNC + "\nopen('notes.txt', 'w').write(PN)\nassert open('notes.txt').read() == PN"
    models = {"TST-0001": write, "TST-0002": write}

    outcomes = _run(tmp_path, _jobs(tmp_path, models, marks=marks), 2)

    assert [(each.pn, each.ok) for each in outcomes] == [("TST-0001", True), ("TST-0002", True)]
    assert [each.value["cwd"] for each in outcomes] == [
        str(tmp_path / "out" / "scratch" / "TST-0001"),
        str(tmp_path / "out" / "scratch" / "TST-0002"),
    ]
    assert sorted(
        path.relative_to(tmp_path / "out").as_posix() for path in (tmp_path / "out").rglob("*")
    ) == [
        "parts",
        "parts/TST-0001",
        "parts/TST-0001/TST-0001.step",
        "parts/TST-0002",
        "parts/TST-0002/TST-0002.step",
    ]


def test_a_model_that_writes_a_relative_path_writes_it_under_its_own_scratch_folder(tmp_path: Path) -> None:
    seen = "import os\nopen('relative.txt', 'w').write('x')\nassert os.listdir('.') == ['relative.txt'], os.listdir('.')"

    [outcome] = _run(tmp_path, _jobs(tmp_path, {"TST-0001": seen}), 1)

    assert outcome.ok, outcome.error
    assert outcome.value["cwd"] == str(tmp_path / "out" / "scratch" / "TST-0001")
    assert not list((tmp_path / "out").rglob("relative.txt"))


def test_a_part_after_one_that_changed_cwd_and_report_state_runs_clean(tmp_path: Path) -> None:
    dirty = (
        "import io, os, sys, types\n"
        "report = types.ModuleType('benchhand_sdk.report')\n"
        "report.VALUES = {}\n"
        "report.reset = lambda: report.VALUES.clear()\n"
        "sys.modules['benchhand_sdk.report'] = report\n"
        "report.VALUES['volume'] = 1000.0\n"
        "os.chdir('/')\n"
        "os.dup2(os.open(os.devnull, os.O_WRONLY), 1)\n"
        "sys.stdout = io.StringIO()"
    )
    clean = (
        "import os, sys\n"
        "report = sys.modules['benchhand_sdk.report']\n"
        "assert report.VALUES == {}, report.VALUES\n"
        "assert os.getcwd() == os.path.join(os.path.dirname(os.getcwd()), PN), os.getcwd()\n"
        "assert sys.stdout is sys.__stdout__\n"
        "print('hello from', PN)"
    )
    marks = tmp_path / "marks"
    marks.mkdir()

    first, second = _run(tmp_path, _jobs(tmp_path, {"TST-0001": dirty, "TST-0002": clean}, marks=marks), 1)

    assert (first.ok, second.ok) == (True, True), (first.error, second.error)
    assert first.pid == second.pid
    assert second.output == "hello from TST-0002\n"
    assert second.value["cwd"] == str(tmp_path / "out" / "scratch" / "TST-0002")


def test_a_worker_whose_reset_fails_is_discarded(tmp_path: Path) -> None:
    broken = (
        "import sys, types\n"
        "report = types.ModuleType('benchhand_sdk.report')\n"
        "def reset():\n"
        "    raise RuntimeError('state is stuck')\n"
        "report.reset = reset\n"
        "sys.modules['benchhand_sdk.report'] = report"
    )
    fresh = "import sys\nassert 'benchhand_sdk.report' not in sys.modules"
    _assert_discarded(tmp_path, broken, fresh)


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_a_part_after_one_that_closed_a_standard_stream_prints(tmp_path: Path, stream: str) -> None:
    closes = f"import sys\nsys.{stream}.close()"
    prints = f"import sys\nprint('hello from', PN, file=sys.{stream})"

    _first, second = _assert_discarded(tmp_path, closes, prints)

    assert second.output == "hello from TST-0002\n"


def test_a_worker_whose_output_drain_does_not_finish_is_discarded(tmp_path: Path) -> None:
    # The sleep is the fixture: a helper that keeps the worker's output pipe open long after the part is done, which
    # the drain must give up on. Nothing waits on it.
    holds = "import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])"

    _assert_discarded(tmp_path, holds, "")


def _assert_discarded(tmp_path: Path, first_part: str, second_part: str) -> tuple[PartOutcome, PartOutcome]:
    """Run ``first_part`` then ``second_part`` on one worker slot: both pass, and the second runs on a replacement
    because the first worker's reset failed."""
    marks = tmp_path / "marks"
    marks.mkdir()

    first, second = _run(
        tmp_path, _jobs(tmp_path, {"TST-0001": first_part, "TST-0002": second_part}, marks=marks), 1
    )

    assert (first.ok, second.ok) == (True, True), (first.error, second.error)
    assert first.pid is not None and second.pid is not None
    assert first.pid != second.pid
    assert _wait_gone([first.pid], 5.0) == []
    return first, second


def test_a_parts_output_is_kept_bounded_with_each_line_cut(tmp_path: Path) -> None:
    noisy = "import sys\nprint('x' * 10000)\nfor n in range(100000):\n    print('line', n)\nprint('to stderr', file=sys.stderr)"

    [outcome] = _run(tmp_path, _jobs(tmp_path, {"TST-0001": noisy}), 1)

    lines = outcome.output.splitlines()
    assert outcome.ok, outcome.error
    assert lines[0] == "x" * 4096
    assert lines[1] == "line 0"
    assert len(outcome.output.encode()) <= 64 * 1024
    assert "to stderr" not in outcome.output


def test_a_parts_output_stays_under_both_caps_in_utf_8_with_invalid_bytes_and_a_cut_character(
    tmp_path: Path,
) -> None:
    noisy = (
        "import sys\n"
        "out = sys.stdout.buffer\n"
        "out.write(('x' + 'é' * 3000 + '\\n').encode())\n"
        "for n in range(100):\n"
        "    out.write(b'\\xff' * 4000 + b'\\n')\n"
        "out.flush()"
    )

    [outcome] = _run(tmp_path, _jobs(tmp_path, {"TST-0001": noisy}), 1)

    assert outcome.ok, outcome.error
    lines = outcome.output.splitlines()
    assert lines[0] == "x" + "é" * 2047  # 4095 bytes: the character the cap cuts is dropped whole
    assert lines[1] == "\ufffd" * 1365  # 4095 bytes of replacement characters, each three
    assert all(len(line.encode()) <= 4096 for line in lines)
    assert len(outcome.output.encode()) <= 64 * 1024
    assert len(outcome.output.encode()) > 60 * 1024


def _slots(parts: int, granted: int = 2) -> int:
    """The workers a pool of ``granted`` workers really gets for ``parts`` parts on this host: two where it has
    two CPUs for this process, one under a one-CPU pin. A lifecycle test holds this many parts, not a fixed two."""
    return worker_count(parts, granted)


def _provider(tmp_path: Path, slots: int) -> tuple[subprocess.Popen[bytes], Path, Path]:
    """A provider (``pool_provider.py``) running ``slots`` parts that hold their worker, the folder their pids
    appear in once they have started, and the file where the provider notes each worker group it starts. Waiting for
    them is the caller's, inside its cleanup."""
    marks = tmp_path / "marks"
    marks.mkdir()
    jobs = _jobs(tmp_path, {f"TST-000{n}": HOLD for n in range(1, slots + 1)}, marks=marks)
    spec = tmp_path / "spec.json"
    spec.write_text(
        json.dumps(
            {
                "out": str(tmp_path / "out"),
                "workers": slots,
                "here": str(HERE),
                "groups": str(tmp_path / "groups"),
                "jobs": [{"pn": job.pn, "request": dict(job.request)} for job in jobs],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "out").mkdir()
    process = subprocess.Popen(  # noqa: S603 - this suite's own interpreter and stand-in provider
        [sys.executable, str(HERE / "pool_provider.py"), str(spec)],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return process, marks, tmp_path / "groups"


def _started(marks: Path) -> list[int]:
    """Every pid the parts that have started so far wrote: each part's worker and its helper. A mark that can't be
    read is skipped, so reading them never keeps a caller's cleanup from running."""
    pids: list[int] = []
    for path in marks.iterdir():
        if path.name.startswith("tmp-"):
            continue
        with contextlib.suppress(OSError, ValueError):
            pids.extend(int(pid) for pid in path.read_text().split())
    return pids


def _end_provider(process: subprocess.Popen[bytes], groups: Path, marks: Path) -> None:
    """The fallback after a lifecycle test, for when the pool's own teardown failed: first stop the provider, so it
    takes no further part, then SIGKILL every worker group it started, as it noted them (``worker_groups``) whether
    or not their parts ever wrote a mark, then any pid the marks name. Each step runs whatever the one before did."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    process.kill()
    process.wait()
    _kill_leftovers(recorded(groups))
    _kill_leftovers(_started(marks))


def test_killing_the_runners_group_takes_the_server_and_every_worker(tmp_path: Path) -> None:
    slots = _slots(2)
    process, marks, groups = _provider(tmp_path, slots)
    try:
        _marks(marks, slots)
        seen = _started(marks)
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        assert _wait_gone([*seen, *recorded(groups)]) == []
    finally:
        _end_provider(process, groups, marks)


def test_provider_death_ends_every_worker_through_the_pipe(tmp_path: Path) -> None:
    slots = _slots(2)
    process, marks, groups = _provider(tmp_path, slots)
    try:
        _marks(marks, slots)
        seen = _started(marks)
        assert all(_alive(pid) for pid in seen)
        os.kill(process.pid, signal.SIGKILL)  # the provider alone: its workers lead groups of their own
        process.wait()
        assert _wait_gone([*seen, *recorded(groups)]) == []
    finally:
        _end_provider(process, groups, marks)


def test_cancel_ends_every_worker_group_and_a_lingering_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slots = _slots(3)
    marks = tmp_path / "marks"
    marks.mkdir()
    out = tmp_path / "out"
    out.mkdir()
    groups = tmp_path / "groups"
    monkeypatch.setattr(subprocess, "Popen", recording_popen(append_to(groups)))
    jobs = _jobs(tmp_path, {"TST-0001": HOLD, "TST-0002": HOLD, "TST-0003": HOLD}, marks=marks)
    pool = Pool(out, "pool_work:build_part", workers=slots, sys_path=[HERE])
    raised: list[BaseException] = []

    def run() -> None:
        try:
            pool.run(jobs)
        except BaseException as error:  # noqa: BLE001 - the test reads what the run raised
            raised.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    try:
        _marks(marks, slots)
        seen = _started(marks)
        assert all(_alive(pid) for pid in seen)
        pool.cancel()
        thread.join(60)  # a hang guard, not a speed check
        assert not thread.is_alive()
        assert [type(each) for each in raised] == [PoolCancelled]
        assert _wait_gone([*seen, *recorded(groups)]) == []
        assert not (out / "scratch").exists()
    finally:
        # The fallback, for when the pool's own teardown failed. Cancel first and wait for ``run``, so it takes no
        # queued part while the groups are killed; then kill each group it started, marks or none.
        pool.cancel()
        thread.join(60)
        _kill_leftovers(recorded(groups))
        _kill_leftovers(_started(marks))
