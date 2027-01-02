# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The gmsh and CalculiX step of ``benchhand setup`` (design-v8.7 §6 Install, OA-19; M3.14, bead bhn-u9dh5).

``fea-beam`` is the project that needs a solver: its part has a ``[[load_case]]``. The tools come from the pinned
FreeCAD install, which ships ``gmsh`` and ``ccx`` beside its ``freecadcmd``, or from PATH, and setup downloads neither
on its own. The FreeCAD install here is a folder laid out as FreeCAD's AppImage is, and each stand-in ``gmsh`` and
``ccx`` is a script that prints a version. The real programs of the real bundles are checked in
``providers/freecad/tests/test_solver_tools_freecad.py``, which runs in the FreeCAD qualification workflow."""

from __future__ import annotations

import contextlib
import json
import os
import select
import shutil
import signal
import stat
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest
from benchhand_contracts.models.env.freecad_versions_schema import FreecadPlatformName
from benchhand_contracts.models.env.setup_schema import SetupInput as ContractSetupInput
from benchhand_core.env import solvers
from benchhand_core.env.setup import (
    SOLVER_UNVERIFIED,
    SOURCE_FAILED,
    SetupInput,
    SetupPlanner,
)
from benchhand_core.env.solvers import SOLVER_STEP, SolverSource, reported_version
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.versions import download_for, shipped
from pydantic import ValidationError
from repo_support import CHECKOUT
from wait_support import wait_until

BEAM = CHECKOUT / "tests" / "fixtures" / "fea-beam"


def pinned_record(version: str = "1.1.4") -> dict[str, str]:
    """The ``install.json`` that the download step writes for ``version`` on Linux x86-64, the machine's platform."""
    entry = shipped().find(version)
    assert entry is not None
    pin = download_for(entry, FreecadPlatformName.linux_x86_64)
    assert pin is not None
    return {
        "version": version,
        "platform": pin.name.value,
        "kind": pin.kind.value,
        "url": pin.url,
        "sha256": pin.sha256,
        "freecadcmd": "usr/bin/freecadcmd",
        "installed_at": "2026-12-23T12:00:00Z",
    }


def _script(version_output: str, *, record: Path | None = None) -> bytes:
    """A program that prints ``version_output``, and writes its own ``LD_LIBRARY_PATH`` to ``record`` first."""
    note = (
        f"import os\nopen({str(record)!r}, 'w').write(os.environ.get('LD_LIBRARY_PATH', ''))\n"
        if record
        else ""
    )
    return f"#!{sys.executable}\nimport sys\n{note}sys.stdout.write({version_output!r})\n".encode()


GMSH_OUTPUT = "4.15.0\n"
CCX_OUTPUT = "\n  This is Version 2.23\n"


class Machine:
    """A project, a PATH folder, a folder of FreeCAD installs and a planner over a ``SolverSource``."""

    def __init__(self, tmp_path: Path) -> None:
        self.project = tmp_path / "project"
        shutil.copytree(BEAM, self.project)
        self.path = tmp_path / "bin"
        self.installs = tmp_path / "freecad"
        self.path.mkdir()
        self.installs.mkdir()
        environ = {"PATH": str(self.path), "BENCHHAND_FREECAD_ROOT": str(self.installs)}
        host = Host("linux", "x86_64", tmp_path, environ, tmp_path / "data")
        self.planner = SetupPlanner([SolverSource(host)], tmp_path)

    def plan(self):  # noqa: ANN201
        return self.planner.plan(self.project)

    def apply(self, *, consent: bool = True):  # noqa: ANN201
        digest = self.plan().result.plan_sha256
        return self.planner.call(self.project, SetupInput(apply=True, consent=consent, plan_sha256=digest))

    def tool_on_path(self, name: str, output: str) -> None:
        _write(self.path / name, _script(output))

    def install(
        self,
        folder: str = "1.1.4",
        *,
        gmsh: str | None = GMSH_OUTPUT,
        ccx: str | None = CCX_OUTPUT,
        record: Mapping[str, object] | None = None,
    ) -> Path:
        """A FreeCAD install with the tools beside its ``freecadcmd``, a ``lib`` folder and the record the download
        step writes for the pinned FreeCAD, or ``record``; returns its ``usr``."""
        usr = self.installs / folder / "usr"
        _write(usr / "bin" / "freecadcmd", _script("FreeCAD 1.1.4\n"))
        (usr / "lib").mkdir(exist_ok=True)
        for name, output in (("gmsh", gmsh), ("ccx", ccx)):
            if output is not None:
                _write(usr / "bin" / name, _script(output))
        written = pinned_record() if record is None else record
        (usr.parent / "install.json").write_text(json.dumps(written), encoding="utf-8")
        return usr


def _write(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


def _without_load_cases(machine: Machine) -> None:
    part = machine.project / "parts" / "BEAM-0001" / "part.toml"
    text = part.read_text(encoding="utf-8")
    part.write_text(text[: text.index("# Fixed at")], encoding="utf-8")


def test_a_part_with_a_load_case_and_no_tool_plans_one_manual_step_that_names_path_and_the_verified_platforms(
    machine: Machine,
) -> None:
    """The bundled tools have run on Linux aarch64 only, so the step promises no stock host, and gives the usable
    fallback, the accepted versions on PATH."""
    (step,) = machine.plan().result.steps
    assert (step.id, step.kind.value, step.state.value) == (SOLVER_STEP, "manual", "planned")
    assert step.id == "solver.freecad"
    assert (
        step.title
        == "Put gmsh and ccx on PATH, or install FreeCAD 1.1.4 (about 1 GB), which carries gmsh and ccx"
    )
    assert "Put gmsh 4.15.0 or 5.0.0 and ccx 2.23 or 2.24 on PATH" in step.reason
    assert "run on Linux aarch64 only, and not yet on Linux x86-64 and macOS arm64" in step.reason
    assert "stock host" not in step.reason
    assert "CalculiX is licensed GPL-2.0" in step.reason
    assert (step.downloads, step.destination) == (None, None)


def test_setup_downloads_nothing_of_gmsh_or_calculix_and_the_flag_that_agreed_to_it_is_gone(
    machine: Machine,
) -> None:
    outcome = machine.apply()
    assert [(s.id, s.state.value) for s in outcome.result.steps] == [(SOLVER_STEP, "planned")]
    assert not (machine.installs / "1.1.4").exists()
    with pytest.raises(ValidationError):
        ContractSetupInput.model_validate({"download_solver": True})


def test_a_project_with_no_load_case_plans_no_solver_step(machine: Machine) -> None:
    _without_load_cases(machine)
    assert machine.plan().result.steps == []


def test_a_part_file_that_does_not_parse_fails_the_plan_and_is_never_read_as_no_load_case(
    machine: Machine,
) -> None:
    (machine.project / "parts" / "BEAM-0001" / "part.toml").write_text("title = [", encoding="utf-8")
    outcome = machine.plan()
    assert outcome.refusal == SOURCE_FAILED
    assert [f.code for f in outcome.findings] == [SOURCE_FAILED]


def test_the_tools_of_a_freecad_install_plan_no_step_and_are_found_and_unverified(machine: Machine) -> None:
    machine.install()
    planned = machine.plan()
    assert planned.result.steps == []
    (note,) = planned.findings
    assert (note.code, note.severity.value, note.subject) == (SOLVER_UNVERIFIED, "info", "solver.binaries")
    assert (
        "Installed and unverified: gmsh 4.15.0 in the FreeCAD install; CalculiX 2.23 in the FreeCAD install."
        in (note.message)
    )


def _supervisor_environments(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    """The environment each version read gives spec 004's supervisor, whose Python starts before the tool does."""
    seen: list[dict[str, str]] = []
    real = solvers.SupervisedProcess

    def recording(command, **kwargs):  # noqa: ANN001, ANN202
        seen.append(dict(kwargs["env"]))
        return real(command, **kwargs)

    monkeypatch.setattr(solvers, "SupervisedProcess", recording)
    return seen


def test_neither_the_supervisor_nor_a_tool_of_a_freecad_install_gets_its_lib_folder_in_the_library_path(
    tmp_path: Path, machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bundled tools find their libraries through their own RPATH, so no library path is set: one set for the
    tool would reach the supervisor's Python, which the loader starts first."""
    usr = machine.install()
    seen = tmp_path / "seen"
    _write(usr / "bin" / "ccx", _script(CCX_OUTPUT, record=seen))
    supervisors = _supervisor_environments(monkeypatch)
    assert machine.plan().result.steps == []
    assert seen.read_text() == ""
    assert len(supervisors) == 2
    assert not any("LD_LIBRARY_PATH" in env or any(k.startswith("DYLD_") for k in env) for env in supervisors)


def test_a_tool_on_path_after_a_refused_bundle_tool_gets_no_library_path(
    tmp_path: Path, machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine.install(gmsh="4.13.1\n")
    seen = tmp_path / "seen"
    _write(machine.path / "gmsh", _script("5.0.0\n", record=seen))
    supervisors = _supervisor_environments(monkeypatch)
    planned = machine.plan()
    assert "gmsh 5.0.0 on PATH" in planned.findings[0].message
    assert seen.read_text() == ""
    assert [("LD_LIBRARY_PATH" in env) for env in supervisors] == [False, False, False]


def _marking(machine: Machine, usr: Path, marks: Path) -> None:
    """Tools in ``usr/bin`` that print an accepted version and leave a file in ``marks``, so a test can tell
    whether either ran, and the accepted tools on PATH."""
    marks.mkdir()
    for name, output in (("gmsh", GMSH_OUTPUT), ("ccx", CCX_OUTPUT)):
        body = f"import pathlib, sys\npathlib.Path({str(marks)!r}, {name!r}).touch()\nsys.stdout.write({output!r})\n"
        _write(usr / "bin" / name, f"#!{sys.executable}\n{body}".encode())
        machine.tool_on_path(name, output)


def _skipped_for_path(tmp_path: Path, machine: Machine, usr: Path) -> str:
    """The note of a plan with accepted tools on PATH and an install at ``usr`` whose own tools must never run."""
    marks = tmp_path / "marks"
    _marking(machine, usr, marks)
    planned = machine.plan()
    assert planned.result.steps == []
    (note,) = planned.findings
    assert "Installed and unverified: gmsh 4.15.0 on PATH; CalculiX 2.23 on PATH." in note.message
    assert list(marks.iterdir()) == []
    return note.message


def test_the_tools_of_a_pinned_freecad_install_win_over_those_on_path(
    tmp_path: Path, machine: Machine
) -> None:
    """The control of the skipped installs below: the record the download step writes for the pinned FreeCAD."""
    machine.install()
    machine.tool_on_path("gmsh", "5.0.0\n")
    machine.tool_on_path("ccx", "\n  This is Version 2.24\n")
    (note,) = machine.plan().findings
    assert "gmsh 4.15.0 in the FreeCAD install; CalculiX 2.23 in the FreeCAD install." in note.message
    assert "Skipped" not in note.message


def test_an_install_whose_record_is_incomplete_and_has_no_freecadcmd_is_skipped_and_path_wins(
    tmp_path: Path, machine: Machine
) -> None:
    """The record names a ``freecadcmd`` that isn't there and none of where the install came from."""
    usr = machine.install(record={"version": "1.1.4", "freecadcmd": "usr/bin/freecadcmd"})
    (usr / "bin" / "freecadcmd").unlink()
    message = _skipped_for_path(tmp_path, machine, usr)
    assert (
        f"Skipped FreeCAD installs, whose tools weren't run: {usr.parent}: its install.json breaks" in message
    )


def test_an_install_whose_valid_record_names_an_unpinned_freecad_is_skipped_and_path_wins(
    tmp_path: Path, machine: Machine
) -> None:
    record = pinned_record() | {
        "version": "1.2.0",
        "url": "https://github.com/FreeCAD/FreeCAD/releases/download/1.2.0/FreeCAD_1.2.0.AppImage",
        "sha256": "1" * 64,
    }
    usr = machine.install(record=record)
    message = _skipped_for_path(tmp_path, machine, usr)
    assert f"{usr.parent}: it is FreeCAD 1.2.0, and the tools are taken only from FreeCAD 1.1.4." in message


def test_an_install_of_the_pinned_version_from_another_archive_or_platform_is_skipped(
    tmp_path: Path, machine: Machine
) -> None:
    usr = machine.install(record=pinned_record() | {"sha256": "1" * 64})
    message = _skipped_for_path(tmp_path, machine, usr)
    assert "isn't the one pinned for FreeCAD 1.1.4 on linux-x86_64" in message
    arm = download_for(shipped().find("1.1.4"), FreecadPlatformName.linux_aarch64)  # type: ignore[arg-type]
    assert arm is not None
    record = pinned_record() | {"platform": "linux-aarch64", "url": arm.url, "sha256": arm.sha256}
    (usr.parent / "install.json").write_text(json.dumps(record), encoding="utf-8")
    (note,) = machine.plan().findings
    assert "it is FreeCAD for linux-aarch64, and this machine is linux-x86_64" in note.message


def test_a_pinned_record_whose_freecadcmd_is_missing_is_skipped(tmp_path: Path, machine: Machine) -> None:
    usr = machine.install(record=pinned_record() | {"freecadcmd": "usr/bin/nothing"})
    message = _skipped_for_path(tmp_path, machine, usr)
    assert "its freecadcmd usr/bin/nothing isn't an executable file inside it" in message


PLAN_IN_A_CHILD = """
import sys
from pathlib import Path
from benchhand_core.env.setup import SetupPlanner
from benchhand_core.env.solvers import SolverSource
from benchhand_core.freecad.host import Host
tmp = Path(sys.argv[1])
environ = {"PATH": str(tmp / "bin"), "BENCHHAND_FREECAD_ROOT": str(tmp / "freecad")}
host = Host("linux", "x86_64", tmp, environ, tmp / "data")
print(SetupPlanner([SolverSource(host)], tmp).plan(tmp / "project").findings[0].message)
"""


def test_a_fifo_with_no_writer_as_the_record_is_skipped_at_once_and_path_wins(
    tmp_path: Path, machine: Machine
) -> None:
    """Opening a FIFO that no process writes to waits for a writer: a plan that did would never reach PATH."""
    usr = machine.install()
    machine.tool_on_path("gmsh", GMSH_OUTPUT)
    machine.tool_on_path("ccx", CCX_OUTPUT)
    (usr.parent / "install.json").unlink()
    os.mkfifo(usr.parent / "install.json")
    finished = subprocess.run(  # noqa: S603 - this interpreter and the test's own script
        [sys.executable, "-c", PLAN_IN_A_CHILD, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert "gmsh 4.15.0 on PATH; CalculiX 2.23 on PATH." in finished.stdout
    assert f"{usr.parent}: its install.json isn't a regular file" in finished.stdout


def test_an_apply_that_finds_both_tools_still_names_fea_unavailable(machine: Machine) -> None:
    """A tool that only printed an accepted version is found, never available: no check has asked it to mesh or
    solve."""
    machine.install()
    outcome = machine.apply()
    assert outcome.refusal is None
    assert outcome.result.steps == []
    assert outcome.result.unavailable == ["FEA"]
    assert [f.code for f in outcome.findings] == [SOLVER_UNVERIFIED]


def test_tools_on_path_at_accepted_versions_plan_no_step_and_are_found_and_unverified(
    machine: Machine,
) -> None:
    machine.tool_on_path("gmsh", "5.0.0\n")
    machine.tool_on_path("ccx", "\n  This is Version 2.24\n")
    planned = machine.plan()
    assert planned.result.steps == []
    (note,) = planned.findings
    assert "Installed and unverified: gmsh 5.0.0 on PATH; CalculiX 2.24 on PATH." in note.message


def test_the_step_names_only_the_tool_that_is_missing(machine: Machine) -> None:
    machine.install(ccx=None)
    (step,) = machine.plan().result.steps
    assert step.title == "Put ccx on PATH, or install FreeCAD 1.1.4 (about 1 GB), which carries ccx"


def test_a_tool_of_an_install_at_another_version_falls_back_to_the_one_on_path(machine: Machine) -> None:
    machine.install(gmsh="4.13.1\n")
    machine.tool_on_path("gmsh", "5.0.0\n")
    planned = machine.plan()
    assert planned.result.steps == []
    assert "gmsh 5.0.0 on PATH" in planned.findings[0].message


def test_a_ccx_that_exits_201_after_its_banner_is_found_as_the_real_one_does_and_a_gmsh_that_does_is_not(
    machine: Machine,
) -> None:
    """CalculiX exits with 201 after it prints its banner for ``-v``: measured on FreeCAD 1.1.4's ccx 2.23."""
    for name, output in (("gmsh", GMSH_OUTPUT), ("ccx", CCX_OUTPUT)):
        _write(
            machine.path / name,
            f"#!{sys.executable}\nimport sys\nsys.stdout.write({output!r})\nsys.exit(201)\n".encode(),
        )
    (step,) = machine.plan().result.steps
    assert step.title.endswith("which carries gmsh")


def test_a_tool_that_reports_a_longer_version_than_the_accepted_one_is_not_that_version(
    machine: Machine,
) -> None:
    machine.tool_on_path("gmsh", GMSH_OUTPUT)
    machine.tool_on_path("ccx", "\n  This is Version 2.23.1\n")
    (step,) = machine.plan().result.steps
    assert step.title.endswith("which carries ccx")


def test_a_tool_that_resolves_outside_its_install_is_not_credited(tmp_path: Path, machine: Machine) -> None:
    usr = machine.install()
    machine.tool_on_path("gmsh", GMSH_OUTPUT)
    elsewhere = tmp_path / "elsewhere" / "ccx"
    _write(elsewhere, _script(CCX_OUTPUT))
    (usr / "bin" / "ccx").unlink()
    (usr / "bin" / "ccx").symlink_to(elsewhere)
    (step,) = machine.plan().result.steps
    assert step.title.endswith("which carries ccx")


def test_a_manual_step_leaves_fea_unavailable_after_an_apply(machine: Machine) -> None:
    assert machine.apply().result.unavailable == ["FEA"]


def test_an_apply_without_consent_is_refused(machine: Machine) -> None:
    assert machine.apply(consent=False).refusal == "setup.consent_missing"


def test_a_project_with_no_load_case_has_no_unverified_note(machine: Machine) -> None:
    _without_load_cases(machine)
    outcome = machine.apply()
    assert (outcome.findings, outcome.result.unavailable) == ((), [])


# What a version read is bounded by ------------------------------------------------------------------------------


def _tool(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_a_valid_banner_followed_by_more_output_than_the_read_bound_is_not_a_version(tmp_path: Path) -> None:
    flood = _tool(
        tmp_path / "ccx",
        "import sys\nsys.stdout.write('\\n  This is Version 2.24\\n' + 'x' * (1 << 20))\n",
    )
    assert reported_version("ccx", flood, {"PATH": os.environ["PATH"]}) is None


def test_a_version_read_returns_though_a_daemon_keeps_its_output_open(tmp_path: Path) -> None:
    """The daemon holds the tool's output open until the test ends: a read that waits for the end of the stream
    never returns, and the test's own timeout fails it."""
    pid_file = tmp_path / "daemon.pid"
    tool = _tool(
        tmp_path / "gmsh",
        f"""import os, subprocess, sys
daemon = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3600)"], start_new_session=True)
open({str(pid_file)!r}, "w").write(str(daemon.pid))
os.write(1, b"5.0.0\\n")
sys.exit(0)
""",
    )
    try:
        assert reported_version("gmsh", tool, {"PATH": os.environ["PATH"]}) == "5.0.0"
    finally:
        if pid_file.exists():
            os.kill(int(pid_file.read_text()), 9)


def test_a_project_with_more_parts_than_the_bound_is_refused_before_all_its_parts_are_listed(
    machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(solvers, "MAX_PARTS", 2)
    for number in range(50):
        (machine.project / "parts" / f"EXTRA-{number:04d}").mkdir()
    seen: list[str] = []
    real = os.scandir

    class Counted:
        """The entries of a folder, counted as they are read."""

        def __init__(self, iterator: object) -> None:
            self.iterator = iterator

        def __enter__(self) -> Counted:
            return self

        def __exit__(self, *_: object) -> None:
            self.close()

        def close(self) -> None:
            self.iterator.close()  # type: ignore[attr-defined]

        def __iter__(self):  # noqa: ANN204
            for entry in self.iterator:  # type: ignore[attr-defined]
                seen.append(entry.name)
                yield entry

    def counting(path: str | os.PathLike[str]):  # noqa: ANN202
        iterator = real(path)
        return Counted(iterator) if isinstance(path, Path) and path.name == "parts" else iterator

    monkeypatch.setattr(solvers.os, "scandir", counting)
    outcome = machine.plan()
    assert outcome.refusal == SOURCE_FAILED
    assert len(seen) <= 3


SETUP_THAT_READS_A_VERSION = """
import sys
from benchhand_core.env.solvers import reported_version

reported_version("gmsh", sys.argv[1], {})
"""


def test_a_version_read_is_ended_with_its_children_when_setup_is_killed(tmp_path: Path) -> None:
    """The tool and its child both hold the write end of a FIFO the test reads. It reads end-of-file once every
    holder has ended, which is the event the test waits for. A process id is never polled: the kernel reuses one
    once its process is reaped, so a poll that saw a process gone could see a stranger run under the same id."""
    pid_file = tmp_path / "pids"
    fifo = tmp_path / "held"
    os.mkfifo(fifo)
    tool = _tool(
        tmp_path / "gmsh",
        f"""import os, subprocess, sys, time
held = os.open({str(fifo)!r}, os.O_WRONLY)
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], pass_fds=[held])
open({str(pid_file)!r} + ".tmp", "w").write(f"{{os.getpid()}} {{child.pid}}")
os.rename({str(pid_file)!r} + ".tmp", {str(pid_file)!r})
time.sleep(600)
""",
    )
    # The read end opens first: a write end opens only once a reader holds the other.
    reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
    setup = subprocess.Popen([sys.executable, "-c", SETUP_THAT_READS_A_VERSION, str(tool)])  # noqa: S603
    pids: list[int] = []
    ended = False
    try:

        def tool_started() -> bool:
            assert setup.poll() is None or pid_file.exists(), "setup ended before the tool started"
            return pid_file.exists()

        wait_until(tool_started, 60, what="the tool to start")
        pids = [int(pid) for pid in pid_file.read_text().split()]
        setup.send_signal(signal.SIGKILL)
        setup.wait()
        # Nothing is ever written: the FIFO is readable only at end-of-file. A process that is never ended keeps
        # this waiting, and the test's own timeout fails it: no bound on the time it takes is asserted here.
        select.select([reader], [], [])
        assert os.read(reader, 1) == b""
        ended = True
    finally:
        os.close(reader)
        setup.kill()
        setup.wait()
        if not ended:  # an ended process's id may be another's by now
            for pid in pids:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
