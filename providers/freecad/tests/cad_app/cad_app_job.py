# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job script of the test-only ``cad-app`` hooks (spec 015, FR-056): what a stand-in FreeCAD job does.

The stand-in ``freecadcmd`` runs it as a FreeCAD job script, and it hands its body to the real ``job_main.main``.
``input.mode`` picks what the job does: a plain result, a listed artifact, a result and then a lingering helper, a
result of another run, a partial, FIFO or oversized result written straight to the result path, a crash, noise on
both output streams, or a wait until cancelled. The modes that break the result's rules write it themselves and end
the process, so ``job_main`` writes nothing after them.
"""

from __future__ import annotations

import hashlib
import json
import os
import resource
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from benchhand_cad_app_freecad.job_main import JOB_SPEC_VARIABLE, main, result_of, write_result
from benchhand_cad_app_freecad.runner import RESULT_MAX_BYTES
from benchhand_contracts.models.provider.freecad_job_schema import JobSpec
from benchhand_contracts.models.provider.protocol_schema import HookResultBase

REPORTED = (
    "PYTHONPATH",
    "PYTHONSTARTUP",
    "PYTHONDONTWRITEBYTECODE",
    "FREECADCMD",
    "FREECAD_USER_HOME",
    "FREECAD_USER_DATA",
    "FREECAD_USER_TEMP",
    "TMPDIR",
    "QT_QPA_PLATFORM",
    JOB_SPEC_VARIABLE,
)
NOISE = ("FreeCAD says hello on stdout. " * 64 + "\n") * 512
"""About 1 MiB: more than a pipe holds, so a job that nobody drains would block."""


def passed(
    output: dict[str, Any] | None = None, artifacts: list[dict[str, Any]] | None = None
) -> HookResultBase:
    return HookResultBase.model_validate(
        {"coverage": {"status": "pass"}, "artifacts": artifacts or [], "output": output or {"mode": "ok"}}
    )


def alive(pid: int) -> bool:
    """Whether ``pid`` runs; a zombie that its parent hasn't reaped yet doesn't."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return bool(state.stdout.strip()) and not state.stdout.strip().startswith("Z")


def hang() -> None:
    while True:
        time.sleep(0.1)


def exit_now() -> None:
    """End the job here, so ``job_main`` writes no result of its own after a mode that wrote one itself."""
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


def write_raw(spec: JobSpec, data: bytes) -> None:
    """Write ``data`` at the result path in place, not atomically, as a job that breaks FR-028 would."""
    with open(spec.result_path, "wb") as handle:
        handle.write(data)


def ok(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    return passed()


def artifact(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    data = b"%PDF-1.7 a test drawing\n"
    path = Path(spec.params.out_dir) / "drawing.pdf"
    path.write_bytes(data)
    listed = {
        "path": str(path),
        "mediaType": "application/pdf",
        "role": "drawing",
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    scratch = str(Path(os.environ[JOB_SPEC_VARIABLE]).parent)
    return passed({"mode": "artifact", "scratch": scratch, "cwd": os.getcwd()}, [listed])


def linger(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    """Start a helper, write the result with both pids, then keep running past it: the runner must reap both."""
    helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    write_result(Path(spec.result_path), result_of(spec, passed({"pids": [os.getpid(), helper.pid]})))
    hang()
    raise AssertionError("unreachable")


def slow(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    """Note this job's pid in ``outDir`` and run until the group is ended."""
    note = Path(spec.params.out_dir) / "pid.txt"
    note.with_suffix(".tmp").write_text(str(os.getpid()))
    note.with_suffix(".tmp").rename(note)
    hang()
    raise AssertionError("unreachable")


def hold(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    """Create the file ``started`` names, outside ``outDir``, which a passing result mustn't leave files in, and
    pass once the file ``release`` names exists."""
    Path(given["started"]).touch()
    release = Path(given["release"])
    while not release.exists():
        time.sleep(0.02)
    return passed({"mode": "hold"})


def await_gone(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    """Wait until the sibling job that ``pid_file`` names has started and then ended, then pass."""
    note = Path(given["pid_file"])
    while not note.exists():
        time.sleep(0.02)
    sibling = int(note.read_text())
    while alive(sibling):
        time.sleep(0.02)
    return passed({"mode": "await-gone", "sibling": sibling, "pid": os.getpid()})


def stale(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    document = {
        "run_id": "an-earlier-run",
        "status": "ok",
        "result": {"coverage": {"status": "pass"}, "artifacts": []},
    }
    write_raw(spec, json.dumps(document).encode())
    exit_now()
    raise AssertionError("unreachable")


def invalid(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    write_raw(spec, json.dumps({"run_id": spec.run_id, "status": "ok"}).encode())
    exit_now()
    raise AssertionError("unreachable")


def partial(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    write_raw(spec, b'{"run_id": "' + spec.run_id.encode()[:8])
    exit_now()
    raise AssertionError("unreachable")


def fifo(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    os.mkfifo(spec.result_path)
    exit_now()
    raise AssertionError("unreachable")


def oversized(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    """A complete, valid result padded with spaces past the runner's cap, written in place. The runner may read it
    part way, valid and under the cap, and stop the job then; ``SIGTERM`` waits until the write is done, so the job
    always leaves the whole oversized result."""
    document = {
        "run_id": spec.run_id,
        "status": "ok",
        "result": {"coverage": {"status": "pass"}, "artifacts": []},
    }
    body = json.dumps(document).encode()
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    write_raw(spec, body + b" " * (RESULT_MAX_BYTES + 1 - len(body)))
    exit_now()
    raise AssertionError("unreachable")


def segfault(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))  # no core file to write, which only slows the test
    os.kill(os.getpid(), signal.SIGSEGV)
    hang()
    raise AssertionError("unreachable")


def noisy(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    """Write about 1 MiB to each output stream, then go on as ``then`` says."""
    sys.stdout.write(NOISE)
    sys.stdout.flush()
    sys.stderr.write(NOISE)
    sys.stderr.flush()
    return MODES[given.get("then", "ok")](spec, given)


def environment(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    stdin = os.fstat(0)
    null = os.stat(os.devnull)
    return passed(
        {
            "mode": "environment",
            "env": {name: os.environ.get(name) for name in REPORTED},
            "cwd": os.getcwd(),
            "stdin_is_null": (stdin.st_dev, stdin.st_ino) == (null.st_dev, null.st_ino),
            "scratch": str(Path(os.environ[JOB_SPEC_VARIABLE]).parent),
        }
    )


def imports(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    """Import ``env_marker`` from the environment's ``site/`` and ``addon_marker`` from its ``Mod/Marker/``, as FreeCAD
    imports an addon of its data folder's ``Mod/``, and say which environment each came from."""
    sys.path.insert(0, str(Path(os.environ["FREECAD_USER_DATA"]) / "Mod" / "Marker"))
    import addon_marker  # noqa: PLC0415 - the module is the environment's, found by the job's own path
    import env_marker  # noqa: PLC0415

    return passed(
        {
            "mode": "imports",
            "site": {"who": env_marker.WHO, "file": env_marker.__file__},
            "addon": {"who": addon_marker.WHO, "file": addon_marker.__file__},
            "dont_write_bytecode": sys.dont_write_bytecode,
        }
    )


def outside(spec: JobSpec, given: dict[str, Any]) -> HookResultBase:
    return HookResultBase.model_validate(
        {
            "coverage": {"status": "unknown", "reason": "this input is outside the test hook's coverage"},
            "artifacts": [],
        }
    )


MODES: dict[str, Callable[[JobSpec, dict[str, Any]], HookResultBase]] = {
    "ok": ok,
    "overlap": ok,
    "artifact": artifact,
    "linger": linger,
    "slow": slow,
    "hold": hold,
    "await-gone": await_gone,
    "stale": stale,
    "invalid": invalid,
    "partial": partial,
    "fifo": fifo,
    "oversized": oversized,
    "segfault": segfault,
    "noisy": noisy,
    "environment": environment,
    "imports": imports,
    "outside": outside,
}


def body(spec: JobSpec) -> HookResultBase:
    given = spec.params.input
    return MODES[str(given.get("mode", "ok"))](spec, given)


if __name__ == "__main__":
    sys.exit(main(body))
