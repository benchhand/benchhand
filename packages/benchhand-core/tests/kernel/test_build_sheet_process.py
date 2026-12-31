# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet plugin run inside a saved sheet-bracket build (design-v8.7 §6 Sheet metal; M4.16a, bead bhn-hdcaj.37).

The kernel is :class:`SheetFake`, the FDM tests' :class:`~kernel.test_build_process.ProcessFake` with
``sheet-flatmat``'s ``cad-app/unfold``: it answers each of the plugin's two rounds with the real provider's recorded
reply for BRK-0001 on the fixture's press brake (``process/sheet_unfolds.json``, case ``bracket-fixture-brake``), only
for the request the plugin made, and writes the DXF at the destination the request names; it reads the STEP each request names, as the provider does. Each test reads back what
the build wrote into the job directory: ``checks.json``, the cut files and ``receipt.json``."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_core.kernel import build_job
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.process.sheet import SheetPlugin
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.unfold import OUTDATED, PROVIDER_OUTDATED
from process.sheet_support import FIXTURES, recorded
from project.save_support import World, saved, world

from kernel.test_build_process import ProcessFake

PN = "BRK-0001"
DXF = f"cut/{PN}.dxf"
BENDS = f"cut/{PN}.bends.json"
FLATMAT = "sheet-flatmat"
SHEET_CHECKS = {
    ("sheet.unfold", PN): ("pass", None),
    ("sheet.k_factor", PN): ("pass", None),
    ("sheet.min_flange", PN): ("unknown", "bend.tooling_missing"),
    ("sheet.hole_to_bend", PN): ("unknown", "bend.tooling_missing"),
    ("sheet.bend_relief", PN): ("pass", None),
    ("sheet.bend_sequence", PN): ("unknown", "bend.tooling_missing"),
    ("sheet.other_rules", PN): ("unknown", "bend.tooling_missing"),
}
"""BRK-0001's sheet results on the fixture's ``brake-a``, whose v12 isn't flatmat's catalogue die, so the checks that
need the tools stay unknown (``process/test_sheet.py``, ``bracket-fixture-brake``)."""
FOREIGN = b"not the build's\n"


def _dxf_of(round_: str) -> bytes:
    """The DXF the fake writes for one round: the probe's and the second unfold's differ."""
    return f"0\nSECTION\n2\nENTITIES\n999\n{PN} {round_}\n0\nENDSEC\n0\nEOF\n".encode()


@dataclass
class SheetFake(ProcessFake):
    """:class:`ProcessFake` with ``sheet-flatmat``'s ``cad-app/unfold``, answering each round with its recorded reply
    of ``case``, and writing ``dxf`` as the second round's DXF when given. ``unfold`` may replace the second round's
    outcome, and ``at_unfold`` runs on the job directory as the second round returns. ``read`` holds the bytes of the
    STEP each round named, as it read them."""

    case: str = "bracket-fixture-brake"
    dxf: bytes | None = None

    unfold: Callable[[], HookOutcome | ProviderFailure] | None = None
    at_unfold: Callable[[Path], None] | None = None
    read: list[bytes] = field(default_factory=list)

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> Any:
        if hook != "cad-app/unfold":
            return super().request(name, out_dir, stage, hook)
        asked = json.loads(json.dumps(stage))
        self.requests.append((name, out_dir, asked, hook))
        assert name == FLATMAT
        self.read.append(Path(asked["step"]).read_bytes())
        found = recorded()
        given = {key: value for key, value in asked.items() if key not in {"step", "dxf"}}
        probe = given == found["probes"][f"{PN}.step"]["input"]
        held = found["probes"][f"{PN}.step"] if probe else found["unfolds"][self.case]
        assert given == held["input"]  # the plugin's request, as the provider was recorded answering it
        if not probe and self.unfold is not None:
            return self.unfold()
        data = _dxf_of("probe") if probe else self.dxf or _dxf_of("unfold")
        Path(asked["dxf"]).write_bytes(data)
        sha256 = hashlib.sha256(data).hexdigest()
        dxf = VerifiedArtifact(f"{PN}.dxf", "image/vnd.dxf", "dxf", len(data), sha256, data)
        reply = held["reply"]
        if not probe and self.at_unfold is not None:
            self.at_unfold(out_dir.parents[2])
        return HookOutcome(reply["coverage"]["status"], None, dict(reply), (dxf,))


@pytest.fixture(scope="module")
def bracket(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    found = world(tmp_path_factory.mktemp("bracket"), source=FIXTURES / "sheet-bracket")
    version = saved(found.save("the bracket"))
    return found, version.version, version.version_commit


def _built(project: World, version: str, kernel: SheetFake) -> BuildDone:
    processes = Processes(ProcessRegistry.of(FdmPlugin(), SheetPlugin()), kernel)
    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), processes=processes))
    assert isinstance(done, BuildDone), done
    return done


def _json(path: Path) -> Any:
    return json.loads(path.read_bytes())


def _sheet(done: BuildDone) -> dict[tuple[str, str], tuple[str, str | None]]:
    """Each ``sheet.*`` result ``checks.json`` holds, by check and part: its status and reason."""
    checks = _json(done.job.folder / "checks.json")["checks"]
    return {
        (each["check"], each["subject"]): (each["status"], each.get("reason"))
        for each in checks
        if each["check"].startswith("sheet.")
    }


def _missing(done: BuildDone) -> list[str]:
    checks = _json(done.job.folder / "checks.json")["checks"]
    return next(each for each in checks if each["check"] == "outputs_present")["report"].get("missing", [])


def _producers(done: BuildDone) -> dict[str, str]:
    receipt = _json(done.job.folder / "receipt.json")
    return {row["role"]: row["producer"] for row in receipt["outputs"]}


def test_a_sheet_part_is_unfolded_twice_by_sheet_flatmat_over_its_verified_step(
    bracket: tuple[World, str, pygit2.Oid],
) -> None:
    """Both rounds of the sheet plugin go to ``sheet-flatmat``'s ``cad-app/unfold``, each in its own new folder
    ``process/BRK-0001/<n>/``, with the DXF written there, over the build's own copy of the STEP the kernel verified,
    ``process/BRK-0001/BRK-0001.step``, outside both folders; no kernel hook sees the sheet part."""
    project, version, _ = bracket
    kernel = SheetFake()

    done = _built(project, version, kernel)

    unfolds = [
        (name, out_dir, asked) for name, out_dir, asked, hook in kernel.requests if hook == "cad-app/unfold"
    ]
    job = done.job.folder
    assert [(name, out_dir.relative_to(job).as_posix()) for name, out_dir, _ in unfolds] == [
        (FLATMAT, f"process/{PN}/1"),
        (FLATMAT, f"process/{PN}/2"),
    ]
    copy = job / "process" / PN / f"{PN}.step"
    assert {
        (asked["step"], Path(asked["dxf"]).relative_to(out_dir).as_posix()) for _, out_dir, asked in unfolds
    } == {(str(copy), f"{PN}.dxf")}
    verified = (job / "step" / f"{PN}.step").read_bytes()
    assert kernel.read == [verified, verified]
    assert [hook for _, _, _, hook in kernel.requests if hook != "cad-app/unfold"] == []


def _foreign_step(job: Path) -> None:
    (job / "kernel" / "cadquery" / "parts" / PN / "part.step").write_bytes(FOREIGN)


def test_a_step_that_isn_t_the_verified_bytes_is_never_unfolded(
    bracket: tuple[World, str, pygit2.Oid],
) -> None:
    """The STEP BRK-0001's kernel wrote is replaced once the kernel's reply is verified, before either unfold. The
    build's one read of it for its copy finds a sha256 that isn't the verified one, so no unfold reads those bytes:
    neither cut file is written and no sheet check passes, saying why with ``build.process_unrun``."""
    project, version, _ = bracket
    kernel = SheetFake(at_parts=_foreign_step)

    done = _built(project, version, kernel)

    assert FOREIGN not in kernel.read
    assert not (done.job.folder / DXF).exists()
    assert not (done.job.folder / BENDS).exists()
    assert {DXF, BENDS} <= set(_missing(done))
    assert {status for status, _ in _sheet(done).values()} == {"unknown"}
    assert "build.process_unrun" in {each.code for each in done.findings}


def test_a_sheet_bracket_build_writes_its_cut_files_and_judges_its_sheet_checks(
    bracket: tuple[World, str, pygit2.Oid],
) -> None:
    """The build judges BRK-0001's seven sheet checks, K from the press brake's coupon row, never
    ``process.unsupported``. ``cut/BRK-0001.dxf`` is the DXF of the second unfold, the one with that K, and
    ``cut/BRK-0001.bends.json`` the plugin's bend table of it; ``outputs_present`` counts both and the receipt lists
    both, the DXF produced by ``sheet-flatmat``."""
    project, version, _ = bracket

    done = _built(project, version, SheetFake())

    job = done.job.folder
    assert _sheet(done) == SHEET_CHECKS
    assert (job / DXF).read_bytes() == _dxf_of("unfold")
    bends = _json(job / BENDS)
    assert (bends["part"], bends["thickness_mm"], len(bends["bends"]), bends["k"]["convention"]) == (
        PN,
        2.0,
        2,
        "din",
    )
    assert {bend["kFactor"] for bend in bends["bends"]} == {0.42}
    assert not {DXF, BENDS} & set(_missing(done))
    producers = _producers(done)
    assert (producers[DXF], producers[BENDS]) == (FLATMAT, "benchhand")
    receipt = {row["role"]: row for row in _json(job / "receipt.json")["outputs"]}
    assert receipt[DXF]["sha256"] == hashlib.sha256(_dxf_of("unfold")).hexdigest()


def _plant(role: str) -> Callable[[Path], None]:
    def plant(job: Path) -> None:
        (job / role).parent.mkdir(parents=True, exist_ok=True)
        (job / role).write_bytes(FOREIGN)

    return plant


def _replace(role: str) -> Callable[[Path], None]:
    def replace(job: Path) -> None:
        assert (job / role).exists()
        (job / role).unlink()
        (job / role).write_bytes(FOREIGN)

    return replace


@pytest.mark.parametrize(
    ("role", "kernel"),
    [
        pytest.param(DXF, lambda: SheetFake(at_unfold=_plant(DXF)), id="dxf there first"),
        pytest.param(BENDS, lambda: SheetFake(at_unfold=_plant(BENDS)), id="bends there first"),
        pytest.param(DXF, lambda: SheetFake(at_assemble=_replace(DXF)), id="dxf replaced once published"),
    ],
)
def test_a_cut_file_counts_only_as_the_bytes_this_build_published(
    bracket: tuple[World, str, pygit2.Oid], role: str, kernel: Callable[[], SheetFake]
) -> None:
    """A file at a cut role that this build didn't publish, there first or replaced since, is kept as it is, but the
    role is missing and the receipt doesn't list it, and ``sheet.unfold`` isn't a pass: the flat pattern it vouches
    for isn't the build's. The checks judged from the unfold's figures keep their results."""
    project, version, _ = bracket

    done = _built(project, version, kernel())

    assert (done.job.folder / role).read_bytes() == FOREIGN
    assert role in _missing(done)
    assert role not in _producers(done)
    assert _sheet(done) == {**SHEET_CHECKS, ("sheet.unfold", PN): ("unknown", "unfold.cut_missing")}


def test_the_report_agrees_with_checks_json_when_the_dxf_is_replaced_once_published(
    bracket: tuple[World, str, pygit2.Oid],
) -> None:
    """The report is drawn from the same sheet results ``checks.json`` holds: with the DXF replaced once published,
    ``sheet.unfold`` reads ``unknown`` with ``unfold.cut_missing`` in both, and the report's row says a waiver is
    required and shows no flat pattern. It passes once the build draws the report again from the results the final
    measurement leaves (bhn-vuawl, #1489)."""
    project, version, _ = bracket

    done = _built(project, version, SheetFake(at_assemble=_replace(DXF)))

    assert _sheet(done)[("sheet.unfold", PN)] == ("unknown", "unfold.cut_missing")
    (part,) = _json(done.job.folder / "report" / "report.json")["sheet"]
    unfold = part["checks"][0]
    assert (unfold["result"]["check"], unfold["result"]["status"], unfold["result"].get("reason")) == (
        "sheet.unfold",
        "unknown",
        "unfold.cut_missing",
    )
    assert unfold["release"] == "waiver required"
    assert "flat" not in part


WITHDRAWN = ("unknown", "build.output_changed")


@pytest.mark.parametrize(
    ("role", "withdrawn"),
    [
        pytest.param(BENDS, {("sheet.unfold", PN): WITHDRAWN}, id="bend table"),
        pytest.param(DXF, {("sheet.unfold", PN): WITHDRAWN}, id="dxf"),
        pytest.param(f"step/{PN}.step", dict.fromkeys(SHEET_CHECKS, WITHDRAWN), id="step"),
    ],
)
def test_a_file_removed_before_the_receipt_withdraws_the_sheet_results_judged_from_it(
    bracket: tuple[World, str, pygit2.Oid],
    monkeypatch: pytest.MonkeyPatch,
    role: str,
    withdrawn: dict[tuple[str, str], tuple[str, str]],
) -> None:
    """Just after the build writes ``checks.json``, a file of BRK-0001 is removed, and the build publishes no
    receipt. With ``cut/BRK-0001.bends.json`` gone, ``sheet.unfold`` reads ``unknown`` with ``build.output_changed``
    and the checks judged from the unfold's figures keep their results; with ``step/BRK-0001.step`` gone, every
    sheet result does, as each was judged from its unfold. Both ``checks.json`` and the build's own checks say so,
    never the passes judged over the first bytes."""
    project, version, _ = bracket
    publish = build_job.publish_in_job

    def then_remove(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            (job.folder / role).unlink()
        return published

    monkeypatch.setattr(build_job, "publish_in_job", then_remove)

    done = _built(project, version, SheetFake())

    assert [each.code for each in done.errors] == ["build.output_changed"]
    assert not (done.job.folder / "receipt.json").exists()
    checks = {(each.check, each.subject): (each.status.value, each.reason) for each in done.checks}
    for found in (_sheet(done), checks):
        assert {key: found[key] for key in SHEET_CHECKS} == {**SHEET_CHECKS, **withdrawn}
    (part,) = _json(done.job.folder / "report" / "report.json")["sheet"]
    shown = {
        (each["result"]["check"], PN): (each["result"]["status"], each["result"].get("reason"))
        for each in part["checks"]
    }
    assert {key: shown[key] for key in SHEET_CHECKS} == {**SHEET_CHECKS, **withdrawn}
    assert "flat" not in part


def _outdated() -> ProviderFailure:
    return ProviderFailure(OUTDATED, code=PROVIDER_OUTDATED, message="the provider doesn't list rich-unfold")


def _unknown() -> HookOutcome:
    reply = recorded()["unfolds"]["bracket-fixture-brake"]["reply"]
    return HookOutcome("unknown", "flatmat warned", {**reply, "coverage": {"status": "unknown"}})


@pytest.mark.parametrize(
    ("outcome", "unfold"),
    [
        pytest.param(_outdated, ("unknown", "sheet.provider_outdated"), id="provider outdated"),
        pytest.param(_unknown, ("unknown", "unfold.unproven"), id="unknown unfold"),
        pytest.param(
            lambda: ProviderFailure("timeout", code="provider.timeout", message="no reply in time"),
            ("unknown", "measurement.missing"),
            id="no reply",
        ),
    ],
)
def test_an_unfold_that_isn_t_a_verified_pass_credits_no_cut_file(
    bracket: tuple[World, str, pygit2.Oid],
    outcome: Callable[[], HookOutcome | ProviderFailure],
    unfold: tuple[str, str],
) -> None:
    """A second unfold the host didn't send to an outdated provider, one that isn't a pass, or a call that gave no
    reply, writes neither cut file: both roles are missing and ``sheet.unfold`` is never a pass, saying why."""
    project, version, _ = bracket

    done = _built(project, version, SheetFake(unfold=outcome))

    assert not (done.job.folder / DXF).exists()
    assert {DXF, BENDS} <= set(_missing(done))
    assert _sheet(done)[("sheet.unfold", PN)] == unfold
