# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The evidence reader accepts sealed bundles under .benchhand/sealed/ and treats the rest of .benchhand/ as
scratch (spec 003, FR-012, FR-013, FR-055; US4; quickstart.md scenario 5).

Every test reads with legacy_record off: a sealed bundle under .benchhand/sealed/ needs no legacy flag."""

from __future__ import annotations

import json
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

from .conftest import build, sha256
from .test_evidence import (
    READBACK,
    TODAY,
    carried_check,
    carried_entry,
    codes,
    ledger_entry,
    run,
    statuses,
    write_ledger,
)


def assessed(root: Path) -> dict[str, Any]:
    """The assessment of the record at `root` against v1, read with the legacy record off."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=False)
    return assess(record, built, TODAY).model_dump(mode="json", by_alias=True, exclude_none=True)


def test_a_check_bundle_sealed_under_benchhand_sealed_is_verified_and_credited(
    lamp_arm: Path,
) -> None:
    """FR-012, US4 scenario 1: a ledger entry citing .benchhand/sealed/checks/v1/<S>/ is credited through the
    manifest bytes the reader read, with no legacy flag, and the acceptance inventory names its manifest."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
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


def test_a_check_bundle_sealed_under_benchhand_sealed_that_its_version_does_not_carry_earns_no_credit(
    lamp_arm: Path,
) -> None:
    """Audit G2 (bhn-nshgn): the bundle is sealed and bound to v1 by its writer, but v1's manifest lists no carried
    check, so no seal carried it: its packet is refused, the row citing it credits nothing and no acceptance
    digest forms."""
    version_sha = build(lamp_arm, carried=())
    citation = carried_check(lamp_arm, version_sha, {READBACK: "pass"})
    write_ledger(lamp_arm, carried_entry(lamp_arm, version_sha, citation))

    result = assessed(lamp_arm)

    assert statuses(result)[READBACK]["result"] == "unknown"
    [refused] = [f for f in result["findings"] if f["code"] == "packet.invalid"]
    assert (refused["path"], refused["message"]) == (
        ".benchhand/sealed/checks/v1/route/result.json",
        ".benchhand/sealed/checks/v1/route: the version's manifest doesn't list it as carried, so no seal carried it",
    )
    assert result["acceptance"]["status"] == "refused"


def test_the_acceptance_digest_keys_are_project_relative_paths(lamp_arm: Path) -> None:
    """FR-013: a new digest names each cited file by its project path: authored files below design/, sealed
    ones below .benchhand/sealed/, and none below hw/."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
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
    lamp_arm: Path, spelling: str
) -> None:
    """A note of an otherwise credited check-backed row cites a path below .benchhand/logs/ that a link resolves to
    the row's own sealed check: the written path is scratch, so the row is refused with evidence.scratch_path and
    credits nothing. The check's packet still shows its own pass."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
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


def _version_artifact(root: Path, version_sha: str, path: str) -> dict[str, Any]:
    """The qualified pass of `ledger_entry` resting on the one artifact `path`, a file of
    .benchhand/sealed/versions/v1/, by its sha256 as it stands."""
    entry = ledger_entry(root, version_sha)
    entry["artifacts"] = [{"path": path, "sha256": sha256(root / path)}]
    return entry


def test_a_file_copied_into_a_sealed_version_folder_after_sealing_earns_no_credit(
    built: tuple[Path, str],
) -> None:
    """Review delta1 of #595, P1: readback.txt copied into .benchhand/sealed/versions/v1/ after v1 was sealed and
    cited, with its correct hash, as the only artifact of an otherwise qualified pass. The version's manifest doesn't
    list it, so no seal holds it: the row is unknown with evidence.unsealed_version_file."""
    root, version_sha = built
    ledger_entry(root, version_sha)
    copied = root / ".benchhand/sealed/versions/v1/readback.txt"
    copied.write_bytes((root / "design/docs/readback.txt").read_bytes())
    write_ledger(root, _version_artifact(root, version_sha, ".benchhand/sealed/versions/v1/readback.txt"))

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "unknown"
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.unsealed_version_file"]
    assert (finding["severity"], finding["pointer"]) == ("error", "/entries/0")


def test_a_file_the_sealed_version_lists_still_earns_credit(built: tuple[Path, str]) -> None:
    """The same row resting on a file v1's manifest lists, whose bytes match the listed hash, is credited."""
    root, version_sha = built
    version = root / ".benchhand/sealed/versions/v1"
    listed = sorted(json.loads((version / "manifest.json").read_text(encoding="utf-8"))["files"])
    write_ledger(root, _version_artifact(root, version_sha, f".benchhand/sealed/versions/v1/{listed[0]}"))

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "pass"
    assert "EV-001 cad_valid pass" in statuses(result)[READBACK]["reasons"]
    assert "evidence.unsealed_version_file" not in codes(result)


def test_a_bundle_added_to_the_new_roots_version_folder_after_sealing_earns_no_credit(
    built: tuple[Path, str],
) -> None:
    """The rule holds under .benchhand/sealed/ too, where a row cites a sealed path by its bundle: a manifest.json
    added below .benchhand/sealed/versions/v1/ after sealing is no file the version lists."""
    root, version_sha = built
    extra = root / ".benchhand/sealed/versions/v1/extra"
    extra.mkdir()
    (extra / "manifest.json").write_text("{}", encoding="utf-8")
    bundle = {"path": extra.relative_to(root).as_posix(), "manifest_sha256": sha256(extra / "manifest.json")}
    entry = ledger_entry(root, version_sha, bundle=bundle)
    del entry["artifacts"]
    write_ledger(root, entry)

    result = assessed(root)

    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "evidence.unsealed_version_file" in codes(result)


def test_a_bundle_the_new_roots_version_folder_lists_earns_credit(lamp_arm: Path) -> None:
    """Review delta2 of #595, P1: the same bundle with extra/manifest.json in place before sealing, listed in the
    version's manifest with its matching hash. The bundle is judged by its manifest, a confirmed member of the
    version, so the row is credited (the folder itself is no file a manifest lists)."""
    extra = lamp_arm / ".benchhand/sealed/versions/v1/extra"
    build(lamp_arm)
    extra.mkdir()
    (extra / "manifest.json").write_text("{}", encoding="utf-8")
    version = lamp_arm / ".benchhand/sealed/versions/v1/manifest.json"
    sealed = json.loads(version.read_text(encoding="utf-8"))
    sealed["files"]["extra/manifest.json"] = sha256(extra / "manifest.json")
    version.write_text(json.dumps(sealed, indent=1, sort_keys=True), encoding="utf-8")
    bundle = {
        "path": extra.relative_to(lamp_arm).as_posix(),
        "manifest_sha256": sha256(extra / "manifest.json"),
    }
    entry = ledger_entry(lamp_arm, sha256(version), bundle=bundle)
    del entry["artifacts"]
    write_ledger(lamp_arm, entry)

    result = assessed(lamp_arm)

    assert statuses(result)[READBACK]["result"] == "pass"
    assert "EV-001 cad_valid pass" in statuses(result)[READBACK]["reasons"]
    assert "evidence.unsealed_version_file" not in codes(result)
