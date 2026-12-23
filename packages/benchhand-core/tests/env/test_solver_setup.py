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
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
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
from pydantic import ValidationError

BEAM = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "fea-beam"
SHA256 = "0" * 64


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
        self, version: str = "1.1.4", *, gmsh: str | None = GMSH_OUTPUT, ccx: str | None = CCX_OUTPUT
    ) -> Path:
        """A FreeCAD install with the tools beside its ``freecadcmd``, and a ``lib`` folder; returns its ``usr``."""
        usr = self.installs / version / "usr"
        _write(usr / "bin" / "freecadcmd", _script(f"FreeCAD {version}\n"))
        (usr / "lib").mkdir(exist_ok=True)
        for name, output in (("gmsh", gmsh), ("ccx", ccx)):
            if output is not None:
                _write(usr / "bin" / name, _script(output))
        record = {
            "version": version,
            "platform": "linux-x86_64",
            "kind": "appimage",
            "url": "https://example.invalid/FreeCAD.AppImage",
            "sha256": SHA256,
            "freecadcmd": "usr/bin/freecadcmd",
            "installed_at": "2026-12-23T12:00:00Z",
        }
        (usr.parent / "install.json").write_text(json.dumps(record), encoding="utf-8")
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


def test_a_part_with_a_load_case_and_no_tool_plans_one_manual_step_that_says_fea_needs_freecad(
    machine: Machine,
) -> None:
    (step,) = machine.plan().result.steps
    assert (step.id, step.kind.value, step.state.value) == (SOLVER_STEP, "manual", "planned")
    assert step.id == "solver.freecad"
    assert step.title == (
        "Install FreeCAD (about 1 GB), which carries gmsh and ccx, or put gmsh and ccx on PATH yourself"
    )
    assert "FEA needs FreeCAD installed, about 1 GB" in step.reason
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


def test_a_tool_of_a_freecad_install_is_read_with_the_installs_lib_folder_first_in_ld_library_path(
    tmp_path: Path, machine: Machine
) -> None:
    usr = machine.install()
    seen = tmp_path / "seen"
    _write(usr / "bin" / "ccx", _script(CCX_OUTPUT, record=seen))
    assert machine.plan().result.steps == []
    assert seen.read_text() == str(usr / "lib")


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
    assert step.title == "Install FreeCAD (about 1 GB), which carries ccx, or put ccx on PATH yourself"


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
    assert "which carries gmsh," in step.title


def test_a_tool_that_reports_a_longer_version_than_the_accepted_one_is_not_that_version(
    machine: Machine,
) -> None:
    machine.tool_on_path("gmsh", GMSH_OUTPUT)
    machine.tool_on_path("ccx", "\n  This is Version 2.23.1\n")
    (step,) = machine.plan().result.steps
    assert "which carries ccx," in step.title


def test_a_tool_that_resolves_outside_its_install_is_not_credited(tmp_path: Path, machine: Machine) -> None:
    usr = machine.install()
    machine.tool_on_path("gmsh", GMSH_OUTPUT)
    elsewhere = tmp_path / "elsewhere" / "ccx"
    _write(elsewhere, _script(CCX_OUTPUT))
    (usr / "bin" / "ccx").unlink()
    (usr / "bin" / "ccx").symlink_to(elsewhere)
    (step,) = machine.plan().result.steps
    assert "which carries ccx," in step.title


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


def _alive(pid: int) -> bool:
    """Whether ``pid`` runs: a zombie, which is ended and waits only for its reap, doesn't."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        state = Path(f"/proc/{pid}/stat").read_text().split()[2]
    except ProcessLookupError:
        return False  # reaped between the signal and the read
    except FileNotFoundError:
        # Reaped between the two as well, or a host with no /proc, where the signal is all there is to go on.
        return not Path("/proc/self/stat").exists()
    return state != "Z"


def _wait_until_gone(pid: int) -> None:
    """Return once ``pid`` no longer runs. A process that is never ended keeps this waiting, and the test's own
    timeout fails it: no bound on the time it takes is asserted here."""
    while _alive(pid):
        time.sleep(0.02)


def test_a_version_read_is_ended_with_its_children_when_setup_is_killed(tmp_path: Path) -> None:
    pid_file = tmp_path / "pids"
    tool = _tool(
        tmp_path / "gmsh",
        f"""import os, subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
open({str(pid_file)!r} + ".tmp", "w").write(f"{{os.getpid()}} {{child.pid}}")
os.rename({str(pid_file)!r} + ".tmp", {str(pid_file)!r})
time.sleep(600)
""",
    )
    setup = subprocess.Popen([sys.executable, "-c", SETUP_THAT_READS_A_VERSION, str(tool)])  # noqa: S603
    pids: list[int] = []
    try:
        while not pid_file.exists():
            assert setup.poll() is None, "setup ended before the tool started"
            time.sleep(0.02)
        pids = [int(pid) for pid in pid_file.read_text().split()]
        setup.send_signal(signal.SIGKILL)
        setup.wait()
        for pid in pids:
            _wait_until_gone(pid)
        assert not any(_alive(pid) for pid in pids)
    finally:
        setup.kill()
        setup.wait()
        for pid in pids:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
