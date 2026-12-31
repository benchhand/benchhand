# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The managed FreeCAD download inside setup (spec 009, FR-033 to FR-035, FR-068; SC-004; bead bhn-unr7; ledger
009-M11; spec 015's download step, FR-064, FR-065).

Nothing here is a fake of spec 015's step: ``FreecadDownloadSource`` runs the real ``install_offered`` over a
controlled local transport and a stand-in AppImage that unpacks itself, so a digest check, a staging folder, a limit
and a rename are the shipped ones. The machine is a Linux x86-64 host of the test's own, whose managed folder lies
under the test's data folder. The other steps of the run are doubles: ``double.chromium`` is a step that needs no
FreeCAD and ``double.addons`` one that does, each writing a marker file when it runs. The planner runs them in plan
order, so a case shows that only the download fails and only what needs FreeCAD is skipped. The case of a pin that
changes between the review and the apply runs the real solver source beside it, over a stand-in bundle."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import main
from benchhand_contracts.models.env.setup_schema import SetupStep
from benchhand_core.env import freecad_download
from benchhand_core.env import limits as env_limits
from benchhand_core.env import setup_tool as env_tools
from benchhand_core.env.freecad_check import NO_DOWNLOAD_FIX
from benchhand_core.env.freecad_download import FREECAD_STAGING_STEP, FreecadDownloadSource
from benchhand_core.env.setup import (
    FREECAD_DOWNLOAD_STEP,
    FREECAD_MANUAL_STEP,
    SetupContext,
    SetupInput,
    SetupOutcome,
    SetupPlanner,
    StepDone,
    StepOutcome,
    StepSource,
)
from benchhand_core.env.solvers import SOLVER_STEP, SolverSource
from benchhand_core.freecad import install
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.install import STAGING_PREFIX, Installed, install_offered
from benchhand_core.freecad.lookup import PATH_NAMES, Absent, Selected, lookup
from benchhand_core.freecad.versions import FILE_NAME, VersionList, download_for, read_versions, shipped
from repo_support import CHECKOUT

IMAGE = b"""#!/bin/sh
[ "$1" = "--appimage-extract" ] || exit 2
mkdir -p squashfs-root/usr/bin
echo '#!/bin/sh' > squashfs-root/usr/bin/freecadcmd
echo "echo 'FreeCAD 1.1.4, Libs: 1.1.4R39000'" >> squashfs-root/usr/bin/freecadcmd
chmod 755 squashfs-root/usr/bin/freecadcmd
"""
"""A stand-in AppImage: ``--appimage-extract`` unpacks a ``freecadcmd`` that reports FreeCAD 1.1.4."""
UNSTARTABLE = IMAGE.replace(b"echo '#!/bin/sh'", b"echo '#!/nonexistent/interpreter'")
"""A stand-in AppImage, pinned like any other, whose ``freecadcmd`` is an executable file that can't be started: its
interpreter doesn't exist."""
FEA_BEAM = CHECKOUT / "tests" / "fixtures" / "fea-beam"
LINUX_X86 = "linux-x86_64"
WITHOUT_FREECAD = ["drawings", "assemblies", "FEA"]
SETUP_FIX = "Run benchhand setup to download a supported FreeCAD."


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def listing(version: str = "1.1.4", image: bytes = IMAGE, *, platform: str = LINUX_X86) -> VersionList:
    """A list with one ``supported`` version that has a download for ``platform`` of the bytes ``image``."""
    text = (
        f'[[versions]]\nversion = "{version}"\nstatus = "supported"\nrelease_url = "https://example.com/{version}"\n'
        f'checksums_url = "https://example.com/{version}/"\n\n[[versions.platforms]]\nname = "{platform}"\n'
        f'kind = "appimage"\nurl = "https://example.com/{version}/{platform}.appimage"\nsha256 = "{sha(image)}"\n'
    )
    listed = read_versions(text.encode())
    assert listed.findings == ()
    return listed


class Blocks:
    def __init__(self, blocks: Iterator[bytes]) -> None:
        self.blocks = blocks

    def read(self, size: int, /) -> bytes:
        return next(self.blocks, b"")


class Served:
    """A local transport: the blocks ``blocks()`` makes for each open, and ``on_open`` run at each open. It records
    each url it was asked for, so ``opened == []`` means no connection and no byte."""

    def __init__(
        self,
        blocks: Callable[[], Iterator[bytes]] = lambda: iter([IMAGE]),
        on_open: Callable[[], None] | None = None,
    ) -> None:
        self.blocks = blocks
        self.on_open = on_open
        self.opened: list[str] = []

    def __call__(self, url: str, deadline: float) -> contextlib.AbstractContextManager[Blocks]:
        self.opened.append(url)
        if self.on_open is not None:
            self.on_open()
        return contextlib.nullcontext(Blocks(self.blocks()))


def planned(identifier: str, **fields: Any) -> SetupStep:
    values = {
        "id": identifier,
        "title": f"Set up {identifier}",
        "reason": "It is missing.",
        "kind": "automatic",
        "needs_freecad": False,
        "state": "planned",
    }
    return SetupStep.model_validate(values | fields)


@dataclass
class Others:
    """The steps beside the download: ``double.chromium`` needs no FreeCAD, ``double.addons`` does."""

    effects: Path
    ran: list[str] = field(default_factory=list)
    name: str = "double.others"

    def plan(self, context: SetupContext) -> list[SetupStep]:
        return [
            planned("double.chromium", destination="~/effects/double.chromium"),
            planned("double.addons", needs_freecad=True, destination="~/effects/double.addons"),
        ]

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        self.ran.append(step.id)
        (self.effects / step.id).write_text("ran")
        return StepDone()


def _path_without_freecad() -> str:
    """``PATH`` less every folder that holds a ``freecadcmd``, so a FreeCAD on the machine running the test is never
    the one the lookup finds. The other folders stay: the stand-in AppImage needs ``mkdir`` and ``chmod``."""
    folders = os.environ["PATH"].split(os.pathsep)
    return os.pathsep.join(
        folder for folder in folders if not any(os.path.lexists(Path(folder) / name) for name in PATH_NAMES)
    )


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Host:
    """A Linux x86-64 machine with no FreeCAD, whose managed folder lies under the test's data folder. It is the
    ``Host.current()`` of the test, so ``doctor`` and setup see the same machine."""
    path = _path_without_freecad()
    monkeypatch.setenv("PATH", path)
    host = Host(
        system="linux",
        machine="x86_64",
        home=tmp_path / "home",
        environ={"PATH": path},
        data_dir=tmp_path / "data",
    )
    monkeypatch.setattr(Host, "current", classmethod(lambda cls: host))
    return host


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project folder with a ``benchhand.toml``, the working directory of the run."""
    root = tmp_path / "project"
    root.mkdir()
    (root / "benchhand.toml").write_text("[audit]\nretention_days = 30\n")
    monkeypatch.chdir(root)
    return root


@pytest.fixture
def others(tmp_path: Path) -> Others:
    effects = tmp_path / "effects"
    effects.mkdir()
    return Others(effects)


def apply(sources: list[StepSource], root: Path, *, download: bool = True) -> SetupOutcome:
    """Review the plan, then apply it with consent, as the CLI's two calls do."""
    planner = SetupPlanner(sources, None)
    reviewed = planner.plan(root).result.plan_sha256
    arguments = SetupInput(apply=True, consent=True, download_freecad=download, plan_sha256=reviewed)
    return planner.call(root, arguments)


def states(outcome: SetupOutcome) -> list[tuple[str, str]]:
    return [(step.id, step.state.value) for step in outcome.result.steps]


def codes(outcome: SetupOutcome) -> list[str]:
    return [finding.code for finding in outcome.findings]


def state(folder: Path) -> dict[str, tuple[str, int]]:
    """Every path under ``folder`` with its bytes or link target and its modification time."""
    return {
        str(path.relative_to(folder)): (
            "" if path.is_dir() else path.read_text(),
            path.lstat().st_mtime_ns,
        )
        for path in sorted(folder.rglob("*"))
    }


def names(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


def doctor_freecad(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """The ``freecad`` check of ``benchhand doctor --json``, with the report's own status."""
    with pytest.raises(SystemExit):
        main(["doctor", "--json"])
    report = json.loads(capsys.readouterr().out)["payload"]
    checks = {check["id"]: check for check in report["checks"]}
    return {**checks["freecad"], "report_status": report["status"]}


FAILED = [("freecad.download", "failed"), ("double.chromium", "done"), ("double.addons", "skipped")]


def run_failing(
    machine: Host, project: Path, others: Others, served: Served, listed: VersionList | None = None
) -> SetupOutcome:
    """Run setup with the download over ``served``: the real step first, then the doubles."""
    download = FreecadDownloadSource(machine, versions=listed or listing(), transport=served)
    return apply([download, others], project)


def assert_isolated(outcome: SetupOutcome, code: str, others: Others, machine: Host) -> None:
    """Only the download failed, with ``code``; the step that needs FreeCAD was skipped, the other ran, and no usable
    FreeCAD is left."""
    by_id = dict(states(outcome))
    assert (by_id["freecad.download"], by_id["double.chromium"], by_id["double.addons"]) == (
        "failed",
        "done",
        "skipped",
    )
    assert codes(outcome) == [code]
    assert outcome.result.unavailable == WITHOUT_FREECAD
    assert others.ran == ["double.chromium"]
    assert isinstance(lookup(machine, versions=listing()), Absent)


def test_network_failure_isolated(machine: Host, project: Path, others: Others) -> None:
    """FR-035: a download that breaks mid-transfer fails only its step, and setup runs the steps that need no
    FreeCAD."""

    def broken() -> Iterator[bytes]:
        yield IMAGE[:10]
        raise ConnectionResetError(104, "Connection reset by peer")

    outcome = run_failing(machine, project, others, Served(broken))

    assert_isolated(outcome, "freecad.download_failed", others, machine)
    assert [finding.action for finding in outcome.findings] == [
        "check the network and the managed folder, then run `benchhand setup` again"
    ]
    assert not (machine.managed_root / "1.1.4").exists()


def test_digest_mismatch_isolated(machine: Host, project: Path, others: Others) -> None:
    """FR-034, FR-035, SC-004: bytes that aren't the listed ones are refused on their SHA-256, leave no usable FreeCAD,
    and skip only the step that needs FreeCAD."""
    outcome = run_failing(machine, project, others, Served(lambda: iter([IMAGE + b"!"])))

    assert_isolated(outcome, "freecad.download_digest_mismatch", others, machine)
    skipped = next(step for step in outcome.result.steps if step.id == "double.addons")
    assert skipped.skip_reason == "It needs FreeCAD, and the download was refused on its SHA-256."
    assert not (machine.managed_root / "1.1.4").exists()


def test_fetch_limit_isolated(
    machine: Host, project: Path, others: Others, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-068, S7: a transfer past the byte cap stops with its finding and its staging removed, and the step that
    needs no FreeCAD still runs."""
    monkeypatch.setattr(env_limits, "DOWNLOAD_MAX_BYTES", 10_000)
    read: list[int] = []

    def endless() -> Iterator[bytes]:
        while True:
            read.append(1)
            yield b"x" * 1024

    outcome = run_failing(machine, project, others, Served(endless))

    assert_isolated(outcome, "freecad.download_limit", others, machine)
    assert len(read) == 10
    assert [path for path in names(machine.managed_root) if path.startswith(".staging")] == []


def test_publish_destination_link_refused(
    machine: Host, project: Path, others: Others, tmp_path: Path
) -> None:
    """FR-068, S4: the destination replaced by a link while the install was staged is refused, and nothing is written
    outside the managed folder."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_text("mine")
    destination = machine.managed_root / "1.1.4"

    def replaced() -> None:
        destination.symlink_to(elsewhere)

    outcome = run_failing(machine, project, others, Served(on_open=replaced))

    assert states(outcome) == FAILED
    assert codes(outcome) == ["freecad.install_conflict"]
    assert os.readlink(destination) == str(elsewhere)
    assert names(elsewhere) == ["keep.txt"]
    assert others.ran == ["double.chromium"]


def test_interrupted_publication_keeps_install(
    machine: Host,
    project: Path,
    others: Others,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """FR-068, S4: a run stopped between staging and publication leaves the FreeCAD that is there as it was, and
    ``doctor``'s FreeCAD check still passes for it. The list this run offers has 1.1.5 only, so 1.1.4, the shipped
    list's supported version, is the one that works."""
    served = Served()
    assert isinstance(
        install_offered(machine, consent=True, versions=listing("1.1.4"), transport=served), Installed
    )
    before = state(machine.managed_root / "1.1.4")
    served.opened.clear()
    newer = IMAGE.replace(b"1.1.4", b"1.1.5")
    served.blocks = lambda: iter([newer])

    def refuse(*arguments: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(install, "rename_noreplace", refuse)

    outcome = run_failing(machine, project, others, served, listing("1.1.5", newer))

    assert states(outcome) == FAILED
    assert codes(outcome) == ["freecad.download_failed"]
    assert len(served.opened) == 1
    assert state(machine.managed_root / "1.1.4") == before
    assert not (machine.managed_root / "1.1.5").exists()
    assert [name for name in names(machine.managed_root) if name.startswith(".staging")] == []
    freecad = doctor_freecad(capsys)
    assert freecad["status"] == "pass"


def test_doctor_after_failed_download(
    machine: Host, project: Path, others: Others, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-035, SC-004: after a failed download ``doctor``'s FreeCAD check warns and names ``benchhand setup``, and it
    is optional, so the report's status is the one it has with FreeCAD installed."""
    run_failing(machine, project, others, Served(lambda: iter([IMAGE + b"!"])))

    failed = doctor_freecad(capsys)

    assert (failed["status"], failed["required"], failed["fix"]) == ("warn", False, SETUP_FIX)
    assert "drawings, assemblies and FEA are unavailable" in failed["reason"]

    assert isinstance(
        install_offered(machine, consent=True, versions=listing(), transport=Served()), Installed
    )
    installed = doctor_freecad(capsys)
    assert installed["status"] == "pass"
    assert installed["report_status"] == failed["report_status"]


def test_no_consent_no_bytes(
    machine: Host,
    project: Path,
    others: Others,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """FR-033, SC-004: with no consent, and with consent to the plan but not to the download, setup opens no
    connection and fetches 0 bytes."""
    served = Served()
    download = FreecadDownloadSource(machine, versions=listing(), transport=served)
    monkeypatch.setattr(env_tools, "installed_sources", lambda: (download, others))
    monkeypatch.setattr(env_tools, "_provider_sources", lambda inputs, report: ())  # no provider build

    with pytest.raises(SystemExit) as refused:
        main(["setup", "--json"])
    assert refused.value.code == 1
    assert json.loads(capsys.readouterr().out)["findings"][0]["code"] == "setup.consent_missing"
    assert (served.opened, others.ran, machine.managed_root.exists()) == ([], [], False)

    declined = apply([download, others], project, download=False)
    assert states(declined) == [
        ("freecad.download", "skipped"),
        ("double.chromium", "done"),
        ("double.addons", "skipped"),
    ]
    assert codes(declined) == ["setup.freecad_declined"]
    assert declined.result.unavailable == WITHOUT_FREECAD
    assert (served.opened, others.ran, machine.managed_root.exists()) == ([], ["double.chromium"], False)


def test_setup_installs_a_supported_freecad_and_runs_what_needs_it(
    machine: Host, project: Path, others: Others
) -> None:
    """FR-034: the managed download installs the offered version into its own folder under the managed folder, after
    which the lookup finds it and the step that needs FreeCAD runs."""
    served = Served()

    outcome = run_failing(machine, project, others, served)

    assert states(outcome) == [
        ("freecad.download", "done"),
        ("double.chromium", "done"),
        ("double.addons", "done"),
    ]
    assert outcome.result.unavailable == []
    assert served.opened == ["https://example.com/1.1.4/linux-x86_64.appimage"]
    assert outcome.written == (str(machine.managed_root / "1.1.4"),)
    found = lookup(machine, versions=listing())
    assert isinstance(found, Selected) and found.version == "1.1.4" and found.source.value == "managed"


def test_the_plan_offers_only_a_supported_version_for_this_platform(machine: Host, project: Path) -> None:
    """FR-034: the step names the one download the list offers for this machine, and the plan binds its URL and
    SHA-256; a list with a download for another platform only offers none, so the step is manual."""
    download = FreecadDownloadSource(machine, versions=listing(), transport=Served())
    [step] = SetupPlanner([download], None).plan(project).result.steps
    assert (step.id, step.kind.value, step.destination) == (
        FREECAD_DOWNLOAD_STEP,
        "automatic",
        str(machine.managed_root / "1.1.4"),
    )
    assert [(item.url, item.sha256) for item in step.downloads or []] == [
        ("https://example.com/1.1.4/linux-x86_64.appimage", sha(IMAGE))
    ]

    elsewhere = FreecadDownloadSource(machine, versions=listing(platform="linux-aarch64"), transport=Served())
    [manual] = SetupPlanner([elsewhere], None).plan(project).result.steps
    assert (manual.id, manual.kind.value, manual.downloads, manual.destination) == (
        FREECAD_MANUAL_STEP,
        "manual",
        None,
        None,
    )


def test_no_download_is_offered_where_a_fixed_freecad_is_supported(machine: Host, project: Path) -> None:
    """FR-032: with a supported FreeCAD there, the plan has no step; with FREECADCMD naming one that isn't supported
    setup plans a manual step, since a download would never replace it."""
    served = Served()
    assert isinstance(install_offered(machine, consent=True, versions=listing(), transport=served), Installed)
    served.opened.clear()
    download = FreecadDownloadSource(machine, versions=listing(), transport=served)
    assert SetupPlanner([download], None).plan(project).result.steps == []

    elsewhere = FreecadDownloadSource(machine, versions=listing("1.1.5"), transport=served)
    assert [step.id for step in SetupPlanner([elsewhere], None).plan(project).result.steps] == [
        FREECAD_DOWNLOAD_STEP
    ]

    pinned = Host(
        **{**machine.__dict__, "environ": {**machine.environ, "FREECADCMD": "/nonexistent/freecadcmd"}}
    )
    fixed = FreecadDownloadSource(pinned, versions=listing(), transport=served)
    assert [step.id for step in SetupPlanner([fixed], None).plan(project).result.steps] == [
        FREECAD_MANUAL_STEP
    ]
    assert served.opened == []


def test_a_manual_freecad_step_leaves_what_needs_it_unavailable(
    machine: Host, project: Path, others: Others
) -> None:
    """FR-035: where nothing can be downloaded, the steps that need FreeCAD are skipped and the report names what
    stays unavailable; the others run."""
    download = FreecadDownloadSource(machine, versions=listing(platform="linux-aarch64"), transport=Served())

    outcome = apply([download, others], project)

    assert states(outcome) == [
        ("freecad.manual", "planned"),
        ("double.chromium", "done"),
        ("double.addons", "skipped"),
    ]
    assert outcome.result.unavailable == WITHOUT_FREECAD
    assert others.ran == ["double.chromium"]


def test_setup_download_stamp(
    machine: Host, project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-058: the stamp lists spec 28's supported-versions list, which holds the download manifest, under the
    ``package`` root, by the digest of the bytes the plan was made from."""
    import benchhand_core

    served = Served(lambda: iter([IMAGE]))
    download = FreecadDownloadSource(machine, transport=served)  # the shipped list, whose digest IMAGE isn't
    monkeypatch.setattr(env_tools, "installed_sources", lambda: (download,))
    monkeypatch.setattr(env_tools, "_provider_sources", lambda inputs, report: ())  # no provider build

    with pytest.raises(SystemExit) as left:
        main(["setup", "--yes", "--json"])

    assert left.value.code == 1
    envelope = json.loads(capsys.readouterr().out)
    package = Path(benchhand_core.__file__).parent
    expected = sha((package / "freecad" / "freecad-versions.toml").read_bytes())
    assert [
        (item.get("root"), item["path"], item["sha256"]) for item in envelope["provenance"]["inputs"]
    ] == [
        (None, "benchhand.toml", sha((project / "benchhand.toml").read_bytes())),
        ("package", "freecad/freecad-versions.toml", expected),
    ]
    assert [finding["code"] for finding in envelope["findings"]] == ["freecad.download_digest_mismatch"]


def _break_the_install(machine: Host) -> Served:
    """Install the good stand-in, then delete its ``freecadcmd`` and keep its ``install.json``: a record alone."""
    served = Served()
    installed = install_offered(machine, consent=True, versions=listing(), transport=served)
    assert isinstance(installed, Installed)
    (installed.folder / installed.record.freecadcmd).unlink()
    served.opened.clear()
    return served


@pytest.mark.parametrize("case", ["fresh", "existing"])
def test_setup_does_not_credit_an_unstartable_freecad(
    case: str, machine: Host, project: Path, others: Others, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-035: the download step is done only for a FreeCAD whose recorded ``freecadcmd`` starts and reports the
    offered version. A fresh, correctly pinned archive whose ``freecadcmd`` can't be started is never published; an
    install already there whose ``freecadcmd`` is gone is reported failed, kept as it is, and not fetched again. Either
    way what needs FreeCAD is skipped and unavailable, and doctor doesn't pass FreeCAD."""
    if case == "fresh":
        served, listed, code = (
            Served(lambda: iter([UNSTARTABLE])),
            listing(image=UNSTARTABLE),
            "freecad.extract_refused",
        )
    else:
        served, listed, code = _break_the_install(machine), listing(), "freecad.install_conflict"
    record = machine.managed_root / "1.1.4" / "install.json"
    kept = record.read_bytes() if case == "existing" else None

    outcome = run_failing(machine, project, others, served, listed)

    assert states(outcome) == FAILED
    assert codes(outcome) == [code]
    assert outcome.result.unavailable == WITHOUT_FREECAD
    assert others.ran == ["double.chromium"]
    assert [name for name in names(machine.managed_root) if name.startswith(STAGING_PREFIX)] == []
    if case == "fresh":
        assert len(served.opened) == 1
        assert not (machine.managed_root / "1.1.4").exists()
    else:
        assert served.opened == []
        assert record.read_bytes() == kept
    assert doctor_freecad(capsys)["status"] != "pass"


def _bundle(root: Path, record: dict[str, str]) -> None:
    """A managed FreeCAD 1.1.4 install at ``root`` with gmsh 4.15.0 and ccx 2.23 beside its ``freecadcmd``, as the
    real AppImage carries them, and ``record`` as its ``install.json``."""
    programs = {
        "freecadcmd": "echo 'FreeCAD 1.1.4'",
        "gmsh": "echo 4.15.0",
        "ccx": "printf '\\n  This is Version 2.23\\n'",
    }
    (root / "usr" / "bin").mkdir(parents=True)
    for name, body in programs.items():
        program = root / "usr" / "bin" / name
        program.write_text(f"#!/bin/sh\n{body}\n")
        program.chmod(0o755)
    (root / "install.json").write_text(json.dumps(record))


class Manifest:
    """The ``benchhand_core.freecad`` package as the download source reads it: its supported list is ``current``,
    the shipped bytes until a test changes it."""

    def __init__(self) -> None:
        self.current = shipped_bytes()

    def __truediv__(self, name: str) -> Manifest:
        assert name == FILE_NAME
        return self

    def read_bytes(self) -> bytes:
        return self.current


def shipped_bytes() -> bytes:
    import benchhand_core

    return (Path(benchhand_core.__file__).parent / "freecad" / FILE_NAME).read_bytes()


def test_setup_refuses_when_the_bundle_pin_changes_between_calls(
    machine: Host,
    project: Path,
    others: Others,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """FR-058, FR-067: one read of the supported list serves every source of a plan. A project with load cases and a
    managed FreeCAD 1.1.4 whose bundled gmsh and ccx match the shipped pin plans only an independent step at review.
    When only that pin changes before the apply, the solver judges the new bytes too: the bundle no longer matches, so
    the apply is refused with the new plan, which has the solver step, its stamp names the new list, and nothing
    ran."""
    shutil.copytree(FEA_BEAM / "parts", project / "parts")
    entry = shipped().find("1.1.4")
    assert entry is not None and machine.platform is not None
    pin = download_for(entry, machine.platform)
    assert pin is not None
    record = {
        "version": "1.1.4",
        "platform": pin.name.value,
        "kind": pin.kind.value,
        "url": pin.url,
        "sha256": pin.sha256,
        "freecadcmd": "usr/bin/freecadcmd",
        "installed_at": "2026-12-23T12:00:00Z",
    }
    _bundle(machine.managed_root / "1.1.4", record)
    without_tools = os.pathsep.join(
        folder
        for folder in machine.environ["PATH"].split(os.pathsep)
        if not any(os.path.lexists(Path(folder) / name) for name in ("gmsh", "ccx"))
    )
    host = Host(**{**machine.__dict__, "environ": {"PATH": without_tools}})
    changed = shipped_bytes().replace(pin.sha256.encode(), b"0" * 64)
    manifest = Manifest()
    monkeypatch.setattr(freecad_download, "files", lambda package: manifest)
    # The pin changes once the review's plan is made: the independent source plans last.
    independent = Independent(others.effects, lambda: setattr(manifest, "current", changed))
    sources = (FreecadDownloadSource(host, transport=Served()), SolverSource(host), independent)
    monkeypatch.setattr(env_tools, "installed_sources", lambda: sources)
    monkeypatch.setattr(env_tools, "_provider_sources", lambda inputs, report: ())  # no provider build
    reviewed = SetupPlanner(sources, None).plan(project).result
    assert [step.id for step in reviewed.steps] == ["double.independent"]  # the bundle's tools are credited
    manifest.current = shipped_bytes()

    with pytest.raises(SystemExit) as left:
        main(["setup", "--yes", "--json"])

    envelope = json.loads(capsys.readouterr().out)
    assert left.value.code == 1
    assert [finding["code"] for finding in envelope["findings"]][0] == "setup.plan_changed"
    assert [step["id"] for step in envelope["payload"]["steps"]] == [SOLVER_STEP, "double.independent"]
    assert [item["sha256"] for item in envelope["provenance"]["inputs"] if item.get("root") == "package"] == [
        sha(changed)
    ]
    assert (independent.ran, names(others.effects)) == ([], [])


@dataclass
class Independent:
    """A step that needs no FreeCAD and no solver, writing a marker file when it runs."""

    effects: Path
    after_plan: Callable[[], None]
    """Run at each plan of this source."""
    ran: list[str] = field(default_factory=list)
    name: str = "double.independent"

    def plan(self, context: SetupContext) -> list[SetupStep]:
        self.after_plan()
        return [planned("double.independent", destination="~/effects/double.independent")]

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        self.ran.append(step.id)
        (self.effects / step.id).write_text("ran")
        return StepDone()


def test_setup_removes_the_staging_a_download_killed_after_its_rename_left(
    machine: Host, project: Path, others: Others, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-068: a run killed after its rename, before it removed its staging folder, leaves the working install and
    the archive beside it. The next setup plans the staging step, and with consent removes the staging folder,
    fetches nothing and leaves the install as it was."""
    with monkeypatch.context() as killed:
        killed.setattr(
            install, "_remove_owned", lambda folder, notes: None
        )  # the kill: no cleanup after the rename
        assert isinstance(
            install_offered(machine, consent=True, versions=listing(), transport=Served()), Installed
        )
    [staging] = [name for name in names(machine.managed_root) if name.startswith(STAGING_PREFIX)]
    assert names(machine.managed_root / staging) == ["download.appimage"]
    before = state(machine.managed_root / "1.1.4")
    served = Served()
    download = FreecadDownloadSource(machine, versions=listing(), transport=served)

    outcome = apply([download, others], project)

    assert states(outcome) == [
        (FREECAD_STAGING_STEP, "done"),
        ("double.chromium", "done"),
        ("double.addons", "done"),
    ]
    assert served.opened == []
    assert state(machine.managed_root / "1.1.4") == before
    assert [name for name in names(machine.managed_root) if name.startswith(STAGING_PREFIX)] == []
    assert SetupPlanner([download], None).plan(project).result.steps == []


@dataclass
class HoldsVersionLock:
    """A source that, from its second plan on, holds the real version flock of ``version`` until ``release``: the
    planning of the apply call, which comes after the review's, so another installer takes the lock after the plan
    of the FreeCAD source."""

    lock: Path
    plans: int = 0
    descriptor: int | None = None
    name: str = "double.holder"

    def plan(self, context: SetupContext) -> list[SetupStep]:
        self.plans += 1
        if self.plans == 2:
            self.descriptor = os.open(self.lock, os.O_RDWR | os.O_CREAT, 0o600)
            fcntl.flock(self.descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return []

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        raise AssertionError(step.id)

    def release(self) -> None:
        assert self.descriptor is not None
        os.close(self.descriptor)
        self.descriptor = None


def test_setup_does_not_credit_staging_cleanup_when_the_version_lock_becomes_busy(
    machine: Host, project: Path
) -> None:
    """Another installer taking the version lock after the plan is ordinary concurrency. The folder stays, and the
    step is skipped with a reason naming it and the lock, never done; once the lock is free a rerun removes it."""
    with pytest.MonkeyPatch.context() as killed:
        killed.setattr(install, "_remove_owned", lambda folder, notes: None)
        assert isinstance(
            install_offered(machine, consent=True, versions=listing(), transport=Served()), Installed
        )
    [staging] = [name for name in names(machine.managed_root) if name.startswith(STAGING_PREFIX)]
    before = state(machine.managed_root / staging)
    served = Served()
    download = FreecadDownloadSource(machine, versions=listing(), transport=served)
    holder = HoldsVersionLock(machine.managed_root / ".1.1.4.lock")

    busy = apply([download, holder], project)

    [step] = busy.result.steps
    assert (step.id, step.state.value) == (FREECAD_STAGING_STEP, "skipped")
    assert step.skip_reason is not None
    assert staging in step.skip_reason and ".1.1.4.lock" in step.skip_reason
    assert state(machine.managed_root / staging) == before
    assert served.opened == []

    holder.release()
    again = apply([download], project)

    assert states(again) == [(FREECAD_STAGING_STEP, "done")]
    assert [name for name in names(machine.managed_root) if name.startswith(STAGING_PREFIX)] == []
    assert served.opened == []


def test_a_machine_with_no_download_gets_the_manual_step_from_setup_and_doctor(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-034, FR-035: on an Intel Mac, which the shipped list offers no download for, setup plans the manual step
    and doctor gives the same instruction, naming ``benchhand setup`` without promising a download."""
    path = _path_without_freecad()
    monkeypatch.setenv("PATH", path)
    intel = Host(
        system="macos",
        machine="x86_64",
        home=tmp_path / "home",
        environ={"PATH": path},
        data_dir=tmp_path / "data",
    )
    monkeypatch.setattr(Host, "current", classmethod(lambda cls: intel))
    assert intel.platform is None

    [step] = SetupPlanner([FreecadDownloadSource(intel, transport=Served())], None).plan(project).result.steps
    freecad = doctor_freecad(capsys)

    assert (step.id, step.kind.value) == (FREECAD_MANUAL_STEP, "manual")
    assert step.reason.endswith(NO_DOWNLOAD_FIX)
    assert (freecad["status"], freecad["fix"]) == ("warn", NO_DOWNLOAD_FIX)
    assert "benchhand setup" in freecad["fix"] and "download" not in freecad["fix"]
