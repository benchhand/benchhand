# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release gate: the packaged CLI's ``doctor`` in a sandbox that writes nothing and reaches no network (spec 009,
research R13, SC-003; bead bhn-goo6z). The release gate runs it as `pytest -m doctor_sandbox`.

``benchhand doctor`` runs from the installed wheels (tests/_rc_wheels.py: with BENCHHAND_RC_DIST set, the release's
own), with its children, ``uv --version`` and any provider probe, in a sandbox on Linux: ``unshare`` gives the run
its own user, network and mount namespaces. The network namespace is empty, so every connect fails. Every mount is
remounted read-only, HOME and the project among them, except the project's ``.benchhand/logs`` folder, the one place
the chain's audit entry goes, and a scratch folder for the trace.

Inside the sandbox ``strace -f`` follows doctor and every process it starts (research R13), so an attempt the
sandbox refused still shows when the process that made it hides the error. The run fails on any write-open, create,
rename, unlink or other change of a path outside the audit folder, and on any connect or addressed send. The test
also fails on a refused call in doctor's output, on a changed file or folder anywhere under HOME or the project, the
logs folder included, except an append of audit entries to the audit JSONL, and on any audit entry but the one of
``env.doctor``. Before that the sandbox proves itself: a write to HOME, to the project and to a scratch folder fails,
a write to the logs folder succeeds, and a connect to a listening local socket fails.

A runner that can't observe the run never passes it. Without ``unshare``, or where user namespaces are denied, the
run is unknown with ``doctor.sandbox.unavailable``; without a working ``strace``, and on macOS, whose
``sandbox-exec`` has no tracer here, it is unknown with ``doctor.sandbox.untraced``. Unknown is exit
``UNKNOWN_EXIT`` with a ``release-gate unknown:`` line, which the gate reports incomplete (release_gate/gate.py).
Under pytest-xdist, which the gate never uses, it is a skip instead.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import pytest
from _rc_wheels import install_wheels
from benchhand_contracts import AuditEntry
from release_gate.gate import UNKNOWN_EXIT, UNKNOWN_MARK, UNKNOWN_REASONS

pytestmark = [pytest.mark.doctor_sandbox]

LOGS = Path(".benchhand") / "logs"
"""The project's logs zone, the one writable folder of the project (spec 003's layout, spec 011 FR-045)."""
AUDIT = LOGS / "audit"
"""The audit folder in it: the one place doctor may change, by appending audit entries to its JSONL."""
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

# What strace shows: `name(args) = result`, a dirfd as `AT_FDCWD</cwd>` or `3</dir>` with -y, and a path as a
# quoted string with -s long enough that none is cut.
_CALL = re.compile(r"^(?P<name>\w+)\((?P<args>.*)\)\s+=\s+(?P<result>.*)$")
_PATH = re.compile(r'(?:(?:AT_FDCWD|\d+)<(?P<dir>[^>]*)>,\s*)?"(?P<path>(?:[^"\\]|\\.)*)"')
_OPENS = {"open", "openat", "openat2", "creat"}
_WRITE_FLAGS = ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND", "O_TMPFILE")
_CHANGES = {
    "mkdir", "mkdirat", "mknod", "mknodat", "rename", "renameat", "renameat2", "unlink", "unlinkat", "rmdir",
    "link", "linkat", "symlink", "symlinkat", "truncate", "chmod", "fchmodat", "fchmodat2", "chown", "lchown",
    "fchownat", "utime", "utimes", "utimensat", "futimesat", "setxattr", "lsetxattr", "removexattr",
    "lremovexattr", "setxattrat", "removexattrat",
}  # fmt: skip
_SENDS = {"sendto", "sendmsg", "sendmmsg"}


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
    traced = [*namespaces, strace, "-f", "-qq", "-o", "/dev/null", "--", "true"]
    done = subprocess.run(traced, capture_output=True, text=True, check=False, timeout=30)  # noqa: S603
    if done.returncode != 0:
        return Unknown(UNTRACED, f"strace can't trace in the sandbox: {_tail(done)}")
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
    if os.environ.get(
        "PYTEST_XDIST_WORKER"
    ):  # a worker can't end the session; the gate never runs under xdist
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
        tracer = [self.found.strace, "-ff", "-qq", "-y", "-s", "65535", "-e", "trace=%file,%network"]
        tracer += ["-o", str(self.trace / "call"), "--"]
        argv = [*self.prefix, *(tracer if traced else []), *map(str, command)]
        return subprocess.run(  # noqa: S603 - a fixed argv, never a shell.
            argv, cwd=cwd, env=env, capture_output=True, text=True, check=False, timeout=180
        )


def _paths(args: str, cwd: Path) -> list[Path]:
    """The paths a call names, each resolved against its dirfd or ``cwd``."""
    found = []
    for match in _PATH.finditer(args):
        name = match["path"].encode("latin-1", "backslashreplace").decode("unicode_escape")
        found.append(Path(os.path.normpath(Path(match["dir"] or cwd, name))))
    return found


def _denied(line: str, cwd: Path, allowed: Sequence[Path]) -> bool:
    """Whether one strace line is an operation doctor must not attempt: a connect or addressed send, or a write-open
    or change of a path that isn't under ``allowed``. Whether the call succeeded doesn't matter."""
    call = _CALL.match(line)
    if call is None:
        return False
    name, args = call["name"], call["args"]
    if name == "connect" or (name in _SENDS and "sa_family=" in args):
        return True
    flags = _PATH.sub('""', args)
    writes = name in _CHANGES or (
        name in _OPENS and (name == "creat" or any(f in flags for f in _WRITE_FLAGS))
    )
    return writes and not all(any(path.is_relative_to(ok) for ok in allowed) for path in _paths(args, cwd))


def _traced_denials(trace: Path, cwd: Path, allowed: Sequence[Path]) -> list[str]:
    logs = sorted(trace.glob("call.*"))
    if not logs:
        return ["trace: strace wrote no log"]
    lines = (line for log in logs for line in log.read_text(encoding="utf-8", errors="replace").splitlines())
    return [f"trace: {line}" for line in lines if _denied(line, cwd, allowed)]


def _snapshot(*roots: Path) -> dict[str, tuple[int, int]]:
    """Each file and folder under ``roots``: a file's size and modification time, a folder as ``(-1, 0)``."""
    found: dict[str, tuple[int, int]] = {}
    for root in roots:
        for current, folders, names in os.walk(root):
            found |= {str(Path(current, folder)): (-1, 0) for folder in folders}
            for name in names:
                stat = Path(current, name).lstat()
                found[str(Path(current, name))] = (stat.st_size, stat.st_mtime_ns)
    return found


def _audit_lines(project: Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in sorted((project / AUDIT).glob("*.jsonl"))}


def _change_problems(
    before: dict[str, tuple[int, int]],
    after: dict[str, tuple[int, int]],
    audit: dict[str, bytes],
    project: Path,
) -> list[str]:
    """What changed under HOME and the project but the audit folder and appends to its JSONL, and audit lines that
    aren't the one entry of ``env.doctor``."""
    changed = {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}
    folder = project / AUDIT
    exempt = {str(folder)} | {
        path for path in changed if Path(path).parent == folder and path.endswith(".jsonl")
    }
    problems = [f"changed: {path}" for path in sorted(changed - exempt)]
    added: list[bytes] = []
    for path, now in _audit_lines(project).items():
        old = audit.get(path, b"")
        if not now.startswith(old):
            problems.append(f"changed: {path} was rewritten, not appended to")
        added += now[len(old) :].splitlines()
    try:
        entries = [json.loads(line) for line in added]
        for entry in entries:
            AuditEntry.model_validate(entry)
    except ValueError as err:
        return [*problems, f"audit: a new line isn't an audit entry: {err}"]
    if [entry["tool"] for entry in entries] != ["env.doctor"]:
        problems.append(f"audit: {len(entries)} new entries, not the one of env.doctor")
    return problems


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
        project / "design",
        project / LOGS,
        tmp_path / "trace",
    ):
        folder.mkdir(parents=True)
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


def test_the_sandbox_refuses_every_write_but_the_logs_and_every_connect(
    machine: tuple[Sandbox, dict[str, str], Path, Path], tmp_path: Path
) -> None:
    """The observer proves itself (research R13): each probe below is what doctor must never do."""
    sandbox, env, home, project = machine
    assert _attempt_write(sandbox, env, project / LOGS / "allowed")
    for target in (
        home / "refused",
        project / "refused",
        project / "design" / "refused",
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


def _problems(sandbox: Sandbox, env: dict[str, str], home: Path, project: Path) -> tuple[list[str], dict]:
    """What is wrong with one traced ``benchhand doctor --json`` run in the sandbox, and its checks by id."""
    before, audit = _snapshot(home, project), _audit_lines(project)
    done = sandbox.run(project, env, "benchhand", "doctor", "--json", traced=True)
    output = done.stdout + done.stderr
    problems = [f"output: {text}" for text in REFUSALS if text in output]
    problems += _traced_denials(sandbox.trace, project, [project / AUDIT, Path("/dev/null")])
    problems += _change_problems(before, _snapshot(home, project), audit, project)
    try:
        envelope = json.loads(done.stdout)
        checks = {check["id"]: check for check in envelope["payload"]["checks"]}
    except (ValueError, KeyError, TypeError):
        return [*problems, f"output: no doctor envelope: {output}"], {}
    if envelope["status"] != "ok":
        problems.append(f"output: envelope status {envelope['status']}")
    if checks.get("uv", {}).get("status") != "pass":  # the uv probe ran in the sandbox and passed
        problems.append("output: the uv check didn't pass")
    return problems, checks


def test_doctor_from_the_packaged_cli_writes_only_its_audit_entry_and_uses_no_network(
    machine: tuple[Sandbox, dict[str, str], Path, Path],
) -> None:
    """``benchhand doctor`` runs to its envelope with HOME and the project read-only and no network: no process of
    the run tried a write or a connect, no check or finding says a call was refused, nothing changed but the audit
    JSONL, and its one new line is doctor's audit entry."""
    sandbox, env, home, project = machine
    problems, checks = _problems(sandbox, env, home, project)
    assert problems == []
    assert checks["uv"]["status"] == "pass"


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


@pytest.mark.skipif(
    shutil.which("strace") is None, reason="the stand-in's hidden attempt shows only to strace"
)
@pytest.mark.parametrize(
    ("attempt", "kind", "names"),
    [
        ("open({home!r} + '/written', 'w')", "trace", "written"),
        ("socket.create_connection(('127.0.0.1', 9), timeout=5)", "trace", "connect("),
        ("open({logs!r} + '/debug.log', 'w').close()", "changed", "debug.log"),
    ],
    ids=["write-to-home", "connect", "sibling-in-logs"],
)
def test_a_child_that_attempts_a_denied_operation_and_still_reports_its_version_fails_the_run(
    machine: tuple[Sandbox, dict[str, str], Path, Path], tmp_path: Path, attempt: str, kind: str, names: str
) -> None:
    """A stand-in ``uv`` makes the attempt, swallows its error, prints a valid version and exits 0: the uv check
    passes and doctor's output says nothing, yet the run fails, on the trace or on a file beside the audit."""
    sandbox, env, home, project = machine
    fake = tmp_path / "fake"
    fake.mkdir()
    code = attempt.format(home=str(home), logs=str(project / LOGS))
    (fake / "uv").write_text(
        f'#!/bin/sh\npython3 -c "import socket\ntry:\n    {code}\nexcept OSError:\n    pass"\n'
        f'echo "{STAND_IN_VERSION}"\n',
        encoding="utf-8",
    )
    (fake / "uv").chmod(0o755)
    probed = {
        **env,
        "PATH": os.pathsep.join([env["PATH"].split(os.pathsep)[0], str(fake), "/usr/bin", "/bin"]),
    }
    problems, checks = _problems(sandbox, probed, home, project)
    assert checks["uv"]["status"] == "pass", checks.get("uv")
    assert [problem for problem in problems if problem.startswith("output:")] == []
    assert any(problem.startswith(f"{kind}:") and names in problem for problem in problems), problems
