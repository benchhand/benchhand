# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The von Mises picture of each load case in a build, its report and its receipt (design-v8.8 §M6.8; M6.8b, bead
bhn-bn3w.9.23).

The solver is the stand-in of ``test_build_fea.py``, which answers ``solver/solve`` with the values a test gives,
keeps a results file when asked and answers ``solver/render`` with a PNG that says what it was asked to. Every
assertion here reads structured output: the build's plan, its outputs and receipt, ``checks.json``, the report's
JSON and the PNG's text chunk, never a pixel."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.report.report_schema import BuildReport
from benchhand_core.kernel import build_job
from benchhand_core.kernel.attach import ATTACHED, FAILED, Attached, attach
from benchhand_core.kernel.build_evidence import credited_receipt
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.field_image import caption_of, image_role
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from benchhand_core.report import render_report
from project.save_support import World

from kernel.field_image_support import caption, caption_only_png, field_png
from kernel.test_build_fea import (
    CONVERGING,
    KEYS,
    BeamKernel,
    FakeSolver,
    SolverAccessor,
    _cached_build,
    _spec_only,
    beam,
    solved,
)
from kernel.test_build_lock import Launching, launched

ROLE = image_role("BEAM-0001", "tip")
GROWING = [solved(2.0, stress) for stress in (10.0, 12.0, 14.4, 17.3, 20.7)]


def _receipt(done: BuildDone) -> dict[str, Any]:
    return json.loads((done.job.folder / "receipt.json").read_bytes())


def _row(done: BuildDone, role: str = ROLE) -> dict[str, Any] | None:
    return next((each for each in _receipt(done)["outputs"] if each["role"] == role), None)


def _image(done: BuildDone) -> bytes:
    return (done.job.folder / ROLE).read_bytes()


@dataclass
class WholeKernel(Launching):
    """A kernel whose build is a whole one: it records the environments its providers launched in, the solver's
    among them, so the build has its ``env/lock.txt`` and nothing planned is missing but what a test takes away."""

    def launched(self) -> dict[str, Any]:
        return {**super().launched(), "solver-calculix": (launched("5" * 64),)}


def _whole(tmp_path: Path, solver: FakeSolver | None) -> tuple[World, BuildDone]:
    """The beam, built whole with the FDM plugin, so that ``outputs_present`` passes and the build can attach."""
    project, version = beam(tmp_path)
    kernel = WholeKernel()
    call = BuildCall(version, new_ulid(), processes=Processes(ProcessRegistry.of(FdmPlugin()), kernel))
    solver = FakeSolver(CONVERGING, key="tools-1") if solver is None else solver
    done = build_version(project.open(), kernel, call, SolverAccessor(dict(KEYS)), solver)
    assert isinstance(done, BuildDone), done
    return project, done


def _build(tmp_path: Path, solver: FakeSolver | None) -> tuple[World, str, BuildDone]:
    project, version = beam(tmp_path)
    if solver is None:
        solver = FakeSolver(CONVERGING, key="tools-1")
    done, _ = _cached_build(project, version, solver)
    return project, version, done


def test_a_fea_beam_build_holds_the_picture_of_its_load_case_and_its_text_reads_the_level_and_converged(
    tmp_path: Path,
) -> None:
    _, _, done = _build(tmp_path, None)

    assert ROLE in done.planned
    row = _row(done)
    assert row is not None
    data = _image(done)
    assert (row["subject"], row["size"]) == ("BEAM-0001", len(data))
    said = caption_of(data)
    assert said is not None
    assert said[:2] == ("mesh level 3", "converged")
    assert said[3].startswith("homogeneous solid model")


def test_a_load_case_that_never_converges_has_a_picture_that_reads_not_converged_at_its_finest_level(
    tmp_path: Path,
) -> None:
    _, _, done = _build(tmp_path, FakeSolver(GROWING, key="tools-1"))

    said = caption_of(_image(done))
    assert said is not None
    assert said[:2] == ("mesh level 5", "not converged")
    assert not any("strength" in line for line in said)


def test_a_build_with_no_solver_plans_no_picture_and_changes_nothing_else(tmp_path: Path) -> None:
    project, version, drawn = _build(tmp_path, None)
    kernel = BeamKernel()
    plain = build_version(project.open(), kernel, BuildCall(version, new_ulid()))
    assert isinstance(plain, BuildDone)

    assert [role for role in plain.planned if role.startswith("analysis/")] == []
    assert ROLE not in {each["role"] for each in _receipt(plain)["outputs"]}
    assert not (plain.job.folder / "analysis").exists()
    assert [role for role in drawn.planned if role not in plain.planned] == [ROLE]
    assert all(each.code != "fea.image_failed" for each in plain.findings)
    report = json.loads((plain.job.folder / "report" / "report.json").read_bytes())
    assert all("image" not in case for case in report["analyses"])


def test_no_check_reads_the_picture_so_a_build_with_none_has_the_same_checks_and_outputs_present(
    tmp_path: Path,
) -> None:
    _, _, drawn = _build(tmp_path / "a", None)
    failing = FakeSolver(CONVERGING, key="tools-1", render_failure="fea.render_failed: no EGL")
    _, _, undrawn = _build(tmp_path / "b", failing)

    def judged(done: BuildDone) -> list[dict[str, Any]]:
        return [each.model_dump(mode="json") for each in done.checks if each.check != "outputs_present"]

    assert judged(drawn) == judged(undrawn)
    assert not (undrawn.job.folder / ROLE).exists()


def test_a_picture_the_host_cant_draw_is_unplanned_with_a_warning_and_the_solved_build_attaches(
    tmp_path: Path,
) -> None:
    solver = FakeSolver(CONVERGING, key="tools-1", render_failure="fea.render_failed: no EGL")
    project, done = _whole(tmp_path, solver)

    assert ROLE not in done.planned
    assert _row(done) is None
    assert not any(role.startswith("analysis/") for role in done.planned)
    present = next(each for each in done.checks if each.check == "outputs_present")
    assert present.status.value == "pass"
    codes = {each.code for each in done.findings}
    assert "fea.image_failed" in codes
    assert "output.missing" not in codes
    warning = next(each for each in done.findings if each.code == "fea.image_failed")
    assert (warning.severity.value, "no EGL" in warning.message) == ("warning", True)
    report = json.loads((done.job.folder / "report" / "report.json").read_bytes())
    assert all("image" not in case for case in report["analyses"])
    attached = attach(project.open(), done)
    assert isinstance(attached, Attached)
    assert attached.outcome == ATTACHED


def test_a_picture_that_says_other_than_it_was_asked_is_never_published(tmp_path: Path) -> None:
    lies = FakeSolver(CONVERGING, key="tools-1", draws=lambda _, output: field_png(caption(1, True)))
    _, _, done = _build(tmp_path, lies)

    assert _row(done) is None
    assert any(each.code == "fea.image_failed" for each in done.findings)


def test_a_file_of_a_caption_and_no_image_is_never_published_credited_or_shown(tmp_path: Path) -> None:
    """The reply's metadata, its caption and its digest all match; the bytes are a signature, the caption's text chunk
    and ``IEND``, which draw nothing."""
    empty = FakeSolver(
        CONVERGING,
        key="tools-1",
        draws=lambda request, _: caption_only_png(caption(request["level"], request["converged"])),
    )
    _, _, done = _build(tmp_path, empty)

    assert ROLE not in done.planned
    assert _row(done) is None
    assert not (done.job.folder / "analysis").exists()
    assert any(each.code == "fea.image_failed" for each in done.findings)
    report = json.loads((done.job.folder / "report" / "report.json").read_bytes())
    assert all("image" not in case for case in report["analyses"])
    assert "data:image/png" not in (done.job.folder / "report" / "index.html").read_text(encoding="utf-8")


def test_a_picture_whose_rows_name_no_png_filter_is_never_published_credited_or_shown(tmp_path: Path) -> None:
    """The reply's metadata, caption and digest all match, and the data inflates to the rows the header names, but
    its one row opens with filter type 5, which PNG doesn't define, so no viewer can decode it (PR #1399 delta)."""
    undecodable = FakeSolver(
        CONVERGING,
        key="tools-1",
        draws=lambda request, _: field_png(caption(request["level"], request["converged"]), row_filter=5),
    )
    _, _, done = _build(tmp_path, undecodable)

    assert ROLE not in done.planned
    assert _row(done) is None
    assert not (done.job.folder / "analysis").exists()
    assert any(each.code == "fea.image_failed" for each in done.findings)
    report = json.loads((done.job.folder / "report" / "report.json").read_bytes())
    assert all("image" not in case for case in report["analyses"])


def test_a_picture_of_another_size_than_the_reply_says_is_never_published(tmp_path: Path) -> None:
    other = FakeSolver(
        CONVERGING,
        key="tools-1",
        draws=lambda request, _: field_png(caption(request["level"], request["converged"]), size=(2, 1)),
    )
    _, _, done = _build(tmp_path, other)

    assert _row(done) is None
    assert any(each.code == "fea.image_failed" for each in done.findings)


def test_a_picture_whose_third_line_claims_more_than_the_scale_is_never_published(tmp_path: Path) -> None:
    def claims(request: dict[str, Any], output: dict[str, Any]) -> bytes:
        lines = caption(request["level"], request["converged"])
        lines[2] = "the whole part is strong enough"
        output["caption"] = lines
        return field_png(lines)

    _, _, done = _build(tmp_path, FakeSolver(CONVERGING, key="tools-1", draws=claims))

    assert _row(done) is None
    assert any(each.code == "fea.image_failed" for each in done.findings)


def test_a_verified_picture_lost_before_the_build_is_measured_is_output_missing_and_no_attach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish = build_job._publish_images  # noqa: SLF001

    def lose(built: Any, done: Any) -> None:
        publish(built, done)
        (built.job.folder / ROLE).unlink()  # published and verified, then gone

    monkeypatch.setattr(build_job, "_publish_images", lose)
    project, done = _whole(tmp_path, None)

    assert ROLE in done.planned
    present = next(each for each in done.checks if each.check == "outputs_present")
    assert (present.status.value, present.reason) == ("fail", "output.missing")
    assert ROLE in present.message or "1 of" in present.message
    assert "output.missing" in {each.code for each in done.findings}
    refused = attach(project.open(), done)
    assert isinstance(refused, Attached)
    assert refused.outcome == FAILED  # kept under build-failed/, never builds/


def test_a_verified_picture_removed_before_attach_is_kept_as_a_failed_build_that_names_the_role(
    tmp_path: Path,
) -> None:
    project, done = _whole(tmp_path, None)
    assert ROLE in done.planned

    (done.job.folder / ROLE).unlink()
    refused = attach(project.open(), done)

    assert isinstance(refused, Attached)
    assert refused.outcome == FAILED
    assert [each.code for each in refused.findings] == ["build.evidence_missing"]
    assert ROLE in refused.findings[0].message


def test_a_picture_removed_after_the_build_is_no_credited_output_of_its_receipt(tmp_path: Path) -> None:
    project, _, done = _build(tmp_path, None)
    payload = {"payload": done.payload()}
    assert not isinstance(credited_receipt(project.open().folder, done.job_id, payload), Finding)

    (done.job.folder / ROLE).unlink()

    found = credited_receipt(project.open().folder, done.job_id, payload)
    assert isinstance(found, Finding)
    assert found.code == "build.evidence_missing"


def test_a_second_version_that_changes_only_spec_md_reuses_the_picture_from_the_result_cache(
    tmp_path: Path,
) -> None:
    """The load case's picture comes from its result-cache entry, never its part's: the output names the entry,
    the receipt lists the reused case under that entry, and the receipt binds, so the build is credited."""
    project, version, first = _build(tmp_path, None)
    again = FakeSolver(CONVERGING, key="tools-1")

    later, _ = _cached_build(project, _spec_only(project), again)

    assert [row["state"] for row in later.rows] == ["reused"]
    assert again.calls == []
    assert _image(later) == _image(first)
    row = _row(later)
    assert row is not None
    assert row["producer"].startswith("result-cache/fea/")
    assert _row(first)["sha256"] == row["sha256"]  # type: ignore[index]
    receipt = json.loads((later.job.folder / "receipt.json").read_bytes())
    assert [(each["kind"], each["entry"]) for each in receipt["reused_results"]] == [("fea", row["producer"])]
    payload = {"payload": later.payload()}
    assert not isinstance(credited_receipt(project.open().folder, later.job_id, payload), Finding)


def test_the_report_lists_the_picture_of_each_case_and_its_page_shows_it(tmp_path: Path) -> None:
    _, _, done = _build(tmp_path, None)

    report = json.loads((done.job.folder / "report" / "report.json").read_bytes())
    [case] = report["analyses"]
    data = _image(done)
    assert case["image"]["path"] == ROLE
    assert case["image"]["caption"][:2] == ["mesh level 3", "converged"]
    page = (done.job.folder / "report" / "index.html").read_text(encoding="utf-8")
    assert "data:image/png;base64," + base64.b64encode(data).decode() in page


def _report(tmp_path: Path) -> tuple[BuildReport, bytes]:
    _, _, done = _build(tmp_path, None)
    raw = (done.job.folder / "report" / "report.json").read_bytes()
    return BuildReport.model_validate_json(raw), _image(done)


def test_the_pdf_names_the_picture_without_holding_it_and_is_the_same_bytes_in_two_renders_of_one_report(
    tmp_path: Path,
) -> None:
    report, data = _report(tmp_path)
    first = render_report(report, images={ROLE: data})
    second = render_report(report, images={ROLE: field_png(caption(3, True), pixel=255)})

    assert first["report/report.pdf"] == second["report/report.pdf"]
    assert b"/Subtype /Image" not in first["report/report.pdf"]
    assert first["report/index.html"] != second["report/index.html"]
    assert render_report(report, images={ROLE: data}) == first
