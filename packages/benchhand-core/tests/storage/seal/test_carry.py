# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Carry-forward: the listing of the other builds, the checks the seal carries into a version and what refuses or fails after the claim (FR-056, FR-057, FR-059, FR-062; research R7; SC-011)."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core.storage import bundles, carry, cleanup, seal, staged_results, staging
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.seal import SealOutcome, SealRefused
from benchhand_core.storage.staged_results import write_staged_result
from benchhand_core.storage.staging import StagingError
from benchhand_core.storage.verify import verify_bundle
from benchhand_core.storage.version_verify import verify_versions

from .support import (
    PART,
    PRODUCT_SHA,
    RESULT,
    STL,
    STL_SHA,
    _build,
    _check,
    _git_project,
    _refused,
    _sealed,
    _staged_rows,
    _tree,
    _versions,
)

PART_SHA = hashlib.sha256(PART).hexdigest()


def _listed(outcome: SealOutcome) -> list[tuple[str, str, str]]:
    return [(entry.kind.value, entry.subject, entry.reason.value) for entry in outcome.not_carried]


def test_the_carry_forward_listing_reports_the_build_json_of_every_build_but_the_one_sealed(
    layout: ProjectLayout,
) -> None:
    """FR-051: step 6 lists the other builds' results, so it reports their `build.json`. The sealed build's own one
    is the one step 2 chose, so a reread of it here, which can't change the winning entry, isn't reported."""
    _build(layout, "job-0", minute=0, result=False)
    _build(layout, "job-1", minute=1, result=False)
    chosen = staging.latest_staged_build(layout)
    assert chosen is not None
    older = (layout.staged_build("job-0") / "build.json").read_bytes()
    marker = layout.staged_build("job-1") / "build.json"
    marker.write_bytes(marker.read_bytes() + b"\n")  # an edit seen only by a reread after step 2

    with ProjectLock.hold(layout.root) as lock:
        judgement = carry.judge_results(layout, chosen, "v1", {}, lock)

    assert {path: sha256 for path, sha256 in judgement.reads.items() if path.endswith("/build.json")} == {
        ".benchhand/staging/job-0/build.json": hashlib.sha256(older).hexdigest()
    }


def test_a_build_json_linked_inside_the_project_is_listed_by_the_path_it_was_read_at(
    layout: ProjectLayout,
) -> None:
    """FR-051: a `build.json` that is a link to a file inside the project is read at the path it resolves to, and
    reported by that path, which the chain's containment accepts; one that resolves outside it isn't listed."""
    _build(layout, "job-1")
    marker = layout.staged_build("job-1") / "build.json"
    kept = layout.root / "kept.json"
    marker.rename(kept)
    marker.symlink_to(kept)

    listed = staging.completed_builds(layout)

    assert staging.build_json_reads(layout, listed) == {
        "kept.json": hashlib.sha256(kept.read_bytes()).hexdigest()
    }


def test_a_build_json_linked_outside_the_project_is_refused_by_name_never_listed_silently(
    layout: ProjectLayout,
) -> None:
    """FR-063: a `build.json` that resolves outside the project isn't read, and a listing names it
    (`storage.path_refused`) where it once skipped it; the seal that meets it is refused the same way."""
    _build(layout, "job-1")
    marker = layout.staged_build("job-1") / "build.json"
    outside = layout.root.parent / "outside.json"
    marker.rename(outside)
    marker.symlink_to(outside)

    with pytest.raises(StagingError) as raised:
        staging.completed_builds(layout)
    refused = seal.seal(layout)

    assert (raised.value.code, raised.value.path) == (
        "storage.path_refused",
        ".benchhand/staging/job-1/build.json",
    )
    assert isinstance(refused, SealRefused)
    assert [(f.code, f.path) for f in refused.findings] == [
        ("storage.path_refused", ".benchhand/staging/job-1/build.json")
    ]
    assert not staging.is_complete(layout, "job-1")


def _link_outside(layout: ProjectLayout, job_id: str) -> str:
    """Move the `build.json` of `job_id` outside the project and link it back; the project-relative path of the link."""
    link = layout.staged_build(job_id) / "build.json"
    outside = layout.root.parent / f"{job_id}-outside.json"
    link.rename(outside)
    link.symlink_to(outside)
    return link.relative_to(layout.root).as_posix()


def _build_json_sha(layout: ProjectLayout, job_id: str) -> str:
    return hashlib.sha256((layout.staged_build(job_id) / "build.json").read_bytes()).hexdigest()


def _after(real: Callable[..., Any], then: Callable[[], None], *, before: bool = False) -> Callable[..., Any]:
    """`real`, with `then` run after it returns, or before it with `before`: a change that lands between two steps."""

    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if before:
            then()
        found = real(*args, **kwargs)
        if not before:
            then()
        return found

    return wrapped


def test_a_refused_listing_keeps_the_digests_of_the_builds_it_read_before_it_refused(
    layout: ProjectLayout,
) -> None:
    """FR-051, FR-063: the listing that meets a `build.json` outside the project has read the earlier ones, and the
    estimate, which the tool makes before the seal, and the seal's own recovery and listing report them."""
    _build(layout, "job-0", minute=0, result=False)
    _build(layout, "job-1", minute=1, result=False)
    first = {".benchhand/staging/job-0/build.json": _build_json_sha(layout, "job-0")}
    path = _link_outside(layout, "job-1")
    estimated: dict[str, str] = {}
    sealed: dict[str, str] = {}

    with pytest.raises(StagingError) as raised:
        seal.estimate(layout, estimated.update)
    refused = _refused(seal.seal(layout, reads=sealed.update))

    assert (raised.value.code, raised.value.path) == ("storage.path_refused", path)
    assert estimated == first
    assert [(f.code, f.path) for f in refused.findings] == [("storage.path_refused", path)]
    assert {key: value for key, value in sealed.items() if key.endswith("/build.json")} == first


def test_a_refusal_of_step_6_s_listing_keeps_the_digests_of_the_builds_it_read_before(
    layout: ProjectLayout,
) -> None:
    """FR-051, FR-063: a `build.json` that leaves the project after step 2's listing is refused by step 6's, and the
    other build it read before that is still reported, as is the staged result of the sealed build it hashed before
    the listing, while it still stands in `results.taken`. The seal rolls back."""
    _build(layout, "job-0", minute=0, result=False)
    _build(layout, "job-1", minute=1, result=False)
    digest = _build(
        layout, "job-2", minute=2, result=False
    )  # the build the seal judges; step 6 lists job-0, job-1
    check = _check(layout, digest, "LMP-0001", job_id="job-2")
    taken = ".benchhand/staging/job-2/results.taken/checks/LMP-0001"
    paths: list[str] = []
    reads: dict[str, str] = {}
    standing: list[str] = []
    edited = layout.staged_build("job-0") / "build.json"

    def report(found: Mapping[str, str]) -> None:
        reads.update(found)
        standing.extend(path for path in found if (layout.root / path).is_file())

    def change() -> None:
        """After step 2 listed them: job-0 gains a byte step 6 reads, and job-1 leaves the project."""
        edited.write_bytes(edited.read_bytes() + b"\n")
        paths.append(_link_outside(layout, "job-1"))

    with mock.patch.object(seal, "_eligible_build", _after(seal._eligible_build, change)):
        refused = _refused(seal.seal(layout, reads=report))

    assert [(f.code, f.path) for f in refused.findings] == [("storage.path_refused", paths[0])]
    assert reads[".benchhand/staging/job-0/build.json"] == hashlib.sha256(edited.read_bytes()).hexdigest()
    assert reads[f"{taken}/manifest.json"] == check
    assert reads[f"{taken}/result.json"] == hashlib.sha256(RESULT).hexdigest()
    assert {f"{taken}/manifest.json", f"{taken}/result.json"} <= set(standing)
    assert not layout.sealed_version("v1").exists()
    assert layout.staged_build("job-2").is_dir()


def test_a_path_first_refused_in_the_cleanup_keeps_the_seal_published_with_a_cleanup_warning(
    layout: ProjectLayout,
) -> None:
    """FR-060, FR-063: a `build.json` that leaves the project after the seal's earlier listings and is met by step 13's
    keeps the version published; the seal succeeds with `storage.cleanup_failed`, naming the path."""
    _build(layout, "job-0", minute=0, result=False)
    _build(layout, "job-1", minute=2, result=False)  # sealed; job-2 sorts after it and is the one that leaves
    _build(layout, "job-2", minute=1, result=False)
    paths: list[str] = []
    cleaning = _after(seal.clean_staging, lambda: paths.append(_link_outside(layout, "job-2")), before=True)

    with mock.patch.object(seal, "clean_staging", cleaning):
        outcome = _sealed(seal.seal(layout))

    failed = [finding for finding in outcome.findings if finding.code == "storage.cleanup_failed"]
    assert [(f.severity.value, f.path) for f in failed] == [("warning", paths[0])]
    assert paths[0] in failed[0].message
    assert outcome.version == "v1"
    assert (layout.sealed_version("v1") / "manifest.json").is_file()
    assert outcome.staging_removed == ()


def test_the_cleanup_reports_the_builds_it_read_before_it_refused_a_path(layout: ProjectLayout) -> None:
    """FR-051: the listing of step 13 has read job-0 and job-1 when it refuses job-2, and reports both."""
    for index, job_id in enumerate(("job-0", "job-1", "job-2")):
        _build(layout, job_id, minute=index, result=False)
    read = {
        f".benchhand/staging/{job}/build.json": _build_json_sha(layout, job) for job in ("job-0", "job-1")
    }
    path = _link_outside(layout, "job-2")
    claim = layout.root / "claim"
    claim.write_bytes(b"claim")
    reported: dict[str, str] = {}

    done = cleanup.clean_staging(layout, "job-1", claim, [], reads=reported.update)

    assert reported == read
    assert [(f.code, f.path) for f in done.findings] == [("storage.cleanup_failed", path)]
    assert done.removed == ()


def test_step_6_never_reads_the_build_json_of_the_build_it_judges(layout: ProjectLayout) -> None:
    """FR-051: the sealed build's `build.json` was read by step 2, so step 6's listing of the other builds skips its
    folder before it opens the file; only the other build's `build.json` is opened."""
    _build(layout, "job-0", minute=0, result=False)
    _build(layout, "job-1", minute=1, result=False)
    chosen = staging.latest_staged_build(layout)
    assert chosen is not None
    opened: list[str] = []
    real = os.open

    def recording(path: Any, *args: Any, **kwargs: Any) -> int:
        if os.fsdecode(path).endswith("/build.json"):
            opened.append(Path(os.fsdecode(path)).parent.name)
        return real(path, *args, **kwargs)

    with ProjectLock.hold(layout.root) as lock, mock.patch.object(os, "open", recording):
        carry.judge_results(layout, chosen, "v1", {}, lock)

    assert opened == ["job-0"]


def test_carry_seals_the_checks_of_the_latest_build_byte_for_byte_and_none_of_another(
    layout: ProjectLayout,
) -> None:
    older = _build(layout, "job-0", minute=0, result=False)
    digest = _build(layout, "job-1", minute=1, result=False)
    check = _check(layout, digest, "LMP-0001")
    analysis = _check(
        layout, digest, "assembly", kind=BundleKind.analysis, binaries={"mesh/arm.stl": STL_SHA}
    )
    other = _check(layout, older, "LMP-0002", job_id="job-0")

    outcome = _sealed(seal.seal(layout))

    assert [(e.kind.value, e.subject, e.staged_manifest_sha256, e.sealed_path) for e in outcome.carried] == [
        ("analysis", "assembly", analysis, ".benchhand/sealed/analysis/v1/assembly"),
        ("checks", "LMP-0001", check, ".benchhand/sealed/checks/v1/LMP-0001"),
    ]
    assert [
        (e.kind.value, e.subject, e.staged_manifest_sha256, e.reason.value) for e in outcome.not_carried
    ] == [("checks", "LMP-0002", other, "other_build")]
    assert (layout.sealed(BundleKind.checks) / "v1/LMP-0001/result.json").read_bytes() == RESULT
    assert (layout.sealed(BundleKind.analysis) / "v1/assembly/result.json").read_bytes() == RESULT
    assert (layout.sealed(BundleKind.analysis) / "v1/assembly/mesh/arm.stl").read_bytes() == STL
    assert sorted(path.name for path in layout.sealed(BundleKind.checks).iterdir()) == ["v1"]
    assert sorted(path.name for path in (layout.sealed(BundleKind.checks) / "v1").iterdir()) == ["LMP-0001"]
    assert verify_bundle(layout, ".benchhand/sealed/checks/v1/LMP-0001") == ()
    assert verify_bundle(layout, ".benchhand/sealed/analysis/v1/assembly") == ()


def test_carry_writes_the_sealed_manifest_of_a_result_with_its_path_kind_version_and_version_digest(
    layout: ProjectLayout,
) -> None:
    digest = _build(layout, result=False)
    _check(
        layout,
        digest,
        "LMP-0001",
        inputs={"design/product.yaml": PRODUCT_SHA, "design/parts/LMP-0001/part.yaml": PART_SHA},
    )

    outcome = _sealed(seal.seal(layout))

    version_bytes = (layout.sealed_version("v1") / "manifest.json").read_bytes()
    assert outcome.manifest_sha256 == hashlib.sha256(version_bytes).hexdigest()
    sealed = json.loads((layout.sealed(BundleKind.checks) / "v1/LMP-0001/manifest.json").read_bytes())
    assert sealed == {
        "files": {"result.json": hashlib.sha256(RESULT).hexdigest()},
        "kind": "checks",
        "build_digest": digest,
        "inputs": {"design/product.yaml": PRODUCT_SHA, "design/parts/LMP-0001/part.yaml": PART_SHA},
        "path": ".benchhand/sealed/checks/v1/LMP-0001",
        "version": "v1",
        "version_manifest_sha256": hashlib.sha256(version_bytes).hexdigest(),
    }


def test_carry_lists_an_edited_input_as_changed_input_with_each_changed_path(layout: ProjectLayout) -> None:
    digest = _build(layout, result=False)
    stale = hashlib.sha256(b"pn: LMP-0001\nmake_buy: buy\n").hexdigest()
    staged = _check(
        layout,
        digest,
        "LMP-0001",
        inputs={
            "design/product.yaml": PRODUCT_SHA,
            "design/parts/LMP-0001/part.yaml": stale,
            "design/removed.yaml": stale,
        },
    )

    outcome = _sealed(seal.seal(layout))

    assert outcome.carried == ()
    assert [(e.staged_manifest_sha256, e.reason.value, e.changed_inputs) for e in outcome.not_carried] == [
        (staged, "changed_input", ["design/parts/LMP-0001/part.yaml", "design/removed.yaml"])
    ]
    assert not (layout.sealed(BundleKind.checks) / "v1").exists()


def test_carry_lists_a_tampered_result_as_manifest_unverified(layout: ProjectLayout) -> None:
    digest = _build(layout, result=False)
    staged = _check(layout, digest, "LMP-0001")
    (layout.staged_results("job-1") / "checks/LMP-0001/result.json").write_bytes(b'{"status": "pass!"}')

    outcome = _sealed(seal.seal(layout))

    assert outcome.carried == ()
    assert [(e.staged_manifest_sha256, e.reason.value, e.changed_inputs) for e in outcome.not_carried] == [
        (staged, "manifest_unverified", None)
    ]
    assert not (layout.sealed(BundleKind.checks) / "v1").exists()


def test_carry_lists_a_result_with_an_edited_manifest_as_manifest_unverified(layout: ProjectLayout) -> None:
    digest = _build(layout, result=False)
    _check(layout, digest, "LMP-0001")
    manifest = layout.staged_results("job-1") / "checks/LMP-0001/manifest.json"
    document = json.loads(manifest.read_bytes())
    document["files"]["result.json"] = "0" * 64
    manifest.write_bytes(json.dumps(document).encode())
    edited = hashlib.sha256(manifest.read_bytes()).hexdigest()

    outcome = _sealed(seal.seal(layout))

    assert outcome.carried == ()
    assert [(e.staged_manifest_sha256, e.reason.value) for e in outcome.not_carried] == [
        (edited, "manifest_unverified")
    ]
    assert not (layout.sealed(BundleKind.checks) / "v1").exists()


def test_carry_lists_a_result_dropped_into_results_by_hand_as_writer_unverified(
    layout: ProjectLayout,
) -> None:
    digest = _build(layout, result=False)
    assembled = bundles.assemble_unsealed_bundle(
        layout,
        FilesystemObjectStore(layout),
        kind=BundleKind.checks,
        files={"result.json": RESULT},
        fields={"build_digest": digest, "inputs": {"design/product.yaml": PRODUCT_SHA}},
    )
    folder = layout.staged_results("job-1") / "checks/LMP-0001"
    folder.parent.mkdir()
    assembled.rename(folder)
    staged = hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()

    outcome = _sealed(seal.seal(layout))

    assert outcome.carried == ()
    assert [(e.staged_manifest_sha256, e.reason.value) for e in outcome.not_carried] == [
        (staged, "writer_unverified")
    ]
    assert not (layout.sealed(BundleKind.checks) / "v1").exists()


def test_carry_lists_a_result_whose_row_was_lost_with_the_database_as_writer_unverified(
    layout: ProjectLayout,
) -> None:
    digest = _build(layout, result=False)
    staged = _check(layout, digest, "LMP-0001")
    for name in ("state.sqlite", "state.sqlite-wal", "state.sqlite-shm"):
        (layout.machine / name).unlink(missing_ok=True)

    outcome = _sealed(seal.seal(layout))

    assert outcome.carried == ()
    assert [(e.staged_manifest_sha256, e.reason.value) for e in outcome.not_carried] == [
        (staged, "writer_unverified")
    ]
    assert not (layout.sealed(BundleKind.checks) / "v1").exists()


def test_carry_credits_nothing_for_a_row_whose_result_never_landed(layout: ProjectLayout) -> None:
    digest = _build(layout, result=False)
    _check(layout, digest, "GHOST")
    shutil.rmtree(layout.staged_results("job-1") / "checks/GHOST")
    assert _staged_rows(layout) == [("checks", "GHOST")]

    outcome = _sealed(seal.seal(layout))

    assert (outcome.carried, outcome.not_carried) == ((), ())
    assert not (layout.sealed(BundleKind.checks) / "v1").exists()


def test_carry_publishes_exactly_the_set_the_seal_returns(layout: ProjectLayout) -> None:
    older = _build(layout, "job-0", minute=0, result=False)
    digest = _build(layout, "job-1", minute=1, result=False)
    _check(layout, digest, "LMP-0001")
    _check(layout, digest, "LMP-0003", inputs={"design/product.yaml": "0" * 64})
    _check(layout, digest, "LMP-0002", kind=BundleKind.analysis)
    _check(layout, older, "LMP-0004", job_id="job-0")

    outcome = _sealed(seal.seal(layout))

    published = sorted(
        folder.relative_to(layout.root).as_posix()
        for kind in BundleKind
        if kind is not BundleKind.versions
        for folder in (layout.sealed(kind) / "v1").glob("*")
    )
    assert (
        published
        == [entry.sealed_path for entry in outcome.carried]
        == [
            ".benchhand/sealed/analysis/v1/LMP-0002",
            ".benchhand/sealed/checks/v1/LMP-0001",
        ]
    )
    assert _listed(outcome) == [
        ("checks", "LMP-0003", "changed_input"),
        ("checks", "LMP-0004", "other_build"),
    ]


def test_carry_lists_a_kind_and_subject_once_with_the_sealed_build_first(layout: ProjectLayout) -> None:
    older = _build(layout, "job-0", minute=0, result=False)
    digest = _build(layout, "job-1", minute=1, result=False)
    _check(layout, older, "LMP-0001", job_id="job-0")
    _check(layout, digest, "LMP-0001")

    outcome = _sealed(seal.seal(layout))

    assert [entry.sealed_path for entry in outcome.carried] == [".benchhand/sealed/checks/v1/LMP-0001"]
    assert outcome.not_carried == ()


def test_the_version_manifest_lists_each_carried_check_by_kind_and_subject_and_no_other(
    layout: ProjectLayout,
) -> None:
    older = _build(layout, "job-0", minute=0, result=False)
    digest = _build(layout, "job-1", minute=1, result=False)
    _check(layout, digest, "LMP-0001")
    _check(layout, digest, "assembly", kind=BundleKind.analysis)
    _check(layout, older, "LMP-0002", job_id="job-0")

    outcome = _sealed(seal.seal(layout))

    manifest = json.loads((layout.sealed_version("v1") / "manifest.json").read_bytes())
    assert manifest["carried"] == [
        {"kind": "analysis", "subject": "assembly"},
        {"kind": "checks", "subject": "LMP-0001"},
    ]
    assert [(e.kind.value, e.subject) for e in outcome.carried] == [
        ("analysis", "assembly"),
        ("checks", "LMP-0001"),
    ]


def test_version_verify_reports_a_check_folder_removed_from_a_completed_version(
    layout: ProjectLayout,
) -> None:
    digest = _build(layout, result=False)
    _check(layout, digest, "LMP-0001")
    _sealed(seal.seal(layout))
    assert verify_versions(layout) == ()

    shutil.rmtree(layout.sealed(BundleKind.checks) / "v1/LMP-0001")

    assert [(f.code, f.severity.value, f.path) for f in verify_versions(layout)] == [
        ("version.file_missing", "error", ".benchhand/sealed/checks/v1/LMP-0001/manifest.json")
    ]


def test_carry_reruns_no_check_and_adds_no_staged_result(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = _build(layout, result=False)
    _check(layout, digest, "LMP-0001")
    before = _tree(layout.staged_build("job-1") / "results")
    rows = _staged_rows(layout)

    def no_check(*_arguments: object, **_keywords: object) -> None:
        raise AssertionError("the seal ran a check")

    monkeypatch.setattr(staged_results, "write_staged_result", no_check)
    monkeypatch.setattr(seal.carry, "write_staged_result", no_check, raising=False)

    outcome = _sealed(seal.seal(layout))

    assert [entry.subject for entry in outcome.carried] == ["LMP-0001"]
    sealed_result = layout.root / outcome.carried[0].sealed_path / "result.json"
    assert sealed_result.read_bytes() == before["checks/LMP-0001/result.json"]
    assert _staged_rows(layout) == rows


def test_carry_that_fails_after_the_claim_answers_seal_incomplete_naming_the_carried_checks(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = _build(layout, result=False)
    _check(layout, digest, "LMP-0001")

    def no_publish(*_arguments: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(seal.carry, "publish_carried", no_publish)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject, f.message) for f in refused.findings] == [
        (
            "version.seal_incomplete",
            "v1",
            "The version v1 is published and stands, but these steps are left: carried_checks, managed_files.",
        )
    ]
    assert _versions(layout) == [
        "v1",
        f"v1.{hashlib.sha256((layout.sealed_version('v1') / 'manifest.json').read_bytes()).hexdigest()[:12]}.claim.json",
    ]


def test_carry_refuses_a_result_git_would_ignore_before_anything_is_published(layout: ProjectLayout) -> None:
    _git_project(layout)
    (layout.sealed_root).mkdir(parents=True, exist_ok=True)
    (layout.sealed_root / ".gitignore").write_text("/checks/\n")
    digest = _build(layout, result=False)
    product = hashlib.sha256((layout.design / "product.yaml").read_bytes()).hexdigest()
    _check(layout, digest, "LMP-0001", inputs={"design/product.yaml": product})
    before = (_tree(layout.sealed_root), _tree(layout.staging))

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["ignores.shadowed"]
    assert refused.findings[0].message.startswith(
        "Git ignores files the version would track, despite the managed exceptions: "
        ".benchhand/sealed/checks/v1/LMP-0001/manifest.json, .benchhand/sealed/checks/v1/LMP-0001/result.json"
    )
    assert (_tree(layout.sealed_root), _tree(layout.staging)) == before
    assert _versions(layout) == []


def test_carry_refuses_a_result_whose_sealed_manifest_would_pass_the_reader_cap_before_the_commit_point(
    layout: ProjectLayout,
) -> None:
    digest = _build(layout, result=False)
    sizes = []
    for subject, note in (("LMP-0001", ""), ("LMP-0002", "x" * 1000)):
        written = write_staged_result(
            layout,
            FilesystemObjectStore(layout),
            job_id="job-1",
            build_digest=digest,
            kind=BundleKind.checks,
            subject=subject,
            files={"result.json": RESULT},
            inputs={"design/product.yaml": PRODUCT_SHA},
            fields={"note": note},
        )
        sizes.append(len((written.folder / "manifest.json").read_bytes()))
    shutil.rmtree(layout.staged_results("job-1") / "checks")
    padding = bundles.MANIFEST_CAP - 20 - (sizes[0] - len('"note":""'))  # room left in the staged manifest
    write_staged_result(
        layout,
        FilesystemObjectStore(layout),
        job_id="job-1",
        build_digest=digest,
        kind=BundleKind.checks,
        subject="LMP-0001",
        files={"result.json": RESULT},
        inputs={"design/product.yaml": PRODUCT_SHA},
        fields={"note": "x" * (padding)},
    )
    staged = len((layout.staged_results("job-1") / "checks/LMP-0001/manifest.json").read_bytes())
    assert bundles.MANIFEST_CAP - 128 < staged <= bundles.MANIFEST_CAP
    before = _tree(layout.staging)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["storage.budget_exceeded"]
    assert _tree(layout.staging) == before
    assert _versions(layout) == []
