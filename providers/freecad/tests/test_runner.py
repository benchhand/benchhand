# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runner's result rules on their own (spec 015, FR-028, FR-029, FR-067, FR-068; research R11).

The prototype's runner cases, ported (``reference/skills/cad-motion/tests/test_freecad_assembly.py``): the two
orderings where a job ends between the runner's reads use a job whose ``poll()`` writes the result and reports the
exit, as the prototype's did, because a real process can't be made to hit that window every time. The interrupted
write runs ``job_main`` in a child process that is killed in the middle of writing its result.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_cad_app_freecad import job_main
from benchhand_cad_app_freecad.runner import (
    RESULT_MAX_BYTES,
    await_result,
    job_environment,
    job_folders,
    read_result,
    site_folder,
)
from benchhand_contracts.models.provider.freecad_job_schema import JobResult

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

    def __init__(self, write: Callable[[], None]) -> None:
        self.write = write
        self.returncode: int | None = None

    def poll(self) -> int | None:
        if self.returncode is None:
            self.write()
            self.returncode = 0
        return self.returncode


def run_with_exit_after_first_read(folder: Path, before: bytes | None) -> JobResult | str:
    """``await_result`` against that job; ``before`` is what the result path holds at the first read."""
    path = folder / "result.json"
    if before is not None:
        path.write_bytes(before)
    job = ExitsAfterFirstRead(lambda: path.write_text(json.dumps(VALID)))
    return await_result(job, lambda: read_result(path, folder, RUN), never_cancelled)


def test_result_written_at_exit_is_read_again(tmp_path: Path) -> None:
    found = run_with_exit_after_first_read(tmp_path.resolve(), None)
    assert isinstance(found, JobResult)
    assert found.model_dump(mode="json", exclude_none=True) == VALID


def test_partial_result_is_read_again_after_exit(tmp_path: Path) -> None:
    found = run_with_exit_after_first_read(tmp_path.resolve(), b'{"run_id": "race-')
    assert isinstance(found, JobResult)
    assert found.model_dump(mode="json", exclude_none=True) == VALID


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
    assert isinstance(found, JobResult)
    assert found.run_id == RUN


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
    folders = job_folders(tmp_path, site_folder())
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

    assert job_environment(provider, folders, tmp_path / "spec.json") == {
        "PATH": "/usr/bin",
        "HOME": "/home/ada",
        "BENCHHAND_ENV_KEY": "k",
        "PYTHONPATH": str(site_folder()),
        "FREECAD_USER_HOME": str(tmp_path / "user"),
        "FREECAD_USER_DATA": str(tmp_path / "data"),
        "FREECAD_USER_TEMP": str(tmp_path / "temp"),
        "TMPDIR": str(tmp_path / "temp"),
        "BENCHHAND_FREECAD_JOB_SPEC": str(tmp_path / "spec.json"),
        "QT_QPA_PLATFORM": "offscreen",
    }


def test_job_folders_of_a_built_environment_copy_the_user_template_and_link_mod(tmp_path: Path) -> None:
    """FR-069: in a built ``freecad`` environment the job's user folder starts from ``user/`` and its data folder's
    ``Mod`` is ``Mod/``; the environment itself isn't written."""
    environment = tmp_path / "env"
    (environment / "site").mkdir(parents=True)
    (environment / "user").mkdir()
    (environment / "user" / "user.cfg").write_text("<FCParameters/>\n")
    (environment / "Mod" / "SheetMetal").mkdir(parents=True)
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    folders = job_folders(scratch, environment / "site")

    assert (folders["FREECAD_USER_HOME"] / "user.cfg").read_text() == "<FCParameters/>\n"
    assert (folders["FREECAD_USER_DATA"] / "Mod").resolve() == (environment / "Mod").resolve()
    assert sorted(path.name for path in environment.rglob("*")) == [
        "Mod",
        "SheetMetal",
        "site",
        "user",
        "user.cfg",
    ]
