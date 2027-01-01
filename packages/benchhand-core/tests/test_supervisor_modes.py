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
from collections.abc import Iterator, Mapping
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from benchhand_core.jobs import supervisor as supervisor_module
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.jobs.supervisor import ENVIRONMENT_VARIABLE, PIPES, PROVIDER_MODE, SUPERVISOR_SCRIPT
from clock_support import SteppedClock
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


class _Group:
    """The supervisor's world on a stepped clock: the signals it sends to the group with the time of each, the
    processes the group holds besides the anchor (`helpers_until`, when the last ends; None, never) and the command it
    waits for (`exits_at`, when it ends; None, never)."""

    GROUP = 4242
    GRACE = 2.0

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        helpers_until: float | None,
        exits_at: float | None = None,
        stopped_at: float | None = None,
    ) -> None:
        self.clock = SteppedClock()
        self.began = self.clock.now
        self.signals: list[tuple[float, str]] = []
        self.helpers_until = None if helpers_until is None else self.clock.now + helpers_until
        self.exits_at = None if exits_at is None else self.clock.now + exits_at
        self.stopped_at = None if stopped_at is None else self.clock.now + stopped_at
        fake_os = SimpleNamespace(killpg=self.killpg, getppid=os.getppid)
        monkeypatch.setattr(
            supervisor_module, "os", fake_os
        )  # a real killpg of a made-up group must not happen
        monkeypatch.setattr(supervisor_module, "time", self.clock)
        monkeypatch.setattr(supervisor_module, "_helpers_in_group", self.helpers_in_group)

    def killpg(self, group: int, number: int) -> None:
        assert group == self.GROUP
        self.signals.append((self.clock.now - self.began, signal.Signals(number).name))

    def helpers_in_group(self, group: int) -> bool:
        assert group == self.GROUP
        return self.helpers_until is None or self.clock.now < self.helpers_until

    def watch(self, stopping: list[float], *, owner_gets_grace: bool = True) -> supervisor_module.Watch:
        return supervisor_module.Watch(
            os.getppid(), self.GRACE, self.GROUP, stopping, owner_gets_grace, termed=[], signalled=[]
        )

    def names(self) -> list[str]:
        return [name for _, name in self.signals]


def test_a_provider_that_ends_alone_with_no_helper_gets_its_group_term_and_no_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fast path of the wind-down: nothing but the anchor is left, so the supervisor goes on to kill the group
    at once: TERM sent, no step of waiting taken, the clock not moved."""
    group = _Group(monkeypatch, helpers_until=0.0)
    steps: list[float] = []
    group.clock.on_wait = steps.append

    supervisor_module._wind_down(group.watch([]))

    assert group.signals == [(0.0, "SIGTERM")]
    assert steps == []
    assert group.clock.now == group.began


def test_a_helper_that_ends_during_the_grace_ends_the_wind_down_when_it_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group = _Group(monkeypatch, helpers_until=0.5)

    supervisor_module._wind_down(group.watch([]))

    assert group.names() == ["SIGTERM"]
    assert 0.5 <= group.clock.now - group.began < group.GRACE  # neither at once nor after the whole grace


def test_a_helper_that_ignores_term_holds_the_wind_down_for_the_whole_grace_with_no_kill_before_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The KILL is the caller's, after the wind-down returns: at every step of the wait TERM has gone and KILL has
    not, and the wind-down returns only once the grace has passed."""
    group = _Group(monkeypatch, helpers_until=None)
    seen: list[list[str]] = []
    group.clock.on_wait = lambda _seconds: seen.append(group.names())

    supervisor_module._wind_down(group.watch([]))

    assert seen
    assert all(names == ["SIGTERM"] for names in seen)
    assert group.clock.now - group.began > group.GRACE


def test_a_wind_down_counts_the_grace_from_the_stop_request_and_not_from_its_own_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group = _Group(monkeypatch, helpers_until=None)
    stop_request = group.clock.now - 1.5  # the stop came 1.5 s before the provider ended

    supervisor_module._wind_down(group.watch([stop_request]))

    assert group.GRACE - 1.5 < group.clock.now - group.began < group.GRACE  # only what is left of the grace


class _Command:
    """The command `_wait_for` polls: it ends the first time it is polled after `group.exits_at` or after the
    group was sent KILL."""

    def __init__(self, group: _Group) -> None:
        self.group = group
        self.signals_at_each_poll: list[list[str]] = []

    def wait(self, timeout: float) -> int:
        group = self.group
        self.signals_at_each_poll.append(group.names())
        if "SIGKILL" in group.names():
            return -signal.SIGKILL
        if group.exits_at is not None and group.clock.now >= group.exits_at:
            return 0
        group.clock.sleep(timeout)
        raise subprocess.TimeoutExpired("command", timeout)


def test_a_command_that_ignores_term_is_killed_only_after_the_grace_from_the_stop_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At every poll before the grace is over TERM has been sent and KILL has not; KILL goes once the grace has
    passed, and the command's end follows it."""
    group = _Group(monkeypatch, helpers_until=None)
    command = _Command(group)

    code = supervisor_module._wait_for(
        cast("subprocess.Popen[bytes]", command), group.watch([group.clock.now], owner_gets_grace=True)
    )

    assert code == -signal.SIGKILL
    assert group.names() == ["SIGTERM", "SIGKILL"]
    (term_at, _), (kill_at, _) = group.signals
    assert term_at < 2 * supervisor_module.POLL_SECONDS  # at the first look after the request
    assert kill_at > group.GRACE
    held = [seen for seen in command.signals_at_each_poll if "SIGKILL" not in seen]
    assert held
    assert all(seen in ([], ["SIGTERM"]) for seen in held)
    assert ["SIGTERM"] in held  # the command was polled between the TERM and the end of the grace


def test_a_command_that_exits_on_term_is_not_killed_by_the_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    group = _Group(monkeypatch, helpers_until=None, exits_at=0.5)
    command = _Command(group)

    code = supervisor_module._wait_for(
        cast("subprocess.Popen[bytes]", command), group.watch([group.clock.now])
    )

    assert code == 0
    assert group.names() == ["SIGTERM"]  # the group's KILL is the supervisor's, after the command's end


def test_a_provider_that_ends_alone_with_no_helper_does_not_wait_out_the_grace(
    tmp_path: Path, started: list[subprocess.Popen[bytes]]
) -> None:
    env = {**PATH_ONLY, ENVIRONMENT_VARIABLE: json.dumps(PATH_ONLY)}
    # `supervise` bounds the wait
    supervisor, _ = supervise(started, python("pass"), env, provider=True, grace=60)
    assert supervisor.returncode == 0


def test_a_helper_that_ignores_term_is_killed_when_the_provider_ends_alone(
    tmp_path: Path, started: list[subprocess.Popen[bytes]]
) -> None:
    helper_ready = tmp_path / "helper-ready"
    env = {**PATH_ONLY, ENVIRONMENT_VARIABLE: json.dumps(PATH_ONLY)}
    command = python(PROVIDER_WITH_HELPER, DEAF_HELPER, str(tmp_path / "unused"), str(helper_ready), "exit")
    supervisor, _ = supervise(started, command, env, provider=True, grace=0.3)
    assert supervisor.returncode == 0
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


class Ended:
    """A supervisor stand-in that has ended with status 3."""

    def wait(self, timeout: float | None = None) -> int:
        return 3


@pytest.mark.parametrize(
    ("record", "raised"),
    [
        (b"started\n", None),
        (b"error 2 No such file or directory\n", (2, "No such file or directory")),
        (b"", ("the supervisor ended with status 3 before it started program",)),
        (b"error 0 none\n", ("the supervisor ended with status 3 before it started program",)),
    ],
)
def test_a_job_start_report_is_parsed_into_started_or_the_error(
    record: bytes, raised: tuple[object, ...] | None
) -> None:
    read_fd, write_fd = os.pipe()
    os.write(write_fd, record)
    os.close(write_fd)
    job = object.__new__(SupervisedProcess)
    job._popen = Ended()  # type: ignore[assignment]
    job.command = ("program",)
    job._status_fd, job._status_buffer, job._status_lock = read_fd, b"", threading.Lock()
    try:
        if raised is None:
            job._await_start()
        else:
            with pytest.raises(OSError) as error:
                job._await_start()
            assert error.value.args == raised
            assert error.value.filename == ("program" if len(raised) == 2 else None)
    finally:
        job._close_status()  # a start that went on keeps the report open, for the owner to close
