# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Print plates in a build and its release (design-v8.8 §14 M6.6a; :mod:`benchhand_core.kernel.plate_stage`).

Each case saves a copy of ``tests/fixtures/lamp-fdm``, whose two FDM parts are PETG on the H2D, and builds it on
the in-process kernel of ``kernel/test_build_lock.py``, which measures every part at 40 by 30 by 20 mm, through
:func:`~benchhand_core.kernel.build_job.build_version` with :class:`~benchhand_core.kernel.plate_stage.Plates`.
:class:`Plating` answers the plates request as the provider does, with two files per plate and the readback a case
gives. The plates are planned before they are asked for, published with their digests, attached and carried into
a waived release; a plate the kernel found wrong fails its part's ``fdm.print_readback``, naming it; a plate lost
before the measurement is ``output.missing``; and two builds ask for the same plates and get the same bytes."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.kernel import plate_stage
from benchhand_core.kernel.attach import ATTACHED, FAILED
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.plate_stage import Plates
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from project.save_support import World, saved, world
from release.test_release import _volume
from release.test_release_compose import FOLDER, approved, composed, entries, no_signing_key

from kernel.test_attach import _attached
from kernel.test_build_lock import Launching
from kernel.test_build_reuse import Accessor

__all__ = ["no_signing_key"]  # git reads an empty home in each case, so the release tag is unsigned

FDM = ("LMP-0001", "LMP-0004")
PLATE = ("print/plates/h2d-1.3mf", "print/plates/h2d-1.step")
PASS = {"status": "pass", "failures": []}


@dataclass
class Plating(Launching):
    """:class:`Launching` that answers a ``kernel/export`` of plates: each plate's 3MF and STEP, whose text names
    the format, the plate and its items as asked, at their destinations, with the readback ``readback`` gives the
    plate, a pass by default; ``keep`` false lists no plate in the reply."""

    readback: Mapping[str, dict[str, Any]] = field(default_factory=dict)
    keep: bool = True

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> HookOutcome:
        if hook != "kernel/export" or not stage.get("plates"):
            return super().request(name, out_dir, stage, hook)
        self._dispatch(name)
        asked = json.loads(json.dumps(stage))
        self.requests.append((name, out_dir, asked, hook))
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


def lamp(tmp_path: Path, subfolder: str | None = None) -> tuple[World, str]:
    project = world(tmp_path, lamp=True, subfolder=subfolder) if subfolder else world(tmp_path, lamp=True)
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
        "the plate h2d-1 reads back wrong: plate.bed: LMP-0004's item spans X 330.000 to 370.000 mm"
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
    for pn in FDM:
        readback = found[("fdm.print_readback", pn)]
        assert (readback["status"], readback["reason"]) == ("unknown", "readback.missing")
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
