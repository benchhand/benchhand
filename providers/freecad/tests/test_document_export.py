# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``cad-app/document-export`` on the shipped FreeCAD manifest, without FreeCAD (design-v8.7 §22, M4.17; O26, C-63).

The conformance kit runs the shipped manifest's provider under a stand-in ``freecadcmd`` (``freecad_stand_in.py``)
whose ``FreeCAD`` module hangs in ``Part.read``, as a FreeCAD stuck on a STEP would, and notes the job's pid first.
The provider gets a built-looking environment through ``main(environment)``, because the host's hand-off of the
selected environment isn't built yet. Spec 010's host then runs the shipped manifest with no FreeCAD and with a
FreeCAD 1.1.4 that the version list names as a candidate. ``test_document_export_freecad.py`` runs the hook under the
real FreeCAD.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.locator import FreeCADLocator
from benchhand_core.freecad.versions import VersionList, read_versions
from benchhand_provider import contract
from benchhand_provider.conformance import Timers, load_manifest, run_conformance
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.runner import Report
from benchhand_provider.conformance.session import provider_environment
from freecad_stand_in import (
    WAIT,
    assert_gone,
    host_over,
    make_environment,
    make_stand_in,
    private_state,  # noqa: F401 - an autouse fixture
)
from wait_support import wait_until

SHIPPED = (
    Path(__file__).resolve().parents[3]
    / "packages/benchhand-core/src/benchhand_core/providers/builtin/freecad/benchhand-provider.toml"
)
METHOD = "cad-app/document-export"
FAST_TIMERS = Timers(cancel_grace=1.0, shutdown=2.0, exit=2.0)
HUNG_FREECAD = """
class _Document:
    Name = "benchhand"

def newDocument(name):
    return _Document()

def closeDocument(name):
    pass
"""
HUNG_PART = """\
import os, time

def read(path):
    with open({note!r}, "w") as handle:
        handle.write(str(os.getpid()))
    while True:
        time.sleep(0.1)
"""
CANDIDATE_LIST = """
[[versions]]
version = "1.1.4"
status = "candidate"
release_url = "https://example.com/1.1.4"
checksums_url = "https://example.com/1.1.4/"

[[versions.platforms]]
name = "linux-x86_64"
kind = "appimage"
url = "https://example.com/1.1.4/a.AppImage"
sha256 = "{sha}"
""".replace("{sha}", "ab" * 32)


def scene(step: Path) -> dict[str, Any]:
    """A one-part scene whose part's STEP is ``step``."""
    return {
        "project": "cube",
        "version": {"name": "0.1.0", "commit": "0" * 40},
        "parts": [{"pn": "CUB-0001", "title": "Cube", "supply": "make", "step": str(step)}],
        "subassemblies": [],
        "occurrences": [
            {
                "id": "cube",
                "pn": "CUB-0001",
                "at": [0, 0, 0],
                "rot": {"axis": [0, 0, 1], "deg": 0},
                "role": "product",
            }
        ],
        "joints": [],
    }


class HungKit:
    """The kit over the shipped manifest, run under a stand-in FreeCAD that hangs in ``Part.read``."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        stand_in = make_stand_in(tmp_path / "freecad")
        self.root, self.program = tmp_path, stand_in.freecadcmd
        lib = stand_in.freecadcmd.parent.parent / "lib"
        self.note = tmp_path / "job.pid"
        with (lib / "FreeCAD.py").open("a") as module:
            module.write(HUNG_FREECAD)
        (lib / "Part.py").write_text(HUNG_PART.format(note=str(self.note)))
        monkeypatch.setenv("PATH", f"{stand_in.freecadcmd.parent}:{os.environ['PATH']}")
        monkeypatch.delenv("FREECADCMD", raising=False)
        environment = make_environment(tmp_path / "environment")
        self.command = [
            str(stand_in.freecadcmd),
            "-c",
            f"import benchhand_cad_app_freecad; benchhand_cad_app_freecad.main({str(environment)!r})",
        ]
        step = tmp_path / "cube.step"
        step.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n")
        self.inputs = {
            METHOD: {"slow": scene(step), "outside": scene(tmp_path / "missing.step")},
            "cli/run": {"outside": {"command": "probe", "args": []}},
        }

    def run(self, case: str, probe_deadline: float = 0.5) -> Report:
        return run_conformance(
            self.command,
            manifest=load_manifest(SHIPPED),
            inputs=self.inputs,
            timers=FAST_TIMERS,
            probe_deadline=probe_deadline,
            only=[case],
        )


@pytest.fixture
def hung(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HungKit:
    return HungKit(tmp_path, monkeypatch)


def processes_under(program: Path) -> list[int]:
    """The processes whose command line names ``program``."""
    listing = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True, check=True).stdout
    return [int(line.split()[0]) for line in listing.splitlines() if str(program) in line]


def statuses(report: Report) -> dict[str, str]:
    return {result.name: result.status for result in report.results}


def test_the_manifest_declares_the_hook_and_its_id_has_the_hook_id_grammar() -> None:
    """The id is ``document-export``: the design plan's ``document.export`` breaks ``HookId`` (C-63)."""
    manifest = load_manifest(SHIPPED)

    assert manifest["kinds"] == ["cli", "cad-app"]
    assert {"kind": "cad-app", "id": "document-export"} in manifest["hooks"]
    assert contract.check("HookDecl", {"kind": "cad-app", "id": "document-export"}) == []
    assert contract.check("HookDecl", {"kind": "cad-app", "id": "document.export"}) != []


def test_the_initialize_reply_lists_the_hook_and_agrees_with_the_manifest(hung: HungKit) -> None:
    report = hung.run("initialize")

    assert statuses(report) == {"initialize": "pass"}
    assert report.results[0].detail == "hooks cad-app/document-export, cli/run; manifest agrees"


def test_an_input_outside_the_hooks_coverage_is_unknown_and_starts_no_job(hung: HungKit) -> None:
    """The ``outside`` input names a STEP that isn't there."""
    report = hung.run("coverage")

    assert statuses(report) == {"coverage": "pass"}
    assert report.results[0].detail == "cad-app/document-export, cli/run"
    assert not hung.note.exists()


def test_the_kits_cancel_case_passes_and_leaves_no_freecad_process(hung: HungKit) -> None:
    """The kit's case passes only when the call is answered within the cancel grace. It cancels at once, so the
    job may not have started: no process started under this test's stand-in is left after it."""
    report = hung.run("cancel")

    assert statuses(report) == {"cancel": "pass"}, report.results[0].detail
    assert processes_under(hung.program) == []


def test_the_time_bound_ends_the_freecadcmd_job(hung: HungKit) -> None:
    """PR-justified: the hook's only guard against a FreeCAD that hangs; about 2.5 s, the kit's 1.5 s deadline and
    the job's grace. The kit's timeout case sends ``$/cancelRequest`` once the call outlives the deadline, by which
    time the job hangs in ``Part.read``, and passes only when the call is answered within the grace."""
    report = hung.run("timeout", probe_deadline=1.5)

    assert statuses(report) == {"timeout": "pass"}, report.results[0].detail
    assert_gone([int(hung.note.read_text())])
    assert processes_under(hung.program) == []


def test_a_cancel_once_the_job_hangs_in_freecad_ends_the_job(hung: HungKit) -> None:
    """The job surely started: the cancel comes once it hangs in ``Part.read``."""
    kit = Kit(
        command=hung.command,
        scratch=(hung.root / "kit").resolve(),
        env=provider_environment([]),
        timers=FAST_TIMERS,
        manifest=load_manifest(SHIPPED),
        inputs=hung.inputs,
    )
    kit.scratch.mkdir()
    with kit.ready() as (session, _):
        request = session.request(METHOD, kit.hook_params(session, METHOD, "slow"))
        wait_until(hung.note.exists, WAIT, what="the job to hang in Part.read")
        reply = session.cancel_and_wait(request, "a cancelled document export")

    assert reply.code == "request-cancelled"
    assert_gone([int(hung.note.read_text())])


def test_with_no_freecad_found_the_hook_is_unknown_naming_freecad_and_no_job_starts(tmp_path: Path) -> None:
    stand_in = make_stand_in(tmp_path / "freecad")
    home = tmp_path / "home"
    (tmp_path / "bin").mkdir()
    machine = Host(
        system="linux",
        machine="x86_64",
        home=home,
        environ={"PATH": str(tmp_path / "bin"), "HOME": str(home)},
        data_dir=home / "data",
    )
    world = host_over(
        tmp_path / "world", stand_in, manifest=SHIPPED, name="freecad", freecad=FreeCADLocator(machine)
    )
    try:
        outcome = world.lease("freecad").call(METHOD, world.params(world.out_dir())).result(WAIT)
    finally:
        world.host.close()

    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.diagnostic == "external-missing"
    assert "FreeCAD" in (outcome.reason or "")
    assert stand_in.version_reads() == []


def test_a_stand_in_freecad_listed_as_candidate_gives_unknown_and_starts_no_provider(tmp_path: Path) -> None:
    """The stand-in says it is FreeCAD 1.1.4, which the list names a candidate, and the locator finds it by
    ``FREECADCMD``: the lookup counts a candidate as unlisted (spec 015, FR-054), so nothing runs under it."""
    stand_in = make_stand_in(tmp_path / "freecad")
    program = tmp_path / "bin" / "freecadcmd"
    program.parent.mkdir()
    program.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then echo "FreeCAD 1.1.4, Libs: 1.1.4R39000"; exit 0; fi\n'
        f'exec {stand_in.freecadcmd} "$@"\n'
    )
    program.chmod(0o755)
    listed: VersionList = read_versions(CANDIDATE_LIST.encode())
    assert listed.findings == ()
    home = tmp_path / "home"
    machine = Host(
        system="linux",
        machine="x86_64",
        home=home,
        environ={"PATH": str(program.parent), "HOME": str(home), "FREECADCMD": str(program)},
        data_dir=home / "data",
    )
    world = host_over(
        tmp_path / "world",
        stand_in,
        manifest=SHIPPED,
        name="freecad",
        freecad=FreeCADLocator(machine, versions=listed),
    )
    try:
        outcome = world.lease("freecad").call(METHOD, world.params(world.out_dir())).result(WAIT)
    finally:
        world.host.close()

    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.diagnostic == "external-missing"
    assert "candidate" in (outcome.reason or "")
    assert stand_in.version_reads() == []
