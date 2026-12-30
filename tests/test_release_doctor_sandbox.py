# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release gate: the packaged CLI's ``doctor`` in a sandbox that writes nothing and reaches no network (spec 009,
research R13, SC-003; bead bhn-goo6z). The release gate runs it as `pytest -m doctor_sandbox -n 0 -rA`, without an
inherited PYTEST_ADDOPTS or PYTEST_PLUGINS, and passes it only when the `-rA` lines show the packaged-doctor case
passed fresh and seeded.

``benchhand doctor`` runs from the installed wheels (tests/_rc_wheels.py: with BENCHHAND_RC_DIST set, the release's
own), with its children, ``uv --version`` and any provider probe, in a sandbox on Linux: ``unshare`` gives the run
its own user, network and mount namespaces. The network namespace is empty, so every connect fails. Every mount is
remounted read-only, HOME and the project among them, except the project's ``.benchhand/logs`` folder, the one place
the chain's audit entry goes, and a scratch folder for the trace. The run's stdin is ``/dev/null``, so it inherits
no socket or terminal.

Inside the sandbox strace follows doctor and every process it starts and records every syscall (research R13), so
an attempt the sandbox refused still shows when the process that made it hides the error. The trace is read against
an allowlist (tests/_doctor_trace.py): the run is clean only when every call of every process reads, touches only
the process itself, creates the audit folder or appends to the day's audit file by its real path. Anything else
fails the run with a named finding, and so does a trace that is missing, empty, unfinished or that doesn't parse.

The test also fails on a refused call in doctor's output and on any change under HOME or the project but the day's
audit file. That file's earlier bytes must stay a byte-exact prefix of its new bytes, every earlier audit file must
stay as it was, and the new bytes must be the one audit entry of ``env.doctor``, on a line of its own: after earlier
bytes that don't end a line, the new bytes start with the LF that ends it, as the audit writer adds. Before that the
sandbox proves
itself: a write to HOME, to the project and to a scratch folder fails, a write to the logs folder succeeds, and a
connect to a listening local socket fails.

A runner that can't observe the run never passes it. Without ``unshare``, or where user namespaces are denied, the
run is unknown with ``doctor.sandbox.unavailable``; without a working ``strace``, and on macOS, whose
``sandbox-exec`` has no tracer here, it is unknown with ``doctor.sandbox.untraced``. Unknown is exit
``UNKNOWN_EXIT`` with a ``release-gate unknown:`` line, which the gate reports incomplete (release_gate/gate.py).
Under pytest-xdist it is a skip instead; the gate pins ``-n 0`` and reports a run where no test passed incomplete.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

import pytest
from _doctor_trace import FD_CHANGE, IO_URING, NETWORK, PATH_CHANGE, TRACER, WRITE_OPEN, Allowed, findings
from _rc_wheels import install_wheels
from benchhand_contracts import AuditEntry
from release_gate.gate import UNKNOWN_EXIT, UNKNOWN_MARK, UNKNOWN_REASONS

pytestmark = [pytest.mark.doctor_sandbox]

LOGS = Path(".benchhand") / "logs"
"""The project's logs zone, the one writable folder of the project (spec 003's layout, spec 011 FR-045)."""
AUDIT = LOGS / "audit"
"""The audit folder in it: the one place doctor may change, by appending its audit entry to the day's JSONL."""
OLDER = "2000-01-01.jsonl"
"""An earlier day's audit file that a seeded project holds beside the day's own; doctor must leave it as it is."""
REFUSALS = (
    "EROFS",
    "EACCES",
    "EPERM",
    "ENETUNREACH",
    "ENETDOWN",
    "EADDRNOTAVAIL",
    "Read-only file system",
    "Permission denied",
    "Operation not permitted",
    "Network is unreachable",
)
"""What a call that the sandbox refused leaves in doctor's output."""
UNAVAILABLE, UNTRACED = "doctor.sandbox.unavailable", "doctor.sandbox.untraced"
STAND_IN_VERSION = "uv 0.9.7"
"""What a stand-in ``uv`` prints: a version the uv check passes."""

# The sandbox's own script: each writable folder gets a mount of its own first, which stays writable; then every
# other mount is made read-only, longest path first so a mount under another is never missed. A mount that can't be
# remounted (a special file system) is left, and the preflight below proves the ones that matter.
_LINUX_SCRIPT = """
set -eu
logs=$1 trace=$2
shift 2
mount --bind "$logs" "$logs"
mount --bind "$trace" "$trace"
awk '{print length($5), $5}' /proc/self/mountinfo | sort -rn | cut -d' ' -f2- | while IFS= read -r point; do
  case "$point" in "$logs"|"$logs"/*|"$trace"|"$trace"/*) continue ;; esac
  mount -o remount,bind,ro "$point" 2>/dev/null || true
done
exec "$@"
"""
_NAMESPACES = ("--map-root-user", "--net", "--mount", "--propagation", "private")


class Unknown(NamedTuple):
    """Why this runner can't observe doctor: a code of release_gate's UNKNOWN_REASONS and what it found."""

    code: str
    detail: str


@dataclass(frozen=True)
class Observer:
    """The programs that sandbox and trace a run."""

    unshare: str
    strace: str


def _tail(done: subprocess.CompletedProcess[str]) -> str:
    lines = (done.stdout + done.stderr).strip().splitlines()
    return lines[-1] if lines else f"exit {done.returncode}"


def _linux_observer(path: str | None) -> Observer | Unknown:
    unshare = shutil.which("unshare", path=path)
    if unshare is None:
        return Unknown(UNAVAILABLE, "unshare (util-linux) is not on PATH")
    namespaces = [unshare, *_NAMESPACES]
    done = subprocess.run([*namespaces, "true"], capture_output=True, text=True, check=False, timeout=30)  # noqa: S603
    if done.returncode != 0:
        return Unknown(UNAVAILABLE, f"unshare can't create user, network and mount namespaces: {_tail(done)}")
    strace = shutil.which("strace", path=path)
    if strace is None:
        return Unknown(UNTRACED, "strace is not on PATH")
    with tempfile.TemporaryDirectory() as scratch:
        traced = [*namespaces, strace, *TRACER, "-o", f"{scratch}/call", "--", "true"]
        done = subprocess.run(traced, capture_output=True, text=True, check=False, timeout=30)  # noqa: S603
        logs = "".join(log.read_text(errors="replace") for log in Path(scratch).glob("call.*"))
    if done.returncode != 0:
        return Unknown(UNTRACED, f"strace can't trace in the sandbox: {_tail(done)}")
    if "AT_FDCWD</" not in logs or "+++ exited with 0 +++" not in logs:
        # strace before 5.15 doesn't show the working folder of AT_FDCWD, so a relative path has no base
        return Unknown(
            UNTRACED, "strace doesn't show the folder of AT_FDCWD or a process's exit (strace 5.15+)"
        )
    return Observer(unshare, strace)


def find_observer(path: str | None = None) -> Observer | Unknown:
    """The sandbox and tracer on ``path`` (default PATH), proved to start, or why this runner has none."""
    if sys.platform.startswith("linux"):
        return _linux_observer(path)
    if sys.platform == "darwin":
        return Unknown(UNTRACED, "macOS sandbox-exec has no tracer that follows doctor's children")
    return Unknown(UNAVAILABLE, f"no sandbox for {sys.platform}")


@pytest.fixture(scope="module", autouse=True)
def observer() -> Observer:
    """The observer, or the run ends unknown before any wheel is built: exit UNKNOWN_EXIT with a named reason."""
    found = find_observer()
    if isinstance(found, Observer):
        return found
    assert found.code in UNKNOWN_REASONS, found
    message = f"{UNKNOWN_MARK}{found.code}: {found.detail}"
    if os.environ.get("PYTEST_XDIST_WORKER"):
        # A worker can't end the session. The gate pins -n 0, and reports a run where no test passed incomplete.
        pytest.skip(message)
    return pytest.exit(message, returncode=UNKNOWN_EXIT)


class Sandbox:
    """A way to run a command with no write outside the logs and trace folders and no network, traced or not."""

    def __init__(self, found: Observer, logs: Path, trace: Path) -> None:
        self.found = found
        self.trace = trace
        self.prefix = [
            found.unshare,
            *_NAMESPACES,
            "sh",
            "-c",
            _LINUX_SCRIPT,
            "sandbox",
            str(logs),
            str(trace),
        ]

    def run(
        self, cwd: Path, env: dict[str, str], *command: str | Path, traced: bool = False
    ) -> subprocess.CompletedProcess[str]:
        """``command`` in the sandbox; with ``traced``, under strace, one log per process in the trace folder."""
        tracer = [self.found.strace, *TRACER, "-o", str(self.trace / "call"), "--"]
        argv = [*self.prefix, *(tracer if traced else []), *map(str, command)]
        return subprocess.run(  # noqa: S603 - a fixed argv, never a shell.
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )


def _snapshot(*roots: Path) -> dict[str, tuple[int, int]]:
    """Each file and folder under ``roots``: a file's size and modification time, a folder as ``(-1, 0)``."""
    found: dict[str, tuple[int, int]] = {}
    for root in roots:
        for current, folders, names in os.walk(root):
            found |= {str(Path(current, folder)): (-1, 0) for folder in folders}
            for name in names:
                status = Path(current, name).lstat()
                found[str(Path(current, name))] = (status.st_size, status.st_mtime_ns)
    return found


def _audit_bytes(project: Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in sorted((project / AUDIT).glob("*.jsonl"))}


def _today() -> str:
    """The UTC day, which names the audit file doctor appends to (benchhand_core/middleware/audit.py)."""
    return f"{datetime.now(UTC):%Y-%m-%d}"


def _allowed(project: Path, days: set[str]) -> Allowed:
    folder = os.path.realpath(project / AUDIT)
    return Allowed(folder, frozenset(os.path.join(folder, f"{day}.jsonl") for day in days))


def _kept(prior: dict[str, bytes], expected: set[str]) -> list[str]:
    """Each earlier audit file is still a regular file; its earlier bytes are a prefix of its bytes now, and only
    the day's file has grown."""
    problems = []
    for path, old in prior.items():
        if not Path(path).is_file() or Path(path).is_symlink():
            problems.append(f"audit: {path} is gone")
            continue
        now = Path(path).read_bytes()
        if not now.startswith(old):
            problems.append(
                f"audit: {path} was rewritten: its earlier bytes aren't a prefix of its bytes now"
            )
        elif now != old and path not in expected:
            problems.append(f"audit: {path} grew, and it isn't the day's audit file")
    return problems


def _added(path: str, old: bytes) -> tuple[list[bytes], str | None]:
    """The lines appended to ``path`` after its earlier bytes ``old``, and what is wrong with where they start: after
    earlier bytes that don't end a line, the new bytes must start with the LF that ends it, or no new line is whole."""
    new = Path(path).read_bytes()[len(old) :]
    if new and old and not old.endswith(b"\n"):
        if not new.startswith(b"\n"):
            return [], f"audit: {path}: the new bytes don't start a line: the earlier bytes end without LF"
        new = new[1:]
    return new.splitlines(), None


def _entries(prior: dict[str, bytes], expected: set[str]) -> list[str]:
    """The day's audit file is a regular file whose new lines are the one audit entry of ``env.doctor``."""
    problems, added = [], []
    for path in sorted(expected):
        if not os.path.lexists(path):
            continue
        if not stat.S_ISREG(os.lstat(path).st_mode):
            problems.append(f"audit: {path} isn't a regular file")
            continue
        lines, boundary = _added(path, prior.get(path, b""))
        added += lines
        problems += [boundary] if boundary else []
    try:
        entries = [json.loads(line) for line in added]
        for entry in entries:
            AuditEntry.model_validate(entry)
    except ValueError as err:
        return [*problems, f"audit: a new line isn't an audit entry: {err}"]
    if [entry["tool"] for entry in entries] != ["env.doctor"]:
        problems.append(f"audit: {len(entries)} new entries, not the one of env.doctor")
    return problems


def change_problems(
    before: dict[str, tuple[int, int]],
    after: dict[str, tuple[int, int]],
    prior: dict[str, bytes],
    expected: set[str],
) -> list[str]:
    """What changed under HOME and the project but the day's audit file and its folder, and what is wrong with the
    audit files. A ``.jsonl`` that went, or any other file that came, is a change. ``expected`` is the day's audit
    file, or both days' when the run spans midnight UTC."""
    exempt = {str(Path(path).parent) for path in expected} | expected
    changed = {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}
    problems = [f"changed: {path}" for path in sorted(changed - exempt)]
    return problems + _kept(prior, expected) + _entries(prior, expected)


def _attempt_write(sandbox: Sandbox, env: dict[str, str], target: Path) -> bool:
    """Whether a write to ``target`` from inside the sandbox leaves the file."""
    done = sandbox.run(target.parent, env, sys.executable, "-c", f"open({str(target)!r}, 'w').close()")
    return done.returncode == 0 and target.exists()


@pytest.fixture(scope="module")
def venv(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A fresh venv holding every workspace wheel: the release's, or ones built from this checkout."""
    return install_wheels(tmp_path_factory.mktemp("doctor-sandbox-wheels"))


@pytest.fixture
def machine(
    tmp_path: Path, venv: Path, observer: Observer
) -> Iterator[tuple[Sandbox, dict[str, str], Path, Path]]:
    """The sandbox, the environment, HOME and the project. HOME and the project are read-only in the sandbox; the
    project's logs folder and the trace folder are not."""
    home = tmp_path / "home"
    project = tmp_path / "project"
    for folder in (
        home / ".config",
        home / ".local" / "state",
        home / ".cache",
        project / "parts",
        project / LOGS,
        tmp_path / "trace",
    ):
        folder.mkdir(parents=True)
    (project / "benchhand.toml").write_text(
        '[project]\ntitle = "Lamp"\n', encoding="utf-8"
    )  # benchhand.toml marks a project (design-v8.7 §1)
    uv = shutil.which("uv")
    assert uv is not None, "the doctor sandbox needs uv"
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "uv").symlink_to(uv)  # the real uv, alone on this folder; the sandbox mounts nothing over it
    env = {
        "PATH": os.pathsep.join([str(venv / "bin"), str(tools), "/usr/bin", "/bin"]),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_STATE_HOME": str(home / ".local" / "state"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "TERM": "dumb",
    }
    yield Sandbox(observer, project / LOGS, tmp_path / "trace"), env, home, project


def _seed(sandbox: Sandbox, env: dict[str, str], project: Path) -> None:
    """An audit folder that already holds entries: the day's file, from one untraced doctor run in the sandbox,
    and a copy of it as an earlier day's file, changed just now, so retention keeps it."""
    done = sandbox.run(project, env, "benchhand", "doctor", "--json")
    assert list(_audit_bytes(project)) == [str(project / AUDIT / f"{_today()}.jsonl")], (
        done.stdout + done.stderr
    )
    shutil.copyfile(project / AUDIT / f"{_today()}.jsonl", project / AUDIT / OLDER)


@pytest.mark.enable_socket
def test_the_sandbox_refuses_every_write_but_the_logs_and_every_connect(
    machine: tuple[Sandbox, dict[str, str], Path, Path], tmp_path: Path
) -> None:
    """The observer proves itself (research R13): each probe below is what doctor must never do."""
    sandbox, env, home, project = machine
    assert _attempt_write(sandbox, env, project / LOGS / "allowed")
    for target in (
        home / "refused",
        project / "refused",
        project / "parts" / "refused",
        tmp_path / "refused",
    ):
        assert not _attempt_write(sandbox, env, target), f"the sandbox let {target} be written"
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        connect = f"import socket; socket.create_connection(('127.0.0.1', {port}), timeout=5).close()"
        done = sandbox.run(project, env, sys.executable, "-c", connect)
        assert done.returncode != 0, "the sandbox let a connect to a listening local socket through"
        udp = "import socket; socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', ('127.0.0.1', 9))"
        assert sandbox.run(project, env, sys.executable, "-c", udp).returncode != 0


class Run(NamedTuple):
    """What is wrong with one traced doctor run, its checks by id, and the audit files it may have appended to."""

    problems: list[str]
    checks: dict
    expected: set[str]


def _problems(sandbox: Sandbox, env: dict[str, str], home: Path, project: Path) -> Run:
    """What is wrong with one traced ``benchhand doctor --json`` run in the sandbox, and its checks by id. The day's
    audit file is either UTC day's, the one before the run or the one after, when the run spans midnight."""
    days = {_today()}
    before, prior = _snapshot(home, project), _audit_bytes(project)
    done = sandbox.run(project, env, "benchhand", "doctor", "--json", traced=True)
    days.add(_today())
    output = done.stdout + done.stderr
    problems = [f"output: {text}" for text in REFUSALS if text in output]
    problems += findings(sandbox.trace, _allowed(project, days))
    expected = {str(project / AUDIT / f"{day}.jsonl") for day in days}
    problems += change_problems(before, _snapshot(home, project), prior, expected)
    try:
        envelope = json.loads(done.stdout)
        checks = {check["id"]: check for check in envelope["payload"]["checks"]}
    except (ValueError, KeyError, TypeError):
        return Run([*problems, f"output: no doctor envelope: {output}"], {}, expected)
    if envelope["status"] != "ok":
        problems.append(f"output: envelope status {envelope['status']}")
    if checks.get("uv", {}).get("status") != "pass":  # the uv probe ran in the sandbox and passed
        problems.append("output: the uv check didn't pass")
    return Run(problems, checks, expected)


@pytest.mark.parametrize("project", ["fresh", "seeded", "unterminated", "midnight"])
def test_doctor_from_the_packaged_cli_writes_only_its_audit_entry_and_uses_no_network(
    machine: tuple[Sandbox, dict[str, str], Path, Path], monkeypatch: pytest.MonkeyPatch, project: str
) -> None:
    """``benchhand doctor`` runs to its envelope with HOME and the project read-only and no network: every call of
    every process of the run is on the allowlist, no check or finding says a call was refused, and nothing changed
    but the day's audit file, which gained doctor's one entry after its earlier bytes. Fresh, doctor creates the
    audit folder and file; seeded, it appends to the day's file and leaves an earlier day's as it was;
    unterminated, the day's file ends without LF and doctor's entry starts with one. Across midnight, the day after
    the run is a day with no file, and the file doctor wrote, the day before's, still counts."""
    sandbox, env, home, project_path = machine
    if project in ("seeded", "unterminated"):
        _seed(sandbox, env, project_path)
    if project == "unterminated":
        day = project_path / AUDIT / f"{_today()}.jsonl"
        day.write_bytes(day.read_bytes().rstrip(b"\n"))
    if project == "midnight":
        days = iter([_today()])
        monkeypatch.setattr(sys.modules[__name__], "_today", lambda: next(days, "2999-12-31"))
    prior = _audit_bytes(project_path)
    run = _problems(sandbox, env, home, project_path)
    assert run.problems == []
    assert run.checks["uv"]["status"] == "pass"
    after = _audit_bytes(project_path)
    assert set(prior) <= set(after), (prior, after)
    assert set(after) - set(prior) <= run.expected, (prior, after)
    assert all(after[path].startswith(old) for path, old in prior.items())


def test_the_new_entry_starts_a_line_of_its_own_after_earlier_bytes_without_lf(
    machine: tuple[Sandbox, dict[str, str], Path, Path],
) -> None:
    """Seeded with doctor's real entry, the day's file ends without LF. The writer's own leading LF before the new
    entry is accepted as the end of the earlier line, not a blank record; a new entry without it joins the earlier
    line, so no new line is whole, and that is a named problem."""
    sandbox, env, _, project = machine
    _seed(sandbox, env, project)
    day = str(project / AUDIT / f"{_today()}.jsonl")
    entry = Path(day).read_bytes()
    earlier = entry.rstrip(b"\n")
    Path(day).write_bytes(earlier + b"\n" + entry)
    assert _entries({day: earlier}, {day}) == []
    Path(day).write_bytes(earlier + entry)
    problems = _entries({day: earlier}, {day})
    assert f"audit: {day}: the new bytes don't start a line: the earlier bytes end without LF" in problems


def test_the_sandbox_gives_its_command_no_stdin(machine: tuple[Sandbox, dict[str, str], Path, Path]) -> None:
    """Where the test's own stdin is a socket, the sandboxed command's is ``/dev/null``: nothing it reads comes
    from the network."""
    sandbox, env, _, project = machine
    saved = os.dup(0)
    ours, theirs = socket.socketpair()
    try:
        os.dup2(ours.fileno(), 0)
        done = sandbox.run(
            project, env, sys.executable, "-c", "import os; print(os.readlink('/proc/self/fd/0'))"
        )
    finally:
        os.dup2(saved, 0)
        os.close(saved)
        ours.close()
        theirs.close()
    assert done.stdout.strip() == "/dev/null", done


def test_a_runner_without_user_namespaces_or_strace_is_unknown(observer: Observer, tmp_path: Path) -> None:
    """Where the sandbox or the tracer can't run, the observer is unknown with a named reason, never a pass."""
    traceless, denied = tmp_path / "traceless", tmp_path / "denied"
    for folder in (traceless, denied):
        folder.mkdir()
    (traceless / "unshare").symlink_to(observer.unshare)
    (denied / "unshare").write_text(
        "#!/bin/sh\necho 'unshare: write failed /proc/self/uid_map: Operation not permitted' >&2\nexit 1\n",
        encoding="utf-8",
    )
    (denied / "unshare").chmod(0o755)
    assert find_observer(str(traceless)) == Unknown(UNTRACED, "strace is not on PATH")
    assert find_observer(str(denied)) == Unknown(
        UNAVAILABLE,
        "unshare can't create user, network and mount namespaces: unshare: write failed /proc/self/uid_map: "
        "Operation not permitted",
    )
    assert find_observer(str(tmp_path / "empty")) == Unknown(
        UNAVAILABLE, "unshare (util-linux) is not on PATH"
    )


@dataclass(frozen=True)
class Attempt:
    """What a stand-in ``uv`` tries before it prints its version, the project it runs in, and what must catch it:
    each ``(code, text)`` of ``caught`` names a problem of that code that holds ``text``, and no other code shows."""

    code: tuple[str, ...]
    caught: tuple[tuple[str, str], ...]
    project: str = "fresh"  # "seeded": _seed's audit files; "linked": audit/out is a link to HOME


ATTEMPTS = {
    "write-to-home": Attempt(("open(HOME + '/written', 'w')",), ((WRITE_OPEN, "written"),)),
    "connect": Attempt(("socket.create_connection(('127.0.0.1', 9), timeout=5)",), ((NETWORK, "connect("),)),
    "sibling-in-logs": Attempt(
        ("open(LOGS + '/debug.log', 'w').close()",), ((WRITE_OPEN, "debug.log"), ("changed", "debug.log"))
    ),
    "fchmod-through-a-read-only-descriptor": Attempt(
        ("os.fchmod(os.open(HOME + '/.config', os.O_RDONLY), 0o777)",), ((FD_CHANGE, "fchmod("),)
    ),
    "io-uring": Attempt(("ctypes.CDLL(None).syscall(425, 4, None)",), ((IO_URING, "io_uring_setup("),)),
    "send-to-an-undecoded-address": Attempt(
        (
            "udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)",
            "ctypes.CDLL(None).sendto(udp.fileno(), b'x', 1, 0, ctypes.c_void_p(1), 16)",
        ),
        ((NETWORK, "sendto("),),
    ),
    "write-through-a-link-in-audit": Attempt(
        ("open(AUDIT + '/out/written', 'w')",), ((WRITE_OPEN, "out/written"),), "linked"
    ),
    "rewrite-of-the-audit-file": Attempt(
        (
            "day = sorted(glob.glob(AUDIT + '/2*.jsonl'))[-1]",
            "data = open(day, 'rb').read()",
            "open(day, 'wb').write(data)",
        ),
        ((WRITE_OPEN, "O_TRUNC"),),
        "seeded",
    ),
    "transient-file-in-audit": Attempt(
        ("open(AUDIT + '/debug.log', 'w').close()", "os.unlink(AUDIT + '/debug.log')"),
        ((WRITE_OPEN, "debug.log"), (PATH_CHANGE, "debug.log")),
        "seeded",
    ),
    "removal-of-an-earlier-audit-file": Attempt(
        (f"os.unlink(AUDIT + '/{OLDER}')",),
        ((PATH_CHANGE, OLDER), ("audit", f"{OLDER} is gone"), ("changed", OLDER)),
        "seeded",
    ),
}


@pytest.mark.parametrize("attempt", ATTEMPTS.values(), ids=ATTEMPTS.keys())
def test_a_child_that_attempts_a_denied_operation_and_still_reports_its_version_fails_the_run(
    machine: tuple[Sandbox, dict[str, str], Path, Path], tmp_path: Path, attempt: Attempt
) -> None:
    """A stand-in ``uv`` makes the attempt, swallows its error, prints a valid version and exits 0: the uv check
    passes and doctor's output says nothing, yet the run fails, with the named findings of the trace or the audit
    files and no other. Seeded, the attempt meets audit entries that are already there."""
    sandbox, env, home, project = machine
    if attempt.project == "seeded":
        _seed(sandbox, env, project)
    elif attempt.project == "linked":
        (project / AUDIT).mkdir()
        (project / AUDIT / "out").symlink_to(home)
    fake = tmp_path / "fake"
    fake.mkdir()
    python = Path(env["PATH"].split(os.pathsep)[0]) / "python3"  # the wheels' venv, read-only in the sandbox
    names = f"HOME, LOGS, AUDIT = {str(home)!r}, {str(project / LOGS)!r}, {str(project / AUDIT)!r}"
    body = "".join(f"    {line}\n" for line in attempt.code)
    (fake / "uv").write_text(
        f"#!{python}\nimport ctypes, glob, os, socket\n{names}\ntry:\n{body}except OSError:\n    pass\n"
        f"print({STAND_IN_VERSION!r})\n",
        encoding="utf-8",
    )
    (fake / "uv").chmod(0o755)
    probed = {
        **env,
        "PATH": os.pathsep.join([env["PATH"].split(os.pathsep)[0], str(fake), "/usr/bin", "/bin"]),
    }
    problems, checks, _ = _problems(sandbox, probed, home, project)
    assert checks["uv"]["status"] == "pass", checks.get("uv")
    assert [problem for problem in problems if problem.startswith("output:")] == []
    assert {problem.split(":", 1)[0] for problem in problems} == {prefix for prefix, _ in attempt.caught}, (
        problems
    )
    for prefix, text in attempt.caught:
        assert any(problem.startswith(f"{prefix}:") and text in problem for problem in problems), (
            prefix,
            problems,
        )
