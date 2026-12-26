# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build guide in a build (design-v8.7 §2 Required outputs, §10, O13; §14 M4.10, bead bhn-hdcaj.10).

A build of a project with assembly operations plans ``report/assembly.html`` before dispatch, publishes it beside
the report, lists it in its receipt and attaches it; its viewer page holds the report's steps. A project with no
operations plans no guide. A guide removed before the measurement is ``output.missing``, and the build is recorded
under ``build-failed``."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_core.checks.outputs import DOCUMENT_ROLES
from benchhand_core.kernel import build_job
from benchhand_core.kernel.attach import ATTACHED, FAILED, build_ref
from benchhand_core.report import ASSEMBLY_PATH
from project.save_support import World, saved, world
from repo_support import CHECKOUT
from report.test_steps import INSTRUCTIONS, STEP_IDS, guide_sections

from kernel.test_attach import _attached, _build, _files, _log, _project_refs

STEPS = CHECKOUT / "tests" / "fixtures" / "lamp-fdm-steps"
_STEPS_SCRIPT = '<script id="product-steps" type="application/json">'


def _saved(tmp_path: Path, *, steps: bool) -> tuple[World, str, pygit2.Oid]:
    project = world(tmp_path, source=STEPS) if steps else world(tmp_path, lamp=True)
    version = saved(project.save("the lamp"))
    return project, version.version, version.version_commit


def _checks(folder: Path) -> dict[str, Any]:
    checks = json.loads((folder / "checks.json").read_bytes())["checks"]
    return next(each for each in checks if each["check"] == "outputs_present")


@pytest.fixture(scope="module")
def stepped(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    return _saved(tmp_path_factory.mktemp("steps"), steps=True)


def test_a_lamp_fdm_steps_build_plans_publishes_and_attaches_its_guide(
    stepped: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, commit = stepped
    done = _build(project, version)

    assert not done.failed, done.errors
    assert ASSEMBLY_PATH in done.planned
    page = (done.job.folder / ASSEMBLY_PATH).read_bytes()
    parsed = guide_sections(page)
    assert [each["id"] for each in parsed.sections] == [f"step-{ident}" for ident in STEP_IDS]
    assert [each["instructions"] for each in parsed.sections] == [[line] for line in INSTRUCTIONS]
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    (row,) = [each for each in receipt["outputs"] if each["role"] == ASSEMBLY_PATH]
    assert (row["sha256"], row["size"]) == (hashlib.sha256(page).hexdigest(), len(page))
    assert _checks(done.job.folder)["status"] == "pass"
    report = json.loads((done.job.folder / "report" / "report.json").read_bytes())
    viewer = (done.job.folder / "viewer" / "index.html").read_text(encoding="utf-8")
    assert json.loads(viewer.partition(_STEPS_SCRIPT)[2].partition("</script>")[0]) == report["steps"]

    attached = _attached(project, done)

    assert attached.outcome == ATTACHED
    assert _files(project, attached.commit)[ASSEMBLY_PATH] == page
    assert build_ref(project.open().project_id, commit) in _project_refs(project)


def test_lamp_fdm_with_no_operations_plans_no_guide_and_its_build_has_none(tmp_path: Path) -> None:
    project, version, _ = _saved(tmp_path, steps=False)
    done = _build(project, version)

    assert not done.failed, done.errors
    assert ASSEMBLY_PATH not in done.planned
    assert not (done.job.folder / ASSEMBLY_PATH).exists()
    attached = _attached(project, done)
    assert attached.outcome == ATTACHED
    assert ASSEMBLY_PATH not in _files(project, attached.commit)
    viewer = (done.job.folder / "viewer" / "index.html").read_text(encoding="utf-8")
    assert viewer.partition(_STEPS_SCRIPT)[2].partition("</script>")[0] == ""


def test_a_guide_removed_before_the_measurement_is_output_missing_and_the_build_is_recorded_as_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, version, commit = _saved(tmp_path, steps=True)
    measured = build_job._measured

    def removed(job: Any, plan: Any) -> Any:
        (job.folder / ASSEMBLY_PATH).unlink()
        return measured(job, plan)

    monkeypatch.setattr(build_job, "_measured", removed)
    done = _build(project, version)

    present = _checks(done.job.folder)
    assert (present["status"], present["reason"]) == ("fail", "output.missing")
    # A document that isn't the bytes the build published uncredits every document, the guide among them.
    assert present["report"]["missing"] == [*DOCUMENT_ROLES, ASSEMBLY_PATH]
    assert ("build.output_changed", ASSEMBLY_PATH) in {(each.code, each.path) for each in done.errors}
    assert not (done.job.folder / "receipt.json").exists()

    failed = _attached(project, done)

    assert failed.outcome == FAILED
    assert "output.missing" in {each.code for each in _log(project, failed.commit).findings}
    assert build_ref(project.open().project_id, commit) not in _project_refs(project)


def test_a_guide_removed_after_the_build_and_before_attach_is_never_attached(tmp_path: Path) -> None:
    """Removed after the build's receipt, as the M4.3 test does the PDF: attach records the build as failed, and
    ``builds/<V>`` stays absent. The code is ``build.evidence_missing``, attach's one for a build whose directory no
    longer holds what its receipt lists, not ``output.missing`` (the phase doc's Known gaps)."""
    project, version, commit = _saved(tmp_path, steps=True)
    done = _build(project, version)
    (done.job.folder / ASSEMBLY_PATH).unlink()

    failed = _attached(project, done)

    assert failed.outcome == FAILED
    assert "build.evidence_missing" in {each.code for each in _log(project, failed.commit).findings}
    assert build_ref(project.open().project_id, commit) not in _project_refs(project)
    assert _attached(project, _build(project, version)).outcome == ATTACHED
