# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The supervisor's two modes: a job inherits the supervisor's environment as it is, whatever it
holds; a provider gets exactly the payload, or nothing starts (spec 010 research R17, A-4)."""

from __future__ import annotations

import json
import os
import select
import signal
import subprocess
import textwrap
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.jobs.process import (
    MALFORMED_RECORD,
    RECORD_BYTES,
    SupervisedProcess,
    read_start,
    supervisor_argv,
)
from benchhand_core.jobs.supervisor import ENVIRONMENT_VARIABLE, PIPES, START_FAILED, SUPERVISOR_SCRIPT
from job_support import STARTUP_SECONDS, python

# Prints its environment's names, one per line, and writes the marker file it was given. macOS's own
# interpreter adds __CF_USER_TEXT_ENCODING to every process it starts, so the printer cannot see whether
# the supervisor did and leaves it out.
PRINTER = (
    "import os, sys; "
    "open(sys.argv[1], 'w').write('\\n'.join(sorted(n for n in os.environ if n != '__CF_USER_TEXT_ENCODING')))"
)
PATH_ONLY = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}


@pytest.fixture
def started() -> Iterator[list[subprocess.Popen[bytes]]]:
    """The supervisors a test starts, killed at the end whatever the test did."""
    supervisors: list[subprocess.Popen[bytes]] = []
    try:
        yield supervisors
    finally:
        for supervisor in supervisors:
            if supervisor.poll() is None:
                os.killpg(supervisor.pid, signal.SIGKILL)
            supervisor.wait(STARTUP_SECONDS)


def supervise(
    started: list[subprocess.Popen[bytes]], command: list[str], env: Mapping[str, str], *, provider: bool
) -> tuple[subprocess.Popen[bytes], bytes]:
    """Run `command` under the supervisor to its end. Its status and everything on the status fd."""
    return run_supervisor(
        started, lambda fd: supervisor_argv(0.5, fd, PIPES, command, provider=provider), env
    )


def run_supervisor(
    started: list[subprocess.Popen[bytes]], argv: Callable[[int], list[str]], env: Mapping[str, str]
) -> tuple[subprocess.Popen[bytes], bytes]:
    """Run `argv(status fd)` to its end. Its status and everything on the status fd."""
    read_fd, write_fd = os.pipe()
    try:
        supervisor = subprocess.Popen(
            argv(write_fd),
            env=dict(env),
            pass_fds=(write_fd,),
            start_new_session=True,
        )
    finally:
        os.close(write_fd)
    started.append(supervisor)
    try:
        deadline = time.monotonic() + STARTUP_SECONDS
        status = bytearray()
        while select.select([read_fd], [], [], max(deadline - time.monotonic(), 0))[0]:
            if not (chunk := os.read(read_fd, 256)):
                break
            status += chunk
        else:
            raise AssertionError("the supervisor's status fd did not end in time")
    finally:
        os.close(read_fd)
    supervisor.wait(STARTUP_SECONDS)
    return supervisor, bytes(status)


@pytest.mark.parametrize(
    "payload",
    [
        None,
        "",
        "not json",
        "[]",
        "{}",
        '{"PATH": 1}',
        json.dumps({**PATH_ONLY, ENVIRONMENT_VARIABLE: "{}"}),
        json.dumps({**PATH_ONLY, "HTTPS_PROXY": "http://proxy.invalid"}),
        json.dumps({**PATH_ONLY, "BENCHHAND_TEST_SECRET": "s"}),
        json.dumps({**PATH_ONLY, "TZ": "UTC\0x"}),
        json.dumps({**PATH_ONLY, "TZ": "UTC\ud800"}),
    ],
    ids=["missing", "empty", "malformed", "a list", "no names", "a number", "itself", "a proxy", "a secret",
         "a NUL", "unencodable"],
)  # fmt: skip
def test_provider_mode_refuses_a_payload_outside_the_allowlist_before_anything_starts(
    tmp_path: Path, started: list[subprocess.Popen[bytes]], payload: str | None
) -> None:
    marker = tmp_path / "ran"
    env = dict(PATH_ONLY) if payload is None else {**PATH_ONLY, ENVIRONMENT_VARIABLE: payload}
    supervisor, status = supervise(started, python(PRINTER, str(marker)), env, provider=True)
    assert status == b"refused\n"
    assert supervisor.returncode == START_FAILED
    assert not marker.exists()


def test_provider_mode_execs_exactly_the_payload_never_the_supervisors_environment(
    tmp_path: Path, started: list[subprocess.Popen[bytes]]
) -> None:
    marker = tmp_path / "names"
    payload = {**PATH_ONLY, "LANG": "C.UTF-8", "TZ": "UTC", "BENCHHAND_ENV_KEY": "k"}  # no coerced locale
    env = {**payload, "BENCHHAND_TEST_SECRET": "s", ENVIRONMENT_VARIABLE: json.dumps(payload)}
    supervisor, status = supervise(started, python(PRINTER, str(marker)), env, provider=True)
    assert supervisor.returncode == 0
    assert status.endswith(b"ended\n")
    assert marker.read_text().split() == sorted(payload)


def test_a_job_whose_environment_names_the_payload_variable_inherits_it_unchanged(
    tmp_path: Path, started: list[subprocess.Popen[bytes]]
) -> None:
    marker = tmp_path / "names"
    env = {**PATH_ONLY, "BENCHHAND_JOB_MARK": "m", ENVIRONMENT_VARIABLE: json.dumps(PATH_ONLY)}
    supervisor, status = supervise(started, python(PRINTER, str(marker)), env, provider=False)
    assert supervisor.returncode == 0
    assert status == b"started\n"  # a job's report, as before provider mode existed
    names = set(marker.read_text().split())
    assert {"BENCHHAND_JOB_MARK", ENVIRONMENT_VARIABLE, "PATH"} <= names


# Calls the supervisor's own `supervise` in provider mode with a command argument an exec cannot take,
# which no command line can carry: argv[1] the script, argv[2] the status fd, argv[3] a marker the
# command would create, argv[4] what the bad argument holds.
CALLER = textwrap.dedent("""
    import importlib.util, os, sys
    spec = importlib.util.spec_from_file_location("supervisor", sys.argv[1])
    supervisor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(supervisor)
    bad = {"nul": "a\\0b", "unencodable": "a\\ud800b"}[sys.argv[4]]
    command = [sys.executable, "-c", "import sys; open(sys.argv[1], 'w')", sys.argv[3], bad]
    supervisor.supervise(os.getppid(), 0.5, int(sys.argv[2]), supervisor.Start(supervisor.PIPES, command, True))
""")


@pytest.mark.parametrize("bad", ["nul", "unencodable"])
def test_provider_mode_refuses_a_command_an_exec_cannot_take_before_anything_forks(
    tmp_path: Path, started: list[subprocess.Popen[bytes]], bad: str
) -> None:
    marker = tmp_path / "ran"
    env = {**PATH_ONLY, ENVIRONMENT_VARIABLE: json.dumps(PATH_ONLY)}
    argv = lambda fd: python(CALLER, str(SUPERVISOR_SCRIPT), str(fd), str(marker), bad)  # noqa: E731
    supervisor, status = run_supervisor(started, argv, env)
    assert status == b"refused\n"
    assert supervisor.returncode == START_FAILED
    assert not marker.exists()


def main_await_start(popen: Any, read_fd: int, program: str) -> None:
    """The oracle: origin/main's `SupervisedProcess._await_start` (d26f72d1), ported verbatim."""
    with os.fdopen(read_fd, encoding="utf-8", errors="replace") as status:
        line = status.readline().strip()
    if line == "started":
        return
    code = popen.wait()
    kind, _, rest = line.partition(" ")
    number, _, message = rest.partition(" ")
    if kind == "error" and number.isdecimal() and int(number) > 0:
        raise OSError(int(number), message, program)
    raise OSError(f"the supervisor ended with status {code} before it started {program}")


class Ended:
    """A supervisor stand-in that has ended with status 3."""

    def wait(self, timeout: float | None = None) -> int:
        return 3


def outcome(parse: Callable[[int], None], record: bytes) -> tuple[object, ...]:
    """What `parse` makes of `record` on a status fd that then ends: None, or the error."""
    read_fd, write_fd = os.pipe()
    os.write(write_fd, record)
    os.close(write_fd)
    try:
        parse(read_fd)
    except OSError as error:
        return (type(error), error.args, error.filename)
    return (None,)


@pytest.mark.parametrize(
    "record",
    [b"started\n", b"started", b" started \n", b"started 12\n", b"started\nended\n", b"", b"refused\n",
     b"error 2 No such file or directory\n", b"error 0 none\n", b"error 13\n", b"error x y\n",
     b"error 2 a\xffb\n", b"\xff\n", b"x" * 300 + b"\n"],
)  # fmt: skip
def test_a_job_start_report_is_parsed_exactly_as_on_main(record: bytes) -> None:
    job = object.__new__(SupervisedProcess)
    job._popen = Ended()  # type: ignore[assignment]
    job.command = ("program",)
    expected = outcome(lambda fd: main_await_start(Ended(), fd, "program"), record)
    assert outcome(job._await_start, record) == expected


class NoWait:
    """A supervisor stand-in: a malformed start record must be refused without waiting on it."""

    def wait(self, timeout: float | None = None) -> int:
        raise AssertionError("waited on a supervisor that sent a malformed record")


@pytest.mark.parametrize(
    "record",
    [b"started 12 \n", b" started 12\n", b"started 012\n", b"started +12\n", b"started 12", b"refused 1\n",
     b"started \xd9\xa1\n", b"started 1" + b"2" * RECORD_BYTES + b"\n"],
)  # fmt: skip
def test_a_start_record_that_is_not_exact_is_refused(record: bytes) -> None:
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, record)
        os.close(write_fd)
        write_fd = -1
        with pytest.raises(OSError, match=MALFORMED_RECORD):
            read_start(NoWait(), read_fd, "provider")  # type: ignore[arg-type]
    finally:
        os.close(read_fd)
        if write_fd >= 0:
            os.close(write_fd)


def test_an_exact_start_record_gives_the_group() -> None:
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, b"started 4321\nended\n")
        assert read_start(NoWait(), read_fd, "provider") == 4321  # type: ignore[arg-type]
        assert os.read(read_fd, 64) == b"ended\n"  # nothing after the record is consumed
    finally:
        os.close(read_fd)
        os.close(write_fd)
