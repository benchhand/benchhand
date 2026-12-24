# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A saved lamp-fdm built through a job directory (design-v8.7 §5 Build, §3 Build tree; M3.7, bead bhn-ni4ib.8).

The kernel is an in-process stand-in for the ``kernel/build`` hook: it answers each requested part with a pass and
one STEP artifact, as the host gives a verified one, or fails the parts a test names. What the build writes into
the job directory, its STEP roles, ``checks.json`` and ``receipt.json``, is read back and checked against the
generated contracts. The end-to-end run through the real provider host is ``api/test_build_tools.py``."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildPartsInput,
    KernelBuildPartsOutput,
    KernelName,
)
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.providers.artifacts import VerifiedArtifact
from project.save_support import World, saved, world

CHECKS = "https://benchhand.dev/contracts/store/checks.schema.json"
RECEIPT = "https://benchhand.dev/contracts/store/receipt.schema.json"
LAMP_PARTS = ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]
MADE = ["LMP-0001", "LMP-0004"]
"""The lamp's made parts: the plan has a STEP role for each, and the scene's other parts stay in the kernel's folder."""


def step_of(pn: str) -> bytes:
    return f"ISO-10303-21; the STEP of {pn}\n".encode()


@dataclass
class FakeKernel:
    """Passes every part it is asked for with one STEP artifact, except the parts of ``failing``, and records each
    stage it was sent."""

    failing: Collection[str] = ()
    asked: list[tuple[KernelName, Path, list[str]]] = field(default_factory=list)

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        self.asked.append((kernel, out_dir, [each.pn for each in stage.parts]))
        rows: list[dict[str, Any]] = []
        artifacts: dict[str, dict[str, VerifiedArtifact]] = {}
        for part in stage.parts:
            if part.pn in self.failing:
                error = {"code": "kernel.model_failed", "message": f"{part.pn}'s model raised"}
                rows.append({"pn": part.pn, "status": "fail", "error": error, "warnings": []})
                continue
            data = step_of(part.pn)
            digest = hashlib.sha256(data).hexdigest()
            name = f"parts/{part.pn}/part.step"
            artifacts[part.pn] = {
                "step": VerifiedArtifact(name, "model/step", "step", len(data), digest, data)
            }
            record = f"parts/{part.pn}/build.json"
            rows.append({"pn": part.pn, "status": "pass", "warnings": [], "record": record})
        kernel_id = {"name": kernel.value, "version": "0.13.0"}
        output = KernelBuildPartsOutput.model_validate({"stage": "parts", "kernel": kernel_id, "parts": rows})
        return KernelParts(f"kernel-{kernel.value}", output, artifacts)


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    found = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


def _built(project: World, version: str, kernel: FakeKernel | None = None) -> BuildDone:
    done = build_version(project.open(), kernel or FakeKernel(), BuildCall(version, "build-01"))
    assert isinstance(done, BuildDone), done
    return done


def _json(path: Path) -> Any:
    return json.loads(path.read_bytes())


def test_a_lamp_fdm_build_writes_its_receipt_checks_and_outputs_into_the_job_directory(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, commit = lamp

    done = _built(project, version)

    folder = done.job.folder
    assert folder.parent == project.folder / ".benchhand" / "tmp"
    assert sorted(path.name for path in (folder / "step").iterdir()) == [f"{pn}.step" for pn in MADE]
    for pn in MADE:
        assert (folder / "step" / f"{pn}.step").read_bytes() == step_of(pn)
    checks, receipt = _json(folder / "checks.json"), _json(folder / "receipt.json")
    assert (violations(CHECKS, checks), violations(RECEIPT, receipt)) == ([], [])
    assert checks["version_commit"] == receipt["recipe"]["version_commit"] == str(commit)
    assert [(row["role"], row["producer"]) for row in receipt["outputs"]] == [
        (f"step/{pn}.step", "kernel-cadquery") for pn in MADE
    ]
    assert [row["sha256"] for row in receipt["outputs"]] == [
        hashlib.sha256(step_of(pn)).hexdigest() for pn in MADE
    ]
    assert [(each["check"], each["subject"]) for each in checks["checks"]] == [
        (pair["check"], pair["subject"]) for pair in receipt["expected"]
    ]
    assert done.payload() == {
        "job_id": "build-01",
        "version": version,
        "version_commit": str(commit),
        "parts": [{"pn": pn, "state": "built"} for pn in LAMP_PARTS],
        "assembly": "not_run",
    }


def test_the_report_and_the_viewer_are_output_missing_and_no_check_reads_pass(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, _ = lamp

    done = _built(project, version)

    checks = _json(done.job.folder / "checks.json")["checks"]
    present = next(each for each in checks if each["check"] == "outputs_present")
    assert (present["status"], present["reason"]) == ("fail", "output.missing")
    assert present["report"]["missing"] == [
        "step/product.step",
        "viewer/index.html",
        "viewer/product.glb",
        "report/report.json",
        "report/index.html",
        "report/report.pdf",
        "env/lock.txt",
        "print/hints.json",
    ]
    assert [each["status"] for each in checks if each["status"] == "pass"] == []
    readback = [each["reason"] for each in checks if each["check"] == "readback"]
    assert readback == ["check.not_run"] * len(MADE)
    assert [finding.code for finding in done.findings] == ["output.missing"]


def test_a_part_the_kernel_fails_is_failed_with_its_code_and_has_no_step_output(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, _ = lamp

    done = _built(project, version, FakeKernel(failing={"LMP-0004"}))

    row = next(row for row in done.rows if row["pn"] == "LMP-0004")
    assert row == {
        "pn": "LMP-0004",
        "state": "failed",
        "error": {"code": "kernel.model_failed", "message": "LMP-0004's model raised"},
    }
    assert done.failed
    assert not (done.job.folder / "step" / "LMP-0004.step").exists()
    assert not (done.job.folder / "receipt.json").exists()  # a build that failed a part is never credited


def test_each_kernel_writes_into_a_fresh_folder_of_its_own(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, version, _ = lamp
    kernel = FakeKernel()

    done = _built(project, version, kernel)

    assert [(name, out_dir) for name, out_dir, _ in kernel.asked] == [
        (KernelName.cadquery, done.job.folder / "kernel" / "cadquery")
    ]


def test_a_build_cancelled_before_its_first_stage_runs_no_part(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, version, _ = lamp
    kernel = FakeKernel()

    done = build_version(project.open(), kernel, BuildCall(version, "build-02", cancelled=lambda: True))

    assert isinstance(done, BuildDone)
    assert kernel.asked == []
    assert [row["state"] for row in done.rows] == ["not_run"] * len(LAMP_PARTS)
    assert [finding.code for finding in done.errors] == ["build.part_not_built"] * len(LAMP_PARTS)
    assert not (done.job.folder / "receipt.json").exists()


def test_a_version_the_project_never_saved_makes_no_job(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, _, _ = lamp
    before = sorted((project.folder / ".benchhand" / "tmp").glob("job-*"))

    stopped = build_version(project.open(), FakeKernel(), BuildCall("9.9.9", "build-03"))

    assert isinstance(stopped, Finding) and stopped.code == "build.version_unknown"
    assert sorted((project.folder / ".benchhand" / "tmp").glob("job-*")) == before
