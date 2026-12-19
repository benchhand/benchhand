# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release gate: the packaged CLI's ``doctor`` in a sandbox that writes nothing and reaches no network (spec 009,
research R13, SC-003; bead bhn-goo6z). The release gate runs it as `pytest -m doctor_sandbox`.

``benchhand doctor`` runs from the installed wheels (tests/_rc_wheels.py: with BENCHHAND_RC_DIST set, the release's
own), with its children, ``uv --version`` and any provider probe, under a sandbox:

- Linux: ``unshare`` gives the run its own user, network and mount namespaces. The network namespace is empty, so
  every connect fails. Every mount is remounted read-only, HOME and the project among them, except the project's
  ``.benchhand/logs`` folder, the one place the chain's audit entry goes (research R13).
- macOS: ``sandbox-exec`` with a profile that denies every file write but those under that folder, and all network.
- Anywhere else, or where the sandbox can't be set up, the test fails: a gate that can't prove it never passes.

A write the sandbox refuses is an ``EROFS`` or ``EACCES`` that doctor reports as an ``unknown`` check or an
``audit.*`` finding, so the test fails on any such text in the run's output, on a changed file outside the logs
folder, and on a changed or missing audit entry. Before each run the sandbox proves itself: a write to HOME, to the
project and to a scratch folder fails, a write to the logs folder succeeds, and a connect to a listening local
socket fails. A sandbox that doesn't hold fails the test rather than pass doctor unobserved.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from _rc_wheels import UV, install_wheels

pytestmark = [pytest.mark.doctor_sandbox, pytest.mark.skipif(UV is None, reason="needs uv")]

LOGS = Path(".benchhand") / "logs"
"""The project's logs zone, the one writable folder (spec 003's layout, spec 011 FR-045)."""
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

# On Linux the sandbox's own script: the writable folder gets a mount of its own first, which stays writable; then
# every other mount is made read-only, longest path first so a mount under another is never missed. A mount that
# can't be remounted (a special file system) is left, and the preflight below proves the ones that matter.
_LINUX_SCRIPT = """
set -eu
writable=$1
shift
mount --bind "$writable" "$writable"
awk '{print length($5), $5}' /proc/self/mountinfo | sort -rn | cut -d' ' -f2- | while IFS= read -r point; do
  case "$point" in "$writable"|"$writable"/*) continue ;; esac
  mount -o remount,bind,ro "$point" 2>/dev/null || true
done
exec "$@"
"""


def _macos_profile(writable: Path) -> str:
    folder = str(writable.resolve())
    return (
        "(version 1)(allow default)(deny file-write*)(deny network*)"
        f'(allow file-write* (subpath "{folder}") (literal "/dev/null") (literal "/dev/dtracehelper"))'
    )


class Sandbox:
    """A way to run a command with no write outside ``writable`` and no network."""

    def __init__(self, prefix: Sequence[str], writable: Path) -> None:
        self.prefix = list(prefix)
        self.writable = writable

    def run(
        self, cwd: Path, env: dict[str, str], *command: str | Path, timeout: float = 120
    ) -> subprocess.CompletedProcess[str]:
        argv = [*self.prefix, *map(str, command)]
        return subprocess.run(  # noqa: S603 - a fixed argv, never a shell.
            argv, cwd=cwd, env=env, capture_output=True, text=True, check=False, timeout=timeout
        )


def _sandbox(writable: Path) -> Sandbox:
    if sys.platform.startswith("linux"):
        unshare = shutil.which("unshare")
        if unshare is None:
            pytest.fail("the release gate needs `unshare` (util-linux) to sandbox doctor")
        prefix = [
            unshare,
            "--map-root-user",
            "--net",
            "--mount",
            "--propagation",
            "private",
            "sh",
            "-c",
            _LINUX_SCRIPT,
            "sandbox",
            str(writable),
        ]
        return Sandbox(prefix, writable)
    if sys.platform == "darwin":
        exec_ = shutil.which("sandbox-exec")
        if exec_ is None:
            pytest.fail("the release gate needs `sandbox-exec` to sandbox doctor")
        return Sandbox([exec_, "-p", _macos_profile(writable)], writable)
    return pytest.fail(f"the release gate has no sandbox for {sys.platform}")


def _snapshot(*roots: Path, skip: Path) -> dict[str, tuple[int, int]]:
    """Each file of ``roots`` that isn't under ``skip``: its path, size and modification time."""
    found: dict[str, tuple[int, int]] = {}
    for root in roots:
        for current, folders, names in os.walk(root):
            folders[:] = [folder for folder in folders if Path(current, folder) != skip]
            for name in names:
                path = Path(current, name)
                stat = path.lstat()
                found[str(path)] = (stat.st_size, stat.st_mtime_ns)
    return found


def _attempt_write(sandbox: Sandbox, env: dict[str, str], target: Path) -> bool:
    """Whether a write to ``target`` from inside the sandbox leaves the file."""
    done = sandbox.run(target.parent, env, sys.executable, "-c", f"open({str(target)!r}, 'w').close()")
    return done.returncode == 0 and target.exists()


@pytest.fixture(scope="module")
def venv(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A fresh venv holding every workspace wheel: the release's, or ones built from this checkout."""
    return install_wheels(tmp_path_factory.mktemp("doctor-sandbox-wheels"))


@pytest.fixture
def machine(tmp_path: Path, venv: Path) -> Iterator[tuple[Sandbox, dict[str, str], Path, Path]]:
    """The sandbox, the environment, HOME and the project. HOME and the project are read-only in the sandbox; the
    project's logs folder is not."""
    home = tmp_path / "home"
    project = tmp_path / "project"
    for folder in (
        home / ".config",
        home / ".local" / "state",
        home / ".cache",
        project / "design",
        project / LOGS,
    ):
        folder.mkdir(parents=True)
    uv = shutil.which("uv")
    assert uv is not None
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
    yield _sandbox(project / LOGS), env, home, project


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


def _problems(sandbox: Sandbox, env: dict[str, str], home: Path, project: Path) -> list[str]:
    """What is wrong with one ``benchhand doctor --json`` run in the sandbox: a refused call in its output, a missing
    envelope, a probe that didn't pass, a changed file outside the logs folder or no audit entry."""
    before = _snapshot(home, project, skip=project / LOGS)
    done = sandbox.run(project, env, "benchhand", "doctor", "--json")
    output = done.stdout + done.stderr
    problems = [f"output has {text}" for text in REFUSALS if text in output]
    try:
        envelope = json.loads(done.stdout)
        checks = {check["id"]: check for check in envelope["payload"]["checks"]}
    except (ValueError, KeyError, TypeError):
        return [*problems, f"no doctor envelope: {output}"]
    if envelope["status"] != "ok":
        problems.append(f"envelope status {envelope['status']}")
    if checks.get("uv", {}).get("status") != "pass":  # the real uv ran its probe in the sandbox
        problems.append("the uv check didn't pass")
    if _snapshot(home, project, skip=project / LOGS) != before:
        problems.append("a file outside the logs folder changed")
    audit = sorted((project / LOGS / "audit").glob("*.jsonl"))
    entries = [json.loads(line) for file in audit for line in file.read_text(encoding="utf-8").splitlines()]
    if [entry["tool"] for entry in entries] != ["env.doctor"]:
        problems.append(f"the audit holds {len(entries)} entries, not the one of env.doctor")
    return problems


def test_doctor_from_the_packaged_cli_writes_only_its_audit_entry_and_uses_no_network(
    machine: tuple[Sandbox, dict[str, str], Path, Path],
) -> None:
    """``benchhand doctor`` runs to its envelope with HOME and the project read-only and no network: no check or
    finding says a call was refused, nothing changed outside the logs folder, and the audit entry is there."""
    sandbox, env, home, project = machine
    assert _problems(sandbox, env, home, project) == []


def test_a_probe_that_writes_or_connects_fails_the_run(
    machine: tuple[Sandbox, dict[str, str], Path, Path], tmp_path: Path
) -> None:
    """The check has teeth: a ``uv`` that writes to HOME, and one that connects out, each make the run a failure."""
    sandbox, env, home, project = machine
    fake = tmp_path / "fake"
    fake.mkdir()
    uv = fake / "uv"
    for body in (
        f': > "{home}/written"',
        "exec python3 -c \"import socket; socket.create_connection(('127.0.0.1', 9))\"",
    ):
        uv.write_text(f'#!/bin/sh\n{body}\necho "uv 0.9.7"\n', encoding="utf-8")
        uv.chmod(0o755)
        probed = {
            **env,
            "PATH": os.pathsep.join([env["PATH"].split(os.pathsep)[0], str(fake), "/usr/bin", "/bin"]),
        }
        assert _problems(sandbox, probed, home, project), body
