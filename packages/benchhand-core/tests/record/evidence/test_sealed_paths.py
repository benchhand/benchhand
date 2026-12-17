# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The evidence reader accepts sealed bundles under .benchhand/sealed/ and treats the rest of .benchhand/ as
scratch (spec 003, FR-012, FR-013, FR-055; US4; quickstart.md scenario 5).

Every test reads with legacy_record off: a sealed bundle under .benchhand/sealed/ needs no legacy flag."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind, VersionPart
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.path_judge import GitView, PathJudge
from benchhand_core.record.evidence.paths import SCRATCH, PathQuery
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.store import load_record
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.staged_results import write_staged_result
from benchhand_core.storage.staging import BuildWriter

from .test_evidence import (
    READBACK,
    TODAY,
    carried_check,
    carried_entry,
    codes,
    ledger_entry,
    statuses,
    write_ledger,
)


def assessed(root: Path) -> dict[str, Any]:
    """The assessment of the record at `root` against v1, read with the legacy record off."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=False)
    return assess(record, built, TODAY).model_dump(mode="json", by_alias=True, exclude_none=True)


def test_a_check_bundle_sealed_under_benchhand_sealed_is_verified_and_credited(
    built: tuple[Path, str],
) -> None:
    """FR-012, US4 scenario 1: a ledger entry citing .benchhand/sealed/checks/v1/<S>/ is credited through the
    manifest bytes the reader read, with no legacy flag, and the acceptance inventory names its manifest."""
    root, version_sha = built
    citation = carried_check(root, version_sha, {READBACK: "pass"})
    write_ledger(root, carried_entry(root, version_sha, citation))
    result = assessed(root)
    assert citation["path"] == ".benchhand/sealed/checks/v1/route"
    assert statuses(result)[READBACK]["result"] == "pass"
    assert result["acceptance"]["status"] == "formed"
    assert (
        result["acceptance"]["inventory"][".benchhand/sealed/checks/v1/route/manifest.json"]
        == (citation["manifest_sha256"])
    )


def test_the_acceptance_digest_keys_are_project_relative_paths(built: tuple[Path, str]) -> None:
    """FR-013: a new digest names each cited file by its project path: authored files below design/, sealed
    ones below .benchhand/sealed/, and none below hw/."""
    root, version_sha = built
    write_ledger(root, carried_entry(root, version_sha, carried_check(root, version_sha, {READBACK: "pass"})))
    inventory = assessed(root)["acceptance"]["inventory"]
    assert sorted(inventory) == [
        ".benchhand/sealed/checks/v1/route/manifest.json",
        "design/manufacturing/evidence.yaml",
        "design/parts/LMP-0010/sources/lampholder-insert-requirement.md",
        "design/verification.csv",
    ]


@pytest.mark.parametrize("folder", ["staging/job-1/results/checks/LMP-0001", "work/scratch", "logs"])
def test_a_file_cited_below_benchhand_outside_sealed_is_scratch_and_earns_no_credit(
    built: tuple[Path, str], folder: str
) -> None:
    """FR-012, US4 scenario 2: a file below .benchhand/staging/, work/ or logs/ that exists and hashes is no
    sealed evidence: its entry is unknown, the path is evidence.scratch_path and the digest is refused."""
    root, version_sha = built
    cited = f".benchhand/{folder}/report.json"
    (root / cited).parent.mkdir(parents=True)
    (root / cited).write_text("{}\n", encoding="utf-8")
    write_ledger(root, ledger_entry(root, version_sha, note=f"see {cited}"))
    result = assessed(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "evidence.scratch_path" in codes(result)
    assert result["acceptance"]["status"] == "refused"
    finding = next(item for item in result["findings"] if item["code"] == "evidence.scratch_path")
    assert f"note cites {cited}, which is scratch space, not the record" in finding["message"]


def test_a_result_written_by_the_staged_result_writer_is_scratch_until_a_seal_carries_it(
    built: tuple[Path, str],
) -> None:
    """FR-012, FR-055: a check result staged beside its build by write_staged_result lies below
    .benchhand/staging/<job-id>/results/, so citing it earns no credit."""
    root, version_sha = built
    layout = ProjectLayout(root)
    writer = BuildWriter.start(layout, "job-1")
    writer.write_output("metrics/report.json", b'{"mass_g": 41}')
    digest = writer.complete(
        {"product.yaml": "a" * 64},
        {"arm": VersionPart(outputs=[])},
        completed_at=datetime(2026, 11, 28, 9, 45, tzinfo=UTC),
    )
    staged = write_staged_result(
        layout,
        FilesystemObjectStore(layout),
        job_id="job-1",
        build_digest=digest,
        kind=BundleKind.checks,
        subject="LMP-0001",
        files={"report.json": b'{"pass": true}'},
        inputs={},
    )
    cited = (staged.folder / "report.json").relative_to(root).as_posix()
    assert cited == ".benchhand/staging/job-1/results/checks/LMP-0001/report.json"
    write_ledger(root, ledger_entry(root, version_sha, note=f"see {cited}"))
    result = assessed(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "evidence.scratch_path" in codes(result)
    verdict = PathJudge(root, GitView(not_worktree=True)).judge(PathQuery(cited, False))
    assert (verdict.rel, verdict.problem, verdict.managed) == (cited, SCRATCH, False)
