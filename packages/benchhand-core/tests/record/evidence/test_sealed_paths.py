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

from .conftest import sha256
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


# Each written spelling below .benchhand/ outside sealed/, and the link in it that leads to the row's sealed check:
# the citation is judged as written, so the link makes none of them the record (review r1 of #595, P1).
SCRATCH_ALIASES = {
    "alias": (".benchhand/logs/alias/result.json", ".benchhand/logs/alias", "../sealed/checks/v1/route"),
    "dot slash": (
        "./.benchhand/logs/alias/result.json",
        ".benchhand/logs/alias",
        "../sealed/checks/v1/route",
    ),
    "dotdot": (
        "design/../.benchhand/logs/alias/result.json",
        ".benchhand/logs/alias",
        "../sealed/checks/v1/route",
    ),
    "later sealed": (
        ".benchhand/logs/sealed/checks/v1/route/result.json",
        ".benchhand/logs/sealed",
        "../sealed",
    ),
}


@pytest.mark.parametrize("spelling", sorted(SCRATCH_ALIASES))
def test_a_scratch_spelling_linked_to_the_rows_sealed_check_is_scratch_and_earns_no_credit(
    built: tuple[Path, str], spelling: str
) -> None:
    """A note of an otherwise credited check-backed row cites a path below .benchhand/logs/ that a link resolves to
    the row's own sealed check: the written path is scratch, so the row is refused with evidence.scratch_path and
    credits nothing. The check's packet still shows its own pass."""
    root, version_sha = built
    citation = carried_check(root, version_sha, {READBACK: "pass"})
    cited, link, target = SCRATCH_ALIASES[spelling]
    (root / link).parent.mkdir(parents=True, exist_ok=True)
    (root / link).symlink_to(target, target_is_directory=True)
    assert (root / cited).is_file()
    write_ledger(root, {**carried_entry(root, version_sha, citation), "note": f"see {cited}"})

    result = assessed(root)

    reasons = statuses(result)[READBACK]["reasons"]
    assert "EV-001 cad_valid pass" not in reasons
    assert "EV-001 cites files the record cannot hold" in reasons
    assert "evidence.scratch_path" in codes(result)


def test_a_sealed_bundle_no_check_verifies_earns_no_credit(built: tuple[Path, str]) -> None:
    """Review r1 of #595, P1: only a check bundle, through its packet, and a version folder are verified below
    .benchhand/sealed/. An analysis bundle whose manifest.json is `{}`, cited by its hash as the row's only backing,
    is never checked, so the row is unknown, with a warning that names it."""
    root, version_sha = built
    bundle = root / ".benchhand/sealed/analysis/v1/report"
    bundle.mkdir(parents=True)
    (bundle / "manifest.json").write_text("{}", encoding="utf-8")
    entry = ledger_entry(
        root,
        version_sha,
        bundle={
            "path": bundle.relative_to(root).as_posix(),
            "manifest_sha256": sha256(bundle / "manifest.json"),
        },
    )
    del entry["artifacts"]
    write_ledger(root, entry)

    result = assessed(root)

    assert statuses(result)[READBACK]["result"] == "unknown"
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.unverified_bundle"]
    assert (finding["severity"], finding["pointer"]) == ("warning", "/entries/0")
