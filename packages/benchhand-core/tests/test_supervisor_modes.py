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
import sys
import textwrap
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.jobs.supervisor import ENVIRONMENT_VARIABLE, PIPES, PROVIDER_MODE, SUPERVISOR_SCRIPT
from job_support import STARTUP_SECONDS, python, running, wait_until

# Writes its environment's names, sorted, to the marker file it was given. macOS's own interpreter adds
# __CF_USER_TEXT_ENCODING to every process it starts, so this cannot show whether the supervisor did.
PRINTER = (
    "import os, sys; "
    "open(sys.argv[1], 'w').write('\\n'.join(sorted(n for n in os.environ if n != '__CF_USER_TEXT_ENCODING')))"
)
# A command that publishes its pid to a file a test reads once the file exists: it writes a temp file and renames it,
# so the reader sees the whole pid or no file (an `open(..., 'w')` shows an empty file before the write).
PUBLISH_PID = (
    "def publish(path):\n"
    "    with open(path + '.tmp', 'w') as out:\n"
    "        out.write(str(os.getpid()))\n"
    "    os.replace(path + '.tmp', path)\n"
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


def supervisor_argv(
    owner: int, status_fd: int, command: list[str], *, provider: bool, grace: float = 0.5
) -> list[str]:
    return [
        sys.executable, "-I", "-S", "-B", str(SUPERVISOR_SCRIPT),
        *([PROVIDER_MODE] if provider else []),
        str(owner), str(grace), str(status_fd), PIPES, *command,
    ]  # fmt: skip


def supervise(
    started: list[subprocess.Popen[bytes]],
    command: list[str],
    env: Mapping[str, str],
    *,
    provider: bool,
    grace: float = 0.5,
) -> tuple[subprocess.Popen[bytes], bytes]:
    """Run `command` under the supervisor to its end. Its status and everything on the status fd."""
    read_fd, write_fd = os.pipe()
    try:
        supervisor = subprocess.Popen(
            supervisor_argv(os.getpid(), write_fd, command, provider=provider, grace=grace),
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


def test_provider_mode_execs_exactly_the_payload_never_the_supervisors_environment(
    tmp_path: Path, started: list[subprocess.Popen[bytes]]
) -> None:
    marker = tmp_path / "names"
    payload = {**PATH_ONLY, "LANG": "C.UTF-8", "TZ": "UTC", "BENCHHAND_ENV_KEY": "k"}  # no coerced locale
    env = {**payload, "SOME_OTHER_NAME": "s", ENVIRONMENT_VARIABLE: json.dumps(payload)}
    supervisor, status = supervise(started, python(PRINTER, str(marker)), env, provider=True)
    assert supervisor.returncode == 0
    assert status == b"started\nexited 0\n"
    assert marker.read_text().split() == sorted(payload)


def test_provider_mode_starts_a_command_with_an_empty_environment(
    tmp_path: Path, started: list[subprocess.Popen[bytes]]
) -> None:
    marker = tmp_path / "ran"
    env = {**PATH_ONLY, ENVIRONMENT_VARIABLE: "{}"}
    supervisor, status = supervise(started, python(f"open({str(marker)!r}, 'w')"), env, provider=True)
    assert status == b"started\nexited 0\n"
    assert supervisor.returncode == 0
    assert marker.exists()


def test_a_job_whose_environment_names_the_payload_variable_inherits_it_unchanged(
    tmp_path: Path, started: list[subprocess.Popen[bytes]]
) -> None:
    marker = tmp_path / "names"
    env = {**PATH_ONLY, "BENCHHAND_JOB_MARK": "m", ENVIRONMENT_VARIABLE: json.dumps(PATH_ONLY)}
    supervisor, status = supervise(started, python(PRINTER, str(marker)), env, provider=False)
    assert supervisor.returncode == 0
    assert status == b"started\nexited 0\n"
    names = set(marker.read_text().split())
    assert {"BENCHHAND_JOB_MARK", ENVIRONMENT_VARIABLE, "PATH"} <= names


# An owner process: it starts the supervisor (argv in the arguments after the mode) and prints that it
# runs once the supervisor reported, then waits. The test kills it outright.
OWNER = textwrap.dedent("""
    import json, os, subprocess, sys
    read_fd, write_fd = os.pipe()
    argv = [sys.executable, "-I", "-S", "-B", sys.argv[1], *json.loads(sys.argv[2]), str(os.getpid()), "5", str(write_fd), "pipes",
            *sys.argv[3:]]
    subprocess.Popen(argv, pass_fds=(write_fd,), start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.close(write_fd)
    os.read(read_fd, 64)
    print("running", flush=True)
    sys.stdin.read()
""")
# The command: records that it runs, and on TERM records that it cleaned up and exits.
COMMAND = (
    "import os, signal, sys, time\n"
    f"{PUBLISH_PID}"
    "signal.signal(signal.SIGTERM, lambda *_: (open(sys.argv[1], 'w').write('cleaned'), os._exit(0)))\n"
    "publish(sys.argv[2])\n"
    "time.sleep(600)"
)


@pytest.mark.parametrize(
    ("flags", "cleans_up"), [(["--provider"], True), ([], False)], ids=["provider", "job"]
)
def test_owner_death_gives_a_provider_the_term_and_grace_and_a_job_the_kill(
    tmp_path: Path, flags: list[str], cleans_up: bool
) -> None:
    cleaned, ready = tmp_path / "cleaned", tmp_path / "ready"
    env = {**os.environ, ENVIRONMENT_VARIABLE: json.dumps(PATH_ONLY)}
    owner = subprocess.Popen(
        python(OWNER, str(SUPERVISOR_SCRIPT), json.dumps(flags), *python(COMMAND, str(cleaned), str(ready))),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env,
    )  # fmt: skip
    try:
        assert owner.stdout is not None
        assert owner.stdout.readline() == b"running\n"
        assert wait_until(ready.exists, STARTUP_SECONDS)
        command = int(ready.read_text())
        owner.kill()
        owner.wait(STARTUP_SECONDS)
        assert wait_until(lambda: not running(command), STARTUP_SECONDS), "the command outlived its owner"
        assert cleaned.exists() is cleans_up
    finally:
        with suppress(OSError, ValueError, FileNotFoundError):
            os.kill(int(ready.read_text()), signal.SIGKILL)
        owner.kill()
        owner.wait(STARTUP_SECONDS)
        for pipe in (owner.stdin, owner.stdout):
            if pipe is not None:
                pipe.close()


# A provider with a helper in its group (argv: the helper's code, then its two arguments). The helper is ready when it
# has written its second argument; the provider then exits on TERM at once, or on its own when asked to (`exit`).
PROVIDER_WITH_HELPER = textwrap.dedent("""
    import os, signal, subprocess, sys, time
    from pathlib import Path
    helper = subprocess.Popen([sys.executable, "-c", sys.argv[1], sys.argv[2], sys.argv[3]])
    while not Path(sys.argv[3]).exists():
        time.sleep(0.02)
    if sys.argv[4] == "exit":
        sys.exit(0)
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    Path(sys.argv[5] + ".tmp").write_text(str(os.getpid()))
    os.replace(sys.argv[5] + ".tmp", sys.argv[5])  # one step, so a reader never sees a part-written pid
    time.sleep(600)
""")
# A helper whose TERM handler needs part of the grace: 0.5 s, then it records that it finished.
SLOW_CLEANER = (
    "import os, signal, sys, time\n"
    f"{PUBLISH_PID}"
    "def term(*_):\n    time.sleep(0.5)\n    open(sys.argv[1], 'w').write('cleaned')\n    os._exit(0)\n"
    "signal.signal(signal.SIGTERM, term)\n"
    "publish(sys.argv[2])\n"
    "time.sleep(600)"
)
# A helper that cleans up on its first TERM and gives up on a second one, as many programs do.
ABORTS_ON_SECOND_TERM = (
    "import os, signal, sys, time\n"
    f"{PUBLISH_PID}"
    "terms = []\n"
    "def term(*_):\n"
    "    terms.append(1)\n"
    "    if len(terms) > 1:\n"
    "        os._exit(1)\n"
    "    time.sleep(0.5)\n"
    "    open(sys.argv[1], 'w').write('cleaned')\n"
    "    os._exit(0)\n"
    "signal.signal(signal.SIGTERM, term)\n"
    "publish(sys.argv[2])\n"
    "time.sleep(600)"
)
# A helper that ignores TERM.
DEAF_HELPER = (
    "import os, signal, sys, time\n"
    f"{PUBLISH_PID}"
    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "publish(sys.argv[2])\n"
    "time.sleep(600)"
)


@pytest.mark.parametrize("helper_code", [SLOW_CLEANER, ABORTS_ON_SECOND_TERM], ids=["slow", "one-term-only"])
def test_owner_death_gives_a_helper_the_grace_when_the_provider_exits_first(
    tmp_path: Path, helper_code: str
) -> None:
    """FR-024: TERM, the grace, then KILL for the whole group, whichever process of it ends first. The group gets
    one TERM: a helper that gives up on a second one still finishes its cleanup."""
    cleaned, helper_ready, ready = tmp_path / "cleaned", tmp_path / "helper-ready", tmp_path / "ready"
    command = python(PROVIDER_WITH_HELPER, helper_code, str(cleaned), str(helper_ready), "serve", str(ready))
    env = {**os.environ, ENVIRONMENT_VARIABLE: json.dumps(PATH_ONLY)}
    owner = subprocess.Popen(
        python(OWNER, str(SUPERVISOR_SCRIPT), json.dumps(["--provider"]), *command),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env,
    )  # fmt: skip
    helper = None
    try:
        assert owner.stdout is not None
        assert owner.stdout.readline() == b"running\n"
        assert wait_until(ready.exists, STARTUP_SECONDS)
        helper = int(helper_ready.read_text())
        owner.kill()
        owner.wait(STARTUP_SECONDS)
        assert wait_until(cleaned.exists, STARTUP_SECONDS), (
            "the helper was killed before its handler finished"
        )
        assert wait_until(lambda: not running(helper), STARTUP_SECONDS)
    finally:
        if helper is not None:
            with suppress(OSError):
                os.kill(helper, signal.SIGKILL)
        owner.kill()
        owner.wait(STARTUP_SECONDS)
        for pipe in (owner.stdin, owner.stdout):
            if pipe is not None:
                pipe.close()


def test_a_provider_that_ends_alone_with_no_helper_does_not_wait_out_the_grace(
    tmp_path: Path, started: list[subprocess.Popen[bytes]]
) -> None:
    env = {**PATH_ONLY, ENVIRONMENT_VARIABLE: json.dumps(PATH_ONLY)}
    begun = time.monotonic()
    supervisor, _ = supervise(started, python("pass"), env, provider=True, grace=60)
    assert supervisor.returncode == 0
    assert time.monotonic() - begun < 30


def test_a_helper_that_ignores_term_is_killed_after_the_whole_grace_when_the_provider_ends_alone(
    tmp_path: Path, started: list[subprocess.Popen[bytes]]
) -> None:
    helper_ready = tmp_path / "helper-ready"
    env = {**PATH_ONLY, ENVIRONMENT_VARIABLE: json.dumps(PATH_ONLY)}
    command = python(PROVIDER_WITH_HELPER, DEAF_HELPER, str(tmp_path / "unused"), str(helper_ready), "exit")
    begun = time.monotonic()
    supervisor, _ = supervise(started, command, env, provider=True, grace=1.5)
    took = time.monotonic() - begun
    assert supervisor.returncode == 0
    assert took >= 1.5, "the helper was killed before the grace ran out"
    assert wait_until(lambda: not running(int(helper_ready.read_text())), STARTUP_SECONDS)


def test_the_supervisor_reports_an_end_it_signalled_first_as_ended(
    started: list[subprocess.Popen[bytes]],
) -> None:
    """The command asks its supervisor for the kill, and lives on: the group is killed, not the command's own end."""
    code = "import os, signal, time; os.kill(os.getppid(), signal.SIGUSR1); time.sleep(60)"
    _, status = supervise(started, python(code), PATH_ONLY | {ENVIRONMENT_VARIABLE: "{}"}, provider=True)
    # the supervisor's TERM, sent just before its KILL, got there first
    assert status == b"started\nended -15\n"


def test_the_supervisor_reports_an_exit_it_saw_before_it_acted_on_the_kill_as_exited(
    started: list[subprocess.Popen[bytes]],
) -> None:
    """The kill request is in, but the command had ended before the supervisor looked at it: its exit, with status 3.
    The command forks a helper that waits until the command is gone (its parent changes, which happens as the command
    becomes a zombie) and only then sends the kill request: the exit precedes the request, whatever the scheduling."""
    code = (
        "import os, signal, time\n"
        "me, supervisor = os.getpid(), os.getppid()\n"
        "if os.fork() == 0:\n"
        "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "    while os.getppid() == me:\n"
        "        time.sleep(0.001)\n"
        "    os.kill(supervisor, signal.SIGUSR1)\n"
        "    os._exit(0)\n"
        "os._exit(3)\n"
    )
    _, status = supervise(started, python(code), PATH_ONLY | {ENVIRONMENT_VARIABLE: "{}"}, provider=True)
    assert status == b"started\nexited 3\n"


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
    def job_parse(fd: int) -> None:
        job = object.__new__(SupervisedProcess)
        job._popen = Ended()  # type: ignore[assignment]
        job.command = ("program",)
        job._status_fd, job._status_buffer, job._status_lock = fd, b"", threading.Lock()
        try:
            job._await_start()
        finally:
            job._close_status()  # a start that went on keeps the report open, for the owner to close

    expected = outcome(lambda fd: main_await_start(Ended(), fd, "program"), record)
    assert outcome(job_parse, record) == expected
