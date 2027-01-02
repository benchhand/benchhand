# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Print plates in a build and its release (design-v8.8 §14 M6.6a; :mod:`benchhand_core.kernel.plate_stage`).

Each case saves a copy of ``tests/fixtures/lamp-fdm``, whose two FDM parts are PETG on the H2D, and builds it on
the in-process kernel of ``kernel/test_build_lock.py``, which measures every part at 40 by 30 by 20 mm, through
:func:`~benchhand_core.kernel.build_job.build_version` with :class:`~benchhand_core.kernel.plate_stage.Plates`.
:class:`Plating` answers the plates request as the provider does, with two files per plate and the readback a case
gives. The plates are planned before they are asked for, published with their digests, attached and carried into
a waived release; a plate the kernel found wrong fails its part's ``fdm.print_readback``, naming it, a reused part's
too; a plate lost before the measurement is ``output.missing``, and one lost after ``checks.json`` withdraws its
parts' passes; a part 3MF replaced before the plates are asked for makes no plate, as each item is bound to the
digest the build recorded; a part printed in a distinct manufactured state is plated from that state's STEP, reused
too; and two builds ask for the same plates and get the same bytes."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from api.kernel_support import mesh_bytes
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_core.kernel import build_job, plate_stage
from benchhand_core.kernel.attach import ATTACHED, FAILED
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.plate_stage import Plates
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome, failed
from benchhand_core.providers.diagnostics import provider_failure
from benchhand_core.release.view import Prepared, prepare
from project.save_support import World, saved, world
from release.test_release import _volume
from release.test_release_compose import FOLDER, approved, composed, entries, no_signing_key

from kernel.test_attach import _attached
from kernel.test_build_core_checks import _after_checks, _surfaces
from kernel.test_build_lock import Launching
from kernel.test_build_reuse import MANUFACTURED, Accessor
from kernel.test_build_sweep import STALLED_NOTE, timed_out

__all__ = ["no_signing_key"]  # git reads an empty home in each case, so the release tag is unsigned

FDM = ("LMP-0001", "LMP-0004")
PLATE = ("print/plates/h2d-1.3mf", "print/plates/h2d-1.step")
PASS = {"status": "pass", "failures": []}


@dataclass
class Plating(Launching):
    """:class:`Launching` that answers a ``kernel/export`` of plates: each plate's 3MF and STEP, whose text names
    the format, the plate and its items as asked, at their destinations, with the readback ``readback`` gives the
    plate, a pass by default; ``keep`` false lists no plate in the reply. It refuses a request whose item's 3MF isn't
    the bytes its sha256 names, as the provider's verified read does."""

    readback: Mapping[str, dict[str, Any]] = field(default_factory=dict)
    keep: bool = True

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> HookOutcome:
        if hook != "kernel/export" or not stage.get("plates"):
            return super().request(name, out_dir, stage, hook)
        self._dispatch(name)
        asked = json.loads(json.dumps(stage))
        self.requests.append((name, out_dir, asked, hook))
        for item in (item for plate in asked["plates"] for item in plate["items"]):
            if (
                hashlib.sha256(Path(item["print"]["path"]).read_bytes()).hexdigest()
                != item["print"]["sha256"]
            ):
                return failed(
                    provider_failure("export_failed", f"the 3MF of {item['pn']} isn't its sha256's")
                )
        rows, artifacts = [], []
        for plate in asked["plates"]:
            files = []
            for each in plate["outputs"]:
                items = json.dumps([(item["pn"], item["at_mm"]) for item in plate["items"]])
                data = f"{each['format']} of {plate['name']}: {items}".encode()
                path = Path(each["path"])
                path.write_bytes(data)
                sha256 = hashlib.sha256(data).hexdigest()
                artifacts.append(
                    VerifiedArtifact(
                        path.relative_to(out_dir).as_posix(),
                        f"model/{each['format']}",
                        f"plate-{each['format']}",
                        len(data),
                        sha256,
                        data,
                    )
                )
                files.append(
                    {"format": each["format"], "path": str(path), "sha256": sha256, "bytes": len(data)}
                )
            rows.append(
                {"name": plate["name"], "files": files, "readback": self.readback.get(plate["name"], PASS)}
            )
        output = {
            "kernel": {"name": "build123d", "version": "0.9.1"},
            "files": [],
            "checks": [],
            "readback": [],
            **({"plates": rows} if self.keep else {}),
        }
        return HookOutcome("pass", None, {"output": output}, tuple(artifacts))

    def plates_asked(self) -> list[dict[str, Any]]:
        return [asked for *_, asked, hook in self.requests if hook == "kernel/export" and asked.get("plates")]


def build(project: World, version: str, kernel: Plating) -> BuildDone:
    processes = Processes(ProcessRegistry.of(FdmPlugin()), kernel)
    call = BuildCall(version, new_ulid(), processes=processes, plates=Plates(kernel))
    done = build_version(project.open(), kernel, call, Accessor())
    assert isinstance(done, BuildDone), done
    return done


def lamp(tmp_path: Path, subfolder: str | None = None, manufactured: bool = False) -> tuple[World, str]:
    """The lamp saved, in ``subfolder`` when given; ``manufactured`` prints LMP-0001 in a distinct, flat state."""
    project = world(tmp_path, lamp=True, subfolder=subfolder) if subfolder else world(tmp_path, lamp=True)
    if manufactured:
        part = project.folder / "parts" / "LMP-0001" / "part.toml"
        part.write_text(part.read_text().replace('model = "model.py"\n', MANUFACTURED, 1))
    return project, saved(project.save("the lamp")).version


def checks_of(done: BuildDone) -> dict[tuple[str, str], dict[str, Any]]:
    found = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    return {(each["check"], each["subject"]): each for each in found}


def receipt_rows(done: BuildDone) -> dict[str, dict[str, Any]]:
    return {
        row["role"]: row for row in json.loads((done.job.folder / "receipt.json").read_bytes())["outputs"]
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_fdm_parts_are_laid_out_on_one_plate_of_the_machine_planned_and_published_with_their_digests(
    tmp_path: Path,
) -> None:
    project, version = lamp(tmp_path)
    kernel = Plating()

    done = build(project, version, kernel)

    (asked,) = kernel.plates_asked()
    (plate,) = asked["plates"]
    job = done.job.folder
    assert {key: plate[key] for key in ("name", "bed_mm", "material")} == {
        "name": "h2d-1",
        "bed_mm": [325.0, 320.0],
        "material": "petg",
    }
    assert [(item["pn"], item["at_mm"]) for item in plate["items"]] == [
        ("LMP-0001", [5.0, 5.0]),
        ("LMP-0004", [50.0, 5.0]),  # 5 mm margin, 40 mm part, 5 mm gap
    ]
    assert [item["print"] for item in plate["items"]] == [
        {"path": str(job / f"print/{pn}.3mf"), "sha256": _sha256(job / f"print/{pn}.3mf")} for pn in FDM
    ]
    assert (asked["formats"], asked["outputs"]) == ([], [])
    assert set(PLATE) <= set(done.planned)
    rows = receipt_rows(done)
    assert {role: (rows[role]["sha256"], rows[role]["producer"]) for role in PLATE} == {
        role: (_sha256(job / role), "kernel-build123d") for role in PLATE
    }
    found = checks_of(done)
    assert found[("outputs_present", "project")]["status"] == "pass"
    for pn in FDM:
        readback = found[("fdm.print_readback", pn)]
        assert readback["status"] == "pass", readback
        assert readback["report"]["plate"] == {
            "name": "h2d-1",
            "files": {"3mf": _sha256(job / PLATE[0]), "step": _sha256(job / PLATE[1])},
        }
    assert _attached(project, done).outcome == ATTACHED


def test_a_plate_with_an_item_off_the_bed_fails_that_part_s_print_readback_naming_it(tmp_path: Path) -> None:
    project, version = lamp(tmp_path)
    off = {"field": "plate.bed", "pn": "LMP-0004", "message": "LMP-0004's item spans X 330.000 to 370.000 mm"}
    kernel = Plating(readback={"h2d-1": {"status": "fail", "failures": [off]}})

    found = checks_of(build(project, version, kernel))

    failed = found[("fdm.print_readback", "LMP-0004")]
    assert failed["status"] == "fail"
    assert (
        "the print plate h2d-1 was read back and doesn't match its layout: plate.bed: LMP-0004's item spans X 330.000 to 370.000 mm"
        in (failed["message"])
    )
    other = found[("fdm.print_readback", "LMP-0001")]
    assert (other["status"], other["reason"]) == ("unknown", "readback.missing")  # its plate didn't read back


def test_a_plate_removed_before_the_measurement_is_output_missing_and_the_build_is_recorded_as_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, version = lamp(tmp_path)
    real = plate_stage.publish_in_job

    def publish(job: Any, role: str, data: bytes) -> Any:
        published = real(job, role, data)
        if role == PLATE[0]:
            (job.folder / role).unlink()
        return published

    monkeypatch.setattr(plate_stage, "publish_in_job", publish)

    done = build(project, version, Plating())

    found = checks_of(done)
    present = found[("outputs_present", "project")]
    assert (present["status"], present["reason"], present["report"]["missing"]) == (
        "fail",
        "output.missing",
        [PLATE[0]],
    )
    for pn in FDM:  # the plate isn't delivered, so its copies aren't printed (bhn-tbmso)
        readback = found[("fdm.print_readback", pn)]
        assert readback["status"] == "fail", readback
        assert f"hold 0 of the 1 copies of {pn}" in readback["message"]
    assert _attached(project, done).outcome == FAILED


def test_a_reply_that_lists_no_plate_keeps_none_and_each_planned_plate_is_output_missing(
    tmp_path: Path,
) -> None:
    project, version = lamp(tmp_path)

    done = build(project, version, Plating(keep=False))

    found = checks_of(done)
    assert found[("outputs_present", "project")]["report"]["missing"] == list(PLATE)
    assert not (done.job.folder / "print" / "plates").exists()
    assert "kernel.reply_invalid" in {each.code for each in done.findings}


@dataclass
class _SlowBounds(Plating):
    """:class:`Plating` whose plates' bounds ``inspect`` the host stopped at its deadline of 300 s."""

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> HookOutcome:
        if hook == "kernel/inspect" and out_dir.parent.name == plate_stage.PLATES_OUT:
            self.requests.append((name, out_dir, json.loads(json.dumps(stage)), hook))
            return failed(timed_out(name))
        return super().request(name, out_dir, stage, hook)


def test_a_bounds_request_the_host_stopped_at_its_deadline_is_a_timeout_naming_the_operation_not_an_invalid_reply(
    tmp_path: Path,
) -> None:
    """Bead bhn-kfh1w: the plates' bounds ``inspect`` ran past its deadline, as on a modelled thread, and the host
    stopped it. The build says so, with the operation, the hook, the deadline and the setting that raises it, never
    that the reply breaks its contract, and lays out no plate."""
    project, version = lamp(tmp_path)
    kernel = _SlowBounds()

    done = build(project, version, kernel)

    timeouts = [each for each in done.findings if each.code == "infra.provider.timeout"]
    assert [each.severity.value for each in timeouts] == ["error"], done.findings
    assert timeouts[0].message.startswith(
        "the inspect request of kernel-build123d:kernel/inspect passed its deadline of 300 s; to allow longer, set "
        '[providers.timeouts] "kernel-build123d:kernel/inspect" = <seconds> in benchhand.toml'
    ), timeouts[0].message
    # the provider's last words are kept
    assert timeouts[0].message.endswith(STALLED_NOTE), timeouts[0].message
    assert "kernel.reply_invalid" not in {each.code for each in done.findings}, done.findings
    assert kernel.plates_asked() == []


def test_two_builds_ask_for_the_same_plates_and_publish_the_same_bytes_the_second_from_reused_parts(
    tmp_path: Path,
) -> None:
    project, version = lamp(tmp_path)
    first_kernel, second_kernel = Plating(), Plating()

    first = build(project, version, first_kernel)
    second = build(project, version, second_kernel)

    def layout(kernel: Plating) -> list[Any]:
        (asked,) = kernel.plates_asked()
        return [
            (
                plate["name"],
                plate["bed_mm"],
                [(each["pn"], each["at_mm"], each["print"]["sha256"]) for each in plate["items"]],
            )
            for plate in asked["plates"]
        ]

    assert layout(first_kernel) == layout(second_kernel)
    parts = json.loads((second.job.folder / "receipt.json").read_bytes())["parts"]
    assert {row["pn"]: row["source"] for row in parts if row["pn"] in FDM} == dict.fromkeys(FDM, "reused")
    assert [(first.job.folder / role).read_bytes() for role in PLATE] == [
        (second.job.folder / role).read_bytes() for role in PLATE
    ]


def test_a_waived_lamp_release_holds_the_plates_with_the_build_s_digests(tmp_path: Path) -> None:
    """The lamp in ``<repo>/lamp-fdm``, built with its plates and attached, then prepared, approved with a waiver
    for each waivable pair and composed: the handover zip holds both plate files at their roles, with the very bytes
    the build's receipt lists."""
    project, version = lamp(tmp_path, FOLDER)
    done = build(project, version, Plating(tamper=_volume))
    assert _attached(project, done).outcome == ATTACHED
    rows = receipt_rows(done)

    approved(project, version)
    found = entries((project.folder / composed(project, version).zip).read_bytes())

    assert {role: hashlib.sha256(found[role]).hexdigest() for role in PLATE} == {
        role: rows[role]["sha256"] for role in PLATE
    }
    manifest = json.loads(found["manifest.json"])
    listed = {entry["path"]: entry["sha256"] for entry in manifest["entries"]}
    assert {role: listed[role] for role in PLATE} == {role: rows[role]["sha256"] for role in PLATE}


def test_a_part_3mf_replaced_before_the_plates_are_asked_for_binds_its_item_to_the_recorded_digest_and_no_plate_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1472 review r1, P0: each item names the sha256 the build recorded as it published the part's 3MF, never
    the digest of what the job directory holds when the plates are asked for, so the provider refuses a replaced
    file and no plate, nor a pass from it, counts."""
    project, version = lamp(tmp_path)
    recorded: dict[str, str] = {}
    real = build_job.run_plates

    def replaced(plates: Any, job: Any, inputs: Any) -> Any:
        path = job.folder / "print" / "LMP-0004.3mf"
        recorded.update({pn: _sha256(job.folder / f"print/{pn}.3mf") for pn in FDM})
        path.unlink()
        path.write_bytes(mesh_bytes("3mf", "another mesh"))
        return real(plates, job, inputs)

    monkeypatch.setattr(build_job, "run_plates", replaced)
    kernel = Plating()

    done = build(project, version, kernel)

    (asked,) = kernel.plates_asked()
    assert {item["pn"]: item["print"]["sha256"] for item in asked["plates"][0]["items"]} == recorded
    assert _sha256(done.job.folder / "print" / "LMP-0004.3mf") != recorded["LMP-0004"]
    found = checks_of(done)
    assert set(PLATE) <= set(found[("outputs_present", "project")]["report"]["missing"])
    assert not (done.job.folder / "print" / "plates").exists()
    assert found[("fdm.print_readback", "LMP-0001")]["status"] != "pass"


def test_a_part_in_a_distinct_manufactured_state_is_plated_from_its_manufacturing_step_built_and_reused(
    tmp_path: Path,
) -> None:
    """PR #1472 review r1, P0: LMP-0001 is 30 mm installed and 60 mm flat, as it is printed. Both builds measure
    and plate it from its verified manufacturing STEP, the second from its part-cache entry, so LMP-0004 sits past
    the flat part; the assembly still gets the installed STEP."""
    project, version = lamp(tmp_path, manufactured=True)
    kernels = [Plating(extents={"part.step": 30.0, "manufacture.step": 60.0}) for _ in range(2)]

    done = [build(project, version, kernel) for kernel in kernels]

    parts = json.loads((done[1].job.folder / "receipt.json").read_bytes())["parts"]
    assert {row["pn"]: row["source"] for row in parts if row["pn"] in FDM} == dict.fromkeys(FDM, "reused")
    flat = done[0].job.folder / "kernel" / "cadquery" / "parts" / "LMP-0001" / "manufacture.step"
    wanted = hashlib.sha256(flat.read_bytes()).hexdigest()
    for each, kernel in zip(done, kernels, strict=True):
        plated = [
            asked
            for _, out_dir, asked, _ in kernel.requests
            if plate_stage.PLATES_OUT in out_dir.relative_to(each.job.folder).parts
        ]
        assert len(plated) == 2  # the bounds and the plates
        # the layout reads only bounds_mm, so it asks for no strict Boolean check (bead bhn-zoiar)
        assert (plated[0]["operation"], plated[0]["strict_boolean"]) == ("inspect", False)
        for asked in plated:
            (step,) = [geometry["step"] for geometry in asked["geometry"] if geometry["pn"] == "LMP-0001"]
            assert Path(step["path"]).name == "manufacture.step"
            assert step["sha256"] == wanted
        assert [item["at_mm"] for item in plated[1]["plates"][0]["items"]] == [[5.0, 5.0], [70.0, 5.0]]
        ((_, _, stage),) = kernel.assembles
        (installed,) = [geometry for geometry in stage.geometry if geometry.pn == "LMP-0001"]
        assert Path(installed.step.path).name == "part.step"


def test_a_plate_failure_on_a_reused_part_fails_its_print_readback_and_its_release_pair(
    tmp_path: Path,
) -> None:
    """PR #1472 review r1, P0: a reused part runs no process plugin, so it has no ``fdm.print_readback`` result of
    its own; the failure its plate found on it is still its result, and its release pair is failed, not waivable.
    The other part on the plate keeps no result from a plate that is no proof of its own print files."""
    project, version = lamp(tmp_path, FOLDER)
    build(project, version, Plating(tamper=_volume))
    off = {"field": "plate.bed", "pn": "LMP-0004", "message": "LMP-0004's item spans X 330.000 to 370.000 mm"}

    done = build(
        project, version, Plating(tamper=_volume, readback={"h2d-1": {"status": "fail", "failures": [off]}})
    )

    found = checks_of(done)
    assert found[("fdm.print_readback", "LMP-0004")]["status"] == "fail"
    assert (
        "plate.bed: LMP-0004's item spans X 330.000" in found[("fdm.print_readback", "LMP-0004")]["message"]
    )
    assert found[("fdm.print_readback", "LMP-0001")]["status"] != "pass"
    assert _attached(project, done).outcome == ATTACHED
    prepared = prepare(project.open(), version)
    assert isinstance(prepared, Prepared), prepared
    pair = ("fdm.print_readback", "LMP-0004")
    assert pair in {(each.check, each.subject) for each in prepared.view.failed}
    assert pair not in {(each.check, each.subject) for each in prepared.view.waivable}


@pytest.mark.parametrize("failing", [frozenset(), frozenset({"LMP-0001"})], ids=["whole", "already failed"])
def test_a_plate_removed_after_checks_json_withdraws_its_parts_readback_and_is_output_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: frozenset[str]
) -> None:
    """PR #1472 review r1, P0: the 3MF of the plate is removed just after ``checks.json`` is published. No receipt
    names it, ``outputs_present`` counts it missing, and no part on it keeps a pass, in ``checks.json`` rewritten or
    the build's own checks: in a whole build, and in one that already failed with no sheet, where no receipt was
    due."""
    project, version = lamp(tmp_path)
    _after_checks(monkeypatch, lambda folder: (folder / PLATE[0]).unlink())

    done = build(project, version, Plating(failing=failing))

    assert not (done.job.folder / "receipt.json").exists()
    written = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    present = next(each for each in written if each["check"] == "outputs_present")
    assert (present["status"], present["reason"]) == ("fail", "output.missing")
    assert PLATE[0] in present["report"]["missing"]
    for surface in _surfaces(done):
        assert surface[("outputs_present", "project")] == ("fail", "output.missing")
        for pn in sorted(set(FDM) - failing):
            assert surface[("fdm.print_readback", pn)][0] != "pass"
    returned = {(each.check, each.subject): each for each in done.checks}
    for pn in sorted(set(FDM) - failing):
        assert (returned[("fdm.print_readback", pn)].report or {})["plate"]["files"] == {}


def test_a_part_with_copies_on_two_plates_passes_only_when_both_read_back_as_passes_and_both_are_delivered() -> (
    None
):
    """bhn-tbmso: a part the BOM counts twice can span two plates, and each plate's readback reaches its result; the
    copies count only on plates delivered, verified and with both files published, and still held."""
    own = CheckResult(
        milestone=CheckResultMilestone.build,
        check="fdm.print_readback",
        subject="P-1",
        status=CheckResultStatus.pass_,
        message="the print files read back as asked for",
    )
    passing = {"status": "pass", "failures": []}
    failing = {"status": "fail", "failures": [{"field": "plate.overlap", "pn": "P-1", "message": "overlaps"}]}
    files = {"3mf": "a" * 64, "step": "b" * 64}
    run = plate_stage.PlateRun(
        ran=True,
        plate_of={"P-1": ("mk4-1", "mk4-2")},
        copies={"mk4-1": {"P-1": 1}, "mk4-2": {"P-1": 1}},
        wanted={"P-1": 2},
        files={"mk4-1": files, "mk4-2": files},
    )

    def status(present: set[str] | None = None) -> list[CheckResultStatus]:
        return [each.status for each in plate_stage.folded([own], run, present)]

    run.readback = {"mk4-1": passing, "mk4-2": passing}
    assert status() == [CheckResultStatus.pass_]
    run.readback = {"mk4-1": passing, "mk4-2": failing}
    assert status() == [CheckResultStatus.fail]
    run.readback = {"mk4-1": passing}  # the second plate's reply never came back
    (short,) = plate_stage.folded([own], run)
    assert short.status is CheckResultStatus.fail
    assert "hold 1 of the 2 copies of P-1" in (short.message or "")
    run.readback, run.files = (
        {"mk4-1": passing, "mk4-2": passing},
        {"mk4-1": files, "mk4-2": {"3mf": "a" * 64}},
    )
    assert status() == [CheckResultStatus.fail]  # the second plate's STEP wasn't published
    run.files = {"mk4-1": files, "mk4-2": files}
    assert status({"print/plates/mk4-1.3mf", "print/plates/mk4-1.step", "print/plates/mk4-2.3mf"}) == [
        CheckResultStatus.fail
    ]  # the second plate's STEP is gone by the final measurement


def test_a_part_on_no_plate_and_a_reused_part_short_of_copies_fail_naming_both_counts() -> None:
    """bhn-tbmso: a part on no plate kept ``unknown``, and a reused part with no result of its own got nothing."""
    own = CheckResult(
        milestone=CheckResultMilestone.build,
        check="fdm.print_readback",
        subject="P-1",
        status=CheckResultStatus.pass_,
        message="the print files read back as asked for",
    )
    run = plate_stage.PlateRun(ran=True, wanted={"P-1": 2, "P-2": 1})

    (none, reused) = plate_stage.folded([own], run, parts=("P-1", "P-2"))

    assert (none.subject, none.status) == ("P-1", CheckResultStatus.fail)
    assert "hold 0 of the 2 copies of P-1" in (none.message or "")
    assert (reused.subject, reused.status) == ("P-2", CheckResultStatus.fail)
    assert "hold 0 of the 1 copies of P-2" in (reused.message or "")
