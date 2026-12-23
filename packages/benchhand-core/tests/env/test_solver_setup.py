# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The gmsh and CalculiX steps of ``benchhand setup`` (design-v8.7 §6 Install, OA-19; M3.14, bead bhn-ni4ib.30).

``fea-beam`` is the project that needs a solver: its part has a ``[[load_case]]``. The download is a double that
writes a built archive, so no network is used. Each stand-in ``gmsh`` and ``ccx`` is a script that prints a version.
What the double can't stand in for is the pinned SHA-256: the source checks the archive's bytes itself, and the
refusal tests give it bytes that don't match."""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest
from benchhand_contracts.models.provider.manifest_schema import PinnedFile
from benchhand_core.env import solvers
from benchhand_core.env.setup import (
    CONSENT_MISSING,
    SOLVER_DECLINED,
    SOLVER_UNVERIFIED,
    SOURCE_FAILED,
    SetupInput,
    SetupPlanner,
)
from benchhand_core.env.solvers import (
    DOWNLOAD_FAILED,
    REFUSED,
    UNUSABLE,
    HostPin,
    Pin,
    SolverHost,
    SolverSource,
    load_pins,
    reported_version,
)
from benchhand_core.providers.environments.downloads import DownloadFailed

BEAM = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "fea-beam"
URL = "https://example.invalid/tool.tar.bz2"


def _script(version_output: str) -> bytes:
    return f"#!{sys.executable}\nimport sys\nsys.stdout.write({version_output!r})\n".encode()


def _archive(member: str, body: bytes) -> bytes:
    """A tar.bz2 that holds ``member``, an executable file with ``body``."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:bz2") as bundle:
        info = tarfile.TarInfo(member)
        info.size = len(body)
        info.mode = 0o755
        bundle.addfile(info, io.BytesIO(body))
    return buffer.getvalue()


GMSH_OUTPUT = "5.0.0\n"
CCX_OUTPUT = "\n  This is Version 2.24\n"
ARCHIVES = {
    "gmsh": _archive("gmsh-x/bin/gmsh", _script(GMSH_OUTPUT)),
    "ccx": _archive("ccx-x/src/ccx", _script(CCX_OUTPUT)),
}
MEMBERS = {"gmsh": "gmsh-x/bin/gmsh", "ccx": "ccx-x/src/ccx"}
VERSIONS = {"gmsh": "5.0.0", "ccx": "2.24"}


def _pins(*, with_host: bool = True, member: dict[str, str] | None = None) -> tuple[Pin, ...]:
    pins = []
    for name in ("gmsh", "ccx"):
        body = ARCHIVES[name]
        archive = HostPin(
            name=f"{name}-test.tar.bz2",
            url=URL.replace("tool", name),
            sha256=hashlib.sha256(body).hexdigest(),
            size_bytes=len(body),
            member=(member or MEMBERS)[name],
        )
        hosts = {"linux-x86_64": archive} if with_host else {}
        pins.append(
            Pin(name, name.upper(), VERSIONS[name], "GPL-2.0", f"https://example.invalid/{name}/", hosts)
        )
    return tuple(pins)


class Upstream:
    """The download double: writes ``bodies[name]`` under the file's name, as the real download keeps a file whose
    bytes match, and records what it was asked for."""

    def __init__(self, bodies: dict[str, bytes] | None = None, failure: Exception | None = None) -> None:
        self.bodies = bodies or {name: ARCHIVES[name] for name in ARCHIVES}
        self.failure = failure
        self.asked: list[tuple[str, str, int]] = []

    def __call__(self, pinned: PinnedFile, folder: Path, max_bytes: int) -> None:
        self.asked.append((pinned.name, pinned.url, max_bytes))
        if self.failure is not None:
            raise self.failure
        (folder / pinned.name).write_bytes(self.bodies[pinned.name.split("-")[0]])


class Machine:
    """A project, a PATH folder, a managed folder and a planner over a ``SolverSource`` on a linux-x86_64 host."""

    def __init__(self, tmp_path: Path, **source: object) -> None:
        self.project = tmp_path / "project"
        shutil.copytree(BEAM, self.project)
        self.path = tmp_path / "bin"
        self.managed = tmp_path / "managed"
        self.path.mkdir()
        environ = {"PATH": str(self.path), "BENCHHAND_SOLVER_ROOT": str(self.managed)}
        self.host = SolverHost("linux", "x86_64", environ, tmp_path / "data")
        self.upstream = Upstream()
        defaults: dict[str, object] = {"pins": _pins(), "download": self.upstream}
        self.source = SolverSource(self.host, **(defaults | source))  # type: ignore[arg-type]
        self.planner = SetupPlanner([self.source], tmp_path)

    def plan(self):  # noqa: ANN201
        return self.planner.plan(self.project)

    def apply(self, *, download_solver: bool, consent: bool = True):  # noqa: ANN201
        digest = self.plan().result.plan_sha256
        arguments = SetupInput(
            apply=True, consent=consent, download_solver=download_solver, plan_sha256=digest
        )
        return self.planner.call(self.project, arguments)

    def tool_on_path(self, name: str, output: str) -> None:
        path = self.path / name
        path.write_bytes(_script(output))
        path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


def test_a_part_with_a_load_case_plans_one_download_for_each_missing_tool_and_fetches_nothing(
    machine: Machine,
) -> None:
    result = machine.plan().result
    assert [(s.id, s.kind.value, s.state.value) for s in result.steps] == [
        ("solver.gmsh", "automatic", "planned"),
        ("solver.ccx", "automatic", "planned"),
    ]
    gmsh = result.steps[0]
    assert gmsh.title == "Download GMSH 5.0.0"
    assert [(d.url, d.sha256, d.size_bytes) for d in gmsh.downloads or ()] == [
        (
            "https://example.invalid/gmsh.tar.bz2",
            hashlib.sha256(ARCHIVES["gmsh"]).hexdigest(),
            len(ARCHIVES["gmsh"]),
        )
    ]
    assert machine.upstream.asked == []
    assert not machine.managed.exists()


def test_a_project_with_no_load_case_plans_no_solver_step(machine: Machine) -> None:
    part = machine.project / "parts" / "BEAM-0001" / "part.toml"
    text = part.read_text(encoding="utf-8")
    part.write_text(text[: text.index("# Fixed at")], encoding="utf-8")
    assert machine.plan().result.steps == []


def test_a_part_file_that_does_not_parse_fails_the_plan_and_is_never_read_as_no_load_case(
    machine: Machine,
) -> None:
    (machine.project / "parts" / "BEAM-0001" / "part.toml").write_text("title = [", encoding="utf-8")
    outcome = machine.plan()
    assert outcome.refusal == SOURCE_FAILED
    assert [f.code for f in outcome.findings] == [SOURCE_FAILED]


def test_an_apply_without_consent_is_refused_and_nothing_is_fetched(machine: Machine) -> None:
    outcome = machine.apply(download_solver=True, consent=False)
    assert outcome.refusal == CONSENT_MISSING
    assert machine.upstream.asked == []
    assert not machine.managed.exists()


def test_a_declined_download_skips_both_steps_warns_and_leaves_fea_unavailable(machine: Machine) -> None:
    outcome = machine.apply(download_solver=False)
    assert [(s.id, s.state.value) for s in outcome.result.steps] == [
        ("solver.gmsh", "skipped"),
        ("solver.ccx", "skipped"),
    ]
    assert [(f.code, f.severity.value) for f in outcome.findings] == [
        (SOLVER_UNVERIFIED, "info"),
        (SOLVER_DECLINED, "warning"),
    ]
    assert outcome.result.unavailable == ["FEA"]
    assert machine.upstream.asked == []
    assert not machine.managed.exists()


def test_with_consent_each_pinned_archive_is_fetched_checked_and_published_and_the_tools_are_found_after(
    machine: Machine,
) -> None:
    outcome = machine.apply(download_solver=True)
    assert [(s.id, s.state.value) for s in outcome.result.steps] == [
        ("solver.gmsh", "done"),
        ("solver.ccx", "done"),
    ]
    assert [(f.code, f.severity.value) for f in outcome.findings] == [(SOLVER_UNVERIFIED, "info")]
    assert outcome.result.unavailable == ["FEA"]
    assert sorted(p.name for p in machine.managed.iterdir()) == ["ccx-2.24", "gmsh-5.0.0"]
    published = machine.managed / "gmsh-5.0.0" / "bin" / "gmsh"
    assert stat.S_IMODE(published.stat().st_mode) == 0o755
    assert published.read_bytes() == _script(GMSH_OUTPUT)
    assert [asked[:2] for asked in machine.upstream.asked] == [
        ("gmsh-test.tar.bz2", "https://example.invalid/gmsh.tar.bz2"),
        ("ccx-test.tar.bz2", "https://example.invalid/ccx.tar.bz2"),
    ]
    assert machine.plan().result.steps == []


def test_the_download_is_capped_at_the_size_the_pin_gives(machine: Machine) -> None:
    machine.apply(download_solver=True)
    assert [asked[2] for asked in machine.upstream.asked] == [len(ARCHIVES["gmsh"]), len(ARCHIVES["ccx"])]


def test_a_download_whose_sha256_differs_is_refused_and_nothing_is_kept_under_its_name(
    machine: Machine,
) -> None:
    machine.upstream.bodies["gmsh"] = ARCHIVES["gmsh"] + b"x"
    outcome = machine.apply(download_solver=True)
    gmsh, ccx = outcome.result.steps
    assert (gmsh.state.value, ccx.state.value) == ("failed", "done")
    assert [f.code for f in outcome.findings] == [SOLVER_UNVERIFIED, REFUSED]
    assert sorted(p.name for p in machine.managed.iterdir()) == ["ccx-2.24"]
    assert outcome.result.unavailable == ["FEA"]


def test_an_archive_without_the_pinned_member_is_refused_and_nothing_is_kept(tmp_path: Path) -> None:
    machine = Machine(tmp_path, pins=_pins(member={"gmsh": "gmsh-x/bin/other", "ccx": MEMBERS["ccx"]}))
    outcome = machine.apply(download_solver=True)
    assert [(s.id, s.state.value) for s in outcome.result.steps] == [
        ("solver.gmsh", "failed"),
        ("solver.ccx", "done"),
    ]
    assert [f.code for f in outcome.findings] == [SOLVER_UNVERIFIED, REFUSED]
    assert sorted(p.name for p in machine.managed.iterdir()) == ["ccx-2.24"]


def test_a_download_that_fails_is_its_own_finding_and_keeps_nothing(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    machine.source = SolverSource(machine.host, _pins(), Upstream(failure=DownloadFailed("offline")))
    machine.planner = SetupPlanner([machine.source], tmp_path)
    outcome = machine.apply(download_solver=True)
    assert [f.code for f in outcome.findings] == [SOLVER_UNVERIFIED, DOWNLOAD_FAILED, DOWNLOAD_FAILED]
    assert list(machine.managed.iterdir()) == []


def test_tools_on_path_at_the_pinned_versions_plan_no_step_and_are_installed_and_unverified(
    machine: Machine,
) -> None:
    machine.tool_on_path("gmsh", GMSH_OUTPUT)
    machine.tool_on_path("ccx", CCX_OUTPUT)
    planned = machine.plan()
    assert planned.result.steps == []
    (note,) = planned.findings
    assert (note.code, note.severity.value, note.subject) == (SOLVER_UNVERIFIED, "info", "solver.binaries")
    assert "Installed and unverified: GMSH 5.0.0 on PATH; CCX 2.24 on PATH." in note.message


def test_an_apply_that_finds_both_tools_on_path_still_names_fea_unavailable(machine: Machine) -> None:
    """A tool that only printed the pinned version is installed, never available: no check has asked it to mesh or
    solve."""
    machine.tool_on_path("gmsh", GMSH_OUTPUT)
    machine.tool_on_path("ccx", CCX_OUTPUT)
    outcome = machine.apply(download_solver=True)
    assert outcome.refusal is None
    assert outcome.result.steps == []
    assert outcome.result.unavailable == ["FEA"]
    assert [f.code for f in outcome.findings] == [SOLVER_UNVERIFIED]
    assert machine.upstream.asked == []


def test_a_project_with_no_load_case_has_no_unverified_note(machine: Machine) -> None:
    part = machine.project / "parts" / "BEAM-0001" / "part.toml"
    text = part.read_text(encoding="utf-8")
    part.write_text(text[: text.index("# Fixed at")], encoding="utf-8")
    outcome = machine.apply(download_solver=True)
    assert (outcome.findings, outcome.result.unavailable) == ((), [])


def test_a_tool_on_path_at_another_version_still_plans_its_download(machine: Machine) -> None:
    machine.tool_on_path("gmsh", GMSH_OUTPUT)
    machine.tool_on_path("ccx", "\n  This is Version 2.21\n")
    assert [s.id for s in machine.plan().result.steps] == ["solver.ccx"]


def test_a_host_with_no_pinned_archive_gets_a_manual_step_that_apply_never_runs(tmp_path: Path) -> None:
    machine = Machine(tmp_path, pins=_pins(with_host=False))
    steps = machine.plan().result.steps
    assert [(s.id, s.kind.value, s.destination, s.downloads) for s in steps] == [
        ("solver.gmsh", "manual", None, None),
        ("solver.ccx", "manual", None, None),
    ]
    outcome = machine.apply(download_solver=True)
    assert [s.state.value for s in outcome.result.steps] == ["planned", "planned"]
    assert machine.upstream.asked == []


def test_the_shipped_pins_are_upstreams_own_archives_for_linux_x86_64_only() -> None:
    pins = {pin.name: pin for pin in load_pins()}
    assert {name: pin.version for name, pin in pins.items()} == {"gmsh": "5.0.0", "ccx": "2.24"}
    assert sorted(pins["gmsh"].hosts) == sorted(pins["ccx"].hosts) == ["linux-x86_64"]
    assert pins["gmsh"].hosts["linux-x86_64"].url == "https://gmsh.info/bin/Linux/gmsh-5.0.0-Linux64.tgz"
    assert pins["gmsh"].hosts["linux-x86_64"].sha256 == (
        "7ad95c372448bd334273e7a7a3a2d6d1ee971cfaa5f7a962384a4ba6eb51c4d3"
    )
    assert pins["ccx"].hosts["linux-x86_64"].url == "https://www.dhondt.de/ccx_2.24.tar.bz2"
    assert pins["ccx"].hosts["linux-x86_64"].sha256 == (
        "bc8625a6db3aa2db66c842c2ebeaf730428fa7bc77dfa53220488c3125c6ba17"
    )


# What setup credits: a tool that starts and reports the pinned version ------------------------------------------


def test_an_empty_destination_is_never_credited_and_is_left_for_the_user_to_repair(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    (machine.managed / "gmsh-5.0.0").mkdir(parents=True)
    outcome = machine.apply(download_solver=True)
    gmsh, ccx = outcome.result.steps
    assert (gmsh.state.value, ccx.state.value) == ("failed", "done")
    assert [f.code for f in outcome.findings] == [SOLVER_UNVERIFIED, UNUSABLE]
    assert "gmsh-5.0.0" in (outcome.findings[1].message + (outcome.findings[1].action or ""))
    assert list((machine.managed / "gmsh-5.0.0").iterdir()) == []
    assert outcome.result.unavailable == ["FEA"]


def test_a_destination_that_appears_during_the_download_is_credited_only_when_its_tool_runs(
    tmp_path: Path,
) -> None:
    machine = Machine(tmp_path)
    inner = machine.upstream

    def appears_unusable(pinned: PinnedFile, folder: Path, max_bytes: int) -> None:
        inner(pinned, folder, max_bytes)
        if pinned.name.startswith("gmsh"):
            (machine.managed / "gmsh-5.0.0" / "bin").mkdir(parents=True)

    machine.source = SolverSource(machine.host, _pins(), appears_unusable)
    machine.planner = SetupPlanner([machine.source], tmp_path)
    outcome = machine.apply(download_solver=True)
    assert [(s.id, s.state.value) for s in outcome.result.steps] == [
        ("solver.gmsh", "failed"),
        ("solver.ccx", "done"),
    ]
    assert [f.code for f in outcome.findings] == [SOLVER_UNVERIFIED, UNUSABLE]


def test_a_destination_published_by_another_run_during_the_download_stands_when_its_tool_runs(
    tmp_path: Path,
) -> None:
    machine = Machine(tmp_path)
    inner = machine.upstream

    def another_run_wins(pinned: PinnedFile, folder: Path, max_bytes: int) -> None:
        inner(pinned, folder, max_bytes)
        if pinned.name.startswith("gmsh"):
            shutil.copytree(
                _installed(tmp_path / "other", "gmsh", GMSH_OUTPUT), machine.managed / "gmsh-5.0.0"
            )

    machine.source = SolverSource(machine.host, _pins(), another_run_wins)
    machine.planner = SetupPlanner([machine.source], tmp_path)
    outcome = machine.apply(download_solver=True)
    assert [s.state.value for s in outcome.result.steps] == ["done", "done"]
    assert [f.code for f in outcome.findings] == [SOLVER_UNVERIFIED]


def _installed(root: Path, name: str, output: str) -> Path:
    """A published tool as setup leaves it: ``<root>/bin/<name>`` holding a script that prints ``output``."""
    (root / "bin").mkdir(parents=True)
    tool = root / "bin" / name
    tool.write_bytes(_script(output))
    tool.chmod(0o755)
    return root


def test_a_staged_tool_that_does_not_report_the_pinned_version_is_refused_before_it_is_published(
    tmp_path: Path,
) -> None:
    wrong = _archive(MEMBERS["gmsh"], _script("4.13.1\n"))
    machine = Machine(tmp_path)
    machine.upstream.bodies["gmsh"] = wrong
    pins = tuple(
        Pin(p.name, p.title, p.version, p.licence, p.source, {"linux-x86_64": _rehash(p, wrong)})
        if p.name == "gmsh"
        else p
        for p in _pins()
    )
    machine.source = SolverSource(machine.host, pins, machine.upstream)
    machine.planner = SetupPlanner([machine.source], tmp_path)
    outcome = machine.apply(download_solver=True)
    assert [(s.id, s.state.value) for s in outcome.result.steps] == [
        ("solver.gmsh", "failed"),
        ("solver.ccx", "done"),
    ]
    assert [f.code for f in outcome.findings] == [SOLVER_UNVERIFIED, REFUSED]
    assert sorted(p.name for p in machine.managed.iterdir()) == ["ccx-2.24"]


def _rehash(pin: Pin, body: bytes) -> HostPin:
    host = pin.hosts["linux-x86_64"]
    return HostPin(host.name, host.url, hashlib.sha256(body).hexdigest(), len(body), host.member)


def test_a_manual_step_leaves_fea_unavailable_after_an_apply(tmp_path: Path) -> None:
    machine = Machine(tmp_path, pins=_pins(with_host=False))
    outcome = machine.apply(download_solver=True)
    assert outcome.result.unavailable == ["FEA"]


def test_a_tool_that_reports_a_longer_version_than_the_pin_is_not_the_pinned_one(machine: Machine) -> None:
    machine.tool_on_path("gmsh", GMSH_OUTPUT)
    machine.tool_on_path("ccx", "\n  This is Version 2.24.1\n")
    assert [s.id for s in machine.plan().result.steps] == ["solver.ccx"]


def test_a_managed_tool_that_resolves_outside_the_managed_folder_is_not_credited(machine: Machine) -> None:
    machine.tool_on_path("gmsh", GMSH_OUTPUT)
    machine.tool_on_path("ccx", CCX_OUTPUT)
    elsewhere = machine.path.parent / "elsewhere"
    elsewhere.mkdir()
    real = elsewhere / "ccx"
    real.write_bytes(_script(CCX_OUTPUT))
    real.chmod(0o755)
    (machine.managed / "ccx-2.24" / "bin").mkdir(parents=True)
    (machine.managed / "ccx-2.24" / "bin" / "ccx").symlink_to(real)
    (machine.path / "ccx").unlink()
    assert [s.id for s in machine.plan().result.steps] == ["solver.ccx"]


def test_the_managed_folder_is_resolved_and_a_relative_override_is_not_used(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    data = tmp_path / "data"
    linked = SolverHost("linux", "x86_64", {solvers.ROOT_VARIABLE: str(tmp_path / "link")}, data)
    assert linked.managed_root == real.resolve()
    relative = SolverHost("linux", "x86_64", {solvers.ROOT_VARIABLE: "managed"}, data)
    assert relative.managed_root == (data / "solvers").resolve()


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
