# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The seal's publication order and its recovery at every boundary, with real processes killed there (spec 003,
FR-060, FR-061, FR-064, SC-013; research R6 steps 1 and 8 and its publish boundaries table; ADR-0026).

Each boundary test kills a seal in a process of its own (`fixtures/seal_in_process.py`) at one boundary, reads the
store there with the evidence reader and verification, then runs the next seal, with the state database kept and
with it deleted before that seal, once on a fresh project each (twice at step 11: killed after 1 and after 2 of the
3 carried checks). The evidence reader says what a reader may use; verification says
whether a missing claim or carried check is ever read as a pass."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import yaml
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind, VersionPart
from benchhand_contracts.models.version.seal_schema import RecoveredSeal, RecoveryStep
from benchhand_core.record.evidence.paths import SEALED_ROOT
from benchhand_core.record.evidence.reader import (
    BuiltVersionError,
    carried_checks,
    collect_packets,
    sealed_folder,
)
from benchhand_core.record.evidence.source import WorkingTree
from benchhand_core.storage import atomic, bundles, carry, cleanup, recovery, seal
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.ignores import render_gitattributes, render_gitignore
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.seal import SealOutcome, SealRefused
from benchhand_core.storage.staged_results import write_staged_result
from benchhand_core.storage.staging import BuildWriter
from benchhand_core.storage.state import _SIDECAR_SUFFIXES
from benchhand_core.storage.version_verify import verify_versions

SEAL_IN_PROCESS = Path(__file__).parent.parent / "fixtures/seal_in_process.py"
KILL_WAIT_SECONDS = 120.0
SUBJECTS = ("LMP-0001", "LMP-0002", "LMP-0003")
STL = b"solid arm\nendsolid arm\n"
REPORT = b'{"mass_g": 41}'
PART = b"pn: LMP-0001\nmake_buy: make\n"
STATE_FILES = ("state.sqlite", *("state.sqlite" + suffix for suffix in _SIDECAR_SUFFIXES))
_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")


def _example(name: str) -> Any:
    text = (files("benchhand_contracts") / f"examples/record/{name}.examples.json").read_text()
    return json.loads(text)["cases"][0]["valid"][0]


PACKET = json.dumps(_example("manufacturing-check-result"), sort_keys=True).encode()
"""A required-check packet the evidence reader collects once it is sealed and bound to its version."""


@pytest.fixture(autouse=True)
def _plain_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Git reads its repository from the environment first; a developer's own settings must not leak in."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


def _product(storage: dict[str, Any] | None = None) -> bytes:
    product: dict[str, Any] = _example("product")
    product.pop("storage", None)
    if storage is not None:
        product["storage"] = storage
    return yaml.safe_dump(product, sort_keys=False).encode()


def _project(folder: Path, storage: dict[str, Any] | None = None) -> ProjectLayout:
    """A project outside git with a product record and a part record."""
    (folder / "design/parts/LMP-0001").mkdir(parents=True)
    (folder / "design/product.yaml").write_bytes(_product(storage))
    (folder / "design/parts/LMP-0001/part.yaml").write_bytes(PART)
    return ProjectLayout(folder.resolve())


def _git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(folder), *_IDENTITY, *args], capture_output=True, check=True)


def _build(layout: ProjectLayout, job_id: str, minute: int) -> str:
    """A completed staged build of the record as it stands: one text output and one STL from the object store."""
    source = layout.root.parent / f"{layout.root.name}-{job_id}.stl"
    source.write_bytes(STL)
    sha256 = FilesystemObjectStore(layout).put(source)
    writer = BuildWriter.start(layout, job_id)
    writer.write_output("metrics/report.json", REPORT)
    writer.link_binary(sha256, "parts/LMP-0001.stl")
    return writer.complete(
        snapshot(layout.root),
        {"LMP-0001": VersionPart.model_validate({"outputs": ["parts/LMP-0001.stl"]})},
        completed_at=datetime(2026, 11, 28, 9, minute, tzinfo=UTC),
    )


NESTED = "evidence/log.txt"  # a file in a subfolder of LMP-0002's result, with `nested`


def _checks(layout: ProjectLayout, digest: str, job_id: str, *, nested: bool = False) -> None:
    """One check result per subject of `SUBJECTS`, by benchhand's staged-result writer; with `nested`, LMP-0002's
    also holds `NESTED`."""
    product_sha = hashlib.sha256((layout.design / "product.yaml").read_bytes()).hexdigest()
    for subject in SUBJECTS:
        written = write_staged_result(
            layout,
            FilesystemObjectStore(layout),
            job_id=job_id,
            build_digest=digest,
            kind=BundleKind.checks,
            subject=subject,
            files={"result.json": PACKET} | ({NESTED: b"log\n"} if nested and subject == "LMP-0002" else {}),
            inputs={"design/product.yaml": product_sha},
        )
        assert written.carried


def _staged_project(
    folder: Path, storage: dict[str, Any] | None = None, *, nested: bool = False
) -> ProjectLayout:
    """A project with the staged build `job-1` and its three checks."""
    layout = _project(folder, storage)
    _checks(layout, _build(layout, "job-1", minute=1), "job-1", nested=nested)
    return layout


def _killed(layout: ProjectLayout, kill_at: str, **options: Any) -> None:
    """Seal in a process of its own, killed with SIGKILL at `kill_at`."""
    config = {"root": str(layout.root), "kill_at": kill_at, **options}
    child = subprocess.run(
        [sys.executable, str(SEAL_IN_PROCESS), json.dumps(config)],
        capture_output=True,
        timeout=KILL_WAIT_SECONDS,
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, (child.returncode, child.stdout, child.stderr)


def _delete_state(layout: ProjectLayout) -> None:
    for name in STATE_FILES:
        (layout.machine / name).unlink(missing_ok=True)


def _tree(folder: Path) -> dict[str, bytes | None]:
    """Every entry below `folder` by relative path: a file's bytes, None for a folder."""
    if not folder.exists():
        return {}
    return {
        path.relative_to(folder).as_posix(): (path.read_bytes() if path.is_file() else None)
        for path in sorted(folder.rglob("*"))
    }


def _sealed(outcome: SealOutcome | SealRefused) -> SealOutcome:
    assert isinstance(outcome, SealOutcome), outcome
    return outcome


def _refused(outcome: SealOutcome | SealRefused) -> SealRefused:
    assert isinstance(outcome, SealRefused), outcome
    return outcome


def _codes(findings: Any) -> list[str]:
    return [finding.code for finding in findings]


def _check_folders(layout: ProjectLayout, label: str) -> list[str]:
    folder = layout.sealed(BundleKind.checks) / label
    return sorted(os.listdir(folder)) if folder.is_dir() else []


def _version_folders_without_manifest(layout: ProjectLayout) -> list[str]:
    versions = layout.sealed(BundleKind.versions)
    if not versions.is_dir():
        return []
    return [
        entry.name
        for entry in versions.iterdir()
        if entry.is_dir() and not (entry / "manifest.json").is_file()
    ]


def _bound_checks(layout: ProjectLayout, label: str) -> list[str] | None:
    """What the evidence reader reads of version `label`: None when it isn't built, else the subjects of the check
    bundles whose packets it binds to the version; a check that isn't there is not assessed."""
    tree = WorkingTree(layout.root)
    try:
        folder = sealed_folder(tree, label)
    except BuiltVersionError:
        return None
    carried = carried_checks(SEALED_ROOT, folder.manifest.data)
    _, findings, bound, _ = collect_packets(tree, SEALED_ROOT, label, folder.manifest.sha256, carried)
    bound_subjects = sorted(bundle.rsplit("/", 1)[1] for bundle in bound)
    # A subject the manifest lists as carried whose bundle hasn't landed is stale (audit G2, bhn-nshgn): the one
    # finding each, and nothing else.
    gone = sorted(carried - set(bound_subjects))
    assert sorted((finding.code, finding.path) for finding in findings) == [
        ("packet.invalid", f"{SEALED_ROOT}/checks/{label}/{subject}/result.json") for subject in gone
    ]
    return bound_subjects


@dataclass(frozen=True)
class Boundary:
    """A kill point of research R6's table: whether the version is published there, how many carried checks stand,
    whether the claim does, and the steps the next seal's recovery performs."""

    kill_at: str
    committed: bool
    landed: int
    claimed: bool
    completed: tuple[RecoveryStep, ...] | None


_ALL = (
    RecoveryStep.claim,
    RecoveryStep.carried_checks,
    RecoveryStep.managed_files,
    RecoveryStep.staging_cleanup,
)
BOUNDARIES = {
    "during_7": Boundary("during_assembly", False, 0, False, None),
    "during_8": Boundary("during_intent", False, 0, False, None),
    "before_8": Boundary("before_intent", False, 0, False, None),
    "after_8": Boundary("after_intent", False, 0, False, None),
    "after_9": Boundary("after_publish", True, 0, False, _ALL),
    "during_11": Boundary("during_carried", True, 1, True, _ALL[1:]),
    "after_11": Boundary("after_carried", True, 3, True, _ALL[2:]),
    "after_12": Boundary("after_managed", True, 3, True, _ALL[3:]),
    "during_13": Boundary("during_cleanup", True, 3, True, _ALL[3:]),
}


# One case per boundary, and a second for step 11, which `_kill_point` kills after 1 carried check at variant 0 and
# after 2 at variant 1 (SC-013, amended 2026-12-20).
CASES = [(name, 0) for name in BOUNDARIES] + [("during_11", 1)]


def _kill_point(boundary: Boundary, run: int) -> tuple[str, int]:
    """The kill point of `run` and the carried checks standing there: during step 11, after 1 or 2 of the 3."""
    if boundary.kill_at != "during_carried":
        return boundary.kill_at, boundary.landed
    landed = 1 + run % 2
    return f"during_carried:{landed}", landed


def _expected_verification(boundary: Boundary, landed: int) -> list[str]:
    """What verification says at the kill point: never a pass while a claim or a listed check is missing."""
    if not boundary.committed:
        return ["version.not_sealed"]
    return (["version.seal_incomplete"] if not boundary.claimed else []) + ["version.file_missing"] * (
        3 - landed
    )


def _read_at_kill(layout: ProjectLayout, boundary: Boundary, landed: int) -> None:
    assert _version_folders_without_manifest(layout) == []
    assert _bound_checks(layout, "v1") == (list(SUBJECTS[:landed]) if boundary.committed else None)
    assert _codes(verify_versions(layout)) == _expected_verification(boundary, landed)
    with ProjectLock.hold(layout.root):  # the killed seal's lock ended with its process
        pass


def _assert_v1_complete(layout: ProjectLayout) -> None:
    """Version v1 stands with its claim and exactly the three checks its intent listed, each holding the staged
    packet, which the evidence reader binds to v1, and every version verifies, its claim included."""
    assert _check_folders(layout, "v1") == list(SUBJECTS)
    for subject in SUBJECTS:
        assert (layout.sealed(BundleKind.checks) / "v1" / subject / "result.json").read_bytes() == PACKET
    assert _bound_checks(layout, "v1") == list(SUBJECTS)
    assert verify_versions(layout) == ()


@contextlib.contextmanager
def _judged() -> Iterator[list[str]]:
    """The job ids of the builds that carry-forward judged meanwhile."""
    judged: list[str] = []
    real = carry.judge_results

    def judge(layout: ProjectLayout, build: Any, *args: Any) -> Any:
        judged.append(build.job_id)
        return real(layout, build, *args)

    with mock.patch.object(carry, "judge_results", judge):
        yield judged


def _next_seal_after_commit(layout: ProjectLayout, boundary: Boundary) -> None:
    _build(layout, "job-2", minute=2)
    with _judged() as judged:
        outcome = _sealed(seal.seal(layout))

    assert judged == ["job-2"]  # the interrupted seal's checks are carried from its intent, not judged again
    assert outcome.version == "v2"
    if boundary.completed is None:
        assert (outcome.recovered, "version.recovered" in _codes(outcome.findings)) == (None, False)
    else:
        assert outcome.recovered == RecoveredSeal(version="v1", completed=list(boundary.completed))
        assert [f.message for f in outcome.findings if f.code == "version.recovered"] == [
            "The interrupted seal of v1 is completed; the steps this seal performed: "
            + ", ".join(step.value for step in boundary.completed)
            + "."
        ]
    assert outcome.staging_removed == ("job-1", "job-2")
    _assert_v1_complete(layout)
    assert os.listdir(layout.staging) == []


def _next_seal_before_commit(layout: ProjectLayout, before: dict[str, bytes | None], database: str) -> None:
    handed_back: list[dict[str, bytes | None]] = []
    real = seal._eligible_build

    def eligible(layout: ProjectLayout, *reads: Any) -> Any:
        handed_back.append(_tree(layout.staging))
        return real(layout, *reads)

    with mock.patch.object(seal, "_eligible_build", eligible):
        outcome = _sealed(seal.seal(layout))

    assert handed_back == [before]  # byte-identical after recovery's hand-back, the intent and assembly gone
    assert (outcome.version, outcome.recovered) == ("v1", None)
    if database == "kept":
        assert ([e.subject for e in outcome.carried], outcome.not_carried) == (list(SUBJECTS), ())
        _assert_v1_complete(layout)
    else:
        assert outcome.carried == ()
        assert [(e.subject, e.reason.value) for e in outcome.not_carried] == [
            (subject, "writer_unverified") for subject in SUBJECTS
        ]
    assert os.listdir(layout.staging) == []


@pytest.mark.parametrize("database", ["kept", "deleted"])
@pytest.mark.parametrize(("name", "variant"), CASES)
def test_a_seal_killed_at_each_boundary_reads_as_never_passed_and_the_next_seal_completes_it(
    tmp_path: Path, name: str, variant: int, database: str
) -> None:
    """SC-013, FR-060: at every kill point of research R6's table, in one run each, no reader sees a version
    folder without its manifest, a missing claim or carried check is never a pass, and the next seal completes the
    claim, exactly the checks its intent lists and the cleanup before it takes its own label, or, before the
    commit point, hands staging back byte for byte."""
    boundary = BOUNDARIES[name]
    layout = _staged_project(tmp_path / "project")
    before = _tree(layout.staging)
    kill_at, landed = _kill_point(boundary, variant)

    _killed(layout, kill_at)

    _read_at_kill(layout, boundary, landed)
    if database == "deleted":
        _delete_state(layout)
    if boundary.committed:
        _next_seal_after_commit(layout, boundary)
    else:
        _next_seal_before_commit(layout, before, database)


def _store(layout: ProjectLayout) -> dict[str, dict[str, bytes | None]]:
    return {"sealed": _tree(layout.sealed_root), "staging": _tree(layout.staging)}


def _finding(outcome: SealOutcome | SealRefused, code: str) -> list[tuple[str | None, str | None, str]]:
    return [(f.subject, f.path, f.message) for f in outcome.findings if f.code == code]


def test_a_full_disk_after_the_commit_point_is_seal_incomplete_and_a_retry_without_the_database_completes_it(
    tmp_path: Path,
) -> None:
    """FR-060, FR-064: the version stands and verifies; the retry needs no new build and seals nothing twice."""
    layout = _staged_project(tmp_path / "project")
    full = OSError(errno.ENOSPC, "No space left on device")

    with mock.patch.object(carry, "publish_bundle", side_effect=full):
        refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject, f.message) for f in refused.findings] == [
        (
            "version.seal_incomplete",
            "v1",
            "The version v1 is published and stands, but these steps are left: carried_checks, managed_files.",
        )
    ]
    assert _bound_checks(layout, "v1") == []  # the evidence reader reads v1 as built; no check has landed
    _delete_state(layout)

    outcome = _sealed(seal.seal(layout))

    assert (outcome.version, outcome.recovered) == (
        "v1",
        RecoveredSeal(
            version="v1",
            completed=[RecoveryStep.carried_checks, RecoveryStep.managed_files, RecoveryStep.staging_cleanup],
        ),
    )
    assert [entry.subject for entry in outcome.carried] == list(SUBJECTS)
    assert outcome.staging_removed == ("job-1",)
    assert [name for name in sorted(os.listdir(layout.sealed(BundleKind.versions)))][:1] == ["v1"]
    assert (
        len(os.listdir(layout.sealed(BundleKind.versions))) == 2
    )  # v1 and its one claim: nothing sealed twice
    _assert_v1_complete(layout)


def test_a_cancellation_after_the_commit_point_takes_effect_only_after_the_managed_files_are_restored(
    tmp_path: Path,
) -> None:
    """FR-060: from the commit point on the seal isn't stopped by a cancellation before its managed files stand."""
    layout = _staged_project(tmp_path / "project")
    published: list[bool] = []
    asked_after: list[bool] = []
    real = seal.publish_bundle

    def publish(*args: Any, **kwargs: Any) -> Any:
        folder = real(*args, **kwargs)
        published.append(True)
        return folder

    def cancelled() -> bool:
        if published:
            asked_after.append(True)
        return bool(published)

    with mock.patch.object(seal, "publish_bundle", publish):
        outcome = _sealed(seal.seal(layout, cancelled=cancelled))

    assert asked_after == []
    assert outcome.managed_files_restored == (".benchhand/.gitignore", ".benchhand/.gitattributes")
    _assert_v1_complete(layout)


def test_a_next_seal_refused_by_a_label_collision_leaves_the_interrupted_seal_unchanged(
    tmp_path: Path,
) -> None:
    """FR-060, analyze check C1: the policy refuses before recovery writes anything."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_publish")
    other = {"version": "v1", "manifest_sha256": "0" * 64, "build_digest": "1" * 64}
    layout.label_claim("v1", "0" * 12).write_bytes(json.dumps(other).encode())
    before = _store(layout)

    refused = _refused(seal.seal(layout))

    assert _codes(refused.findings) == ["version.label_collision"]
    assert _store(layout) == before
    assert layout.seal_intent("job-1").is_file()


def test_a_next_seal_refused_off_the_main_line_leaves_the_interrupted_seal_unchanged(tmp_path: Path) -> None:
    """FR-060, FR-023: off the main line the next seal writes nothing, its recovery included."""
    layout = _project(tmp_path / "project", {"main_line": "trunk"})
    _git(layout.root, "init", "-q", "-b", "trunk")
    _git(layout.root, "commit", "-q", "--allow-empty", "-m", "first")
    _checks(layout, _build(layout, "job-1", minute=1), "job-1")
    _killed(layout, "after_publish")
    _git(layout.root, "checkout", "-q", "-b", "feature")
    before = _store(layout)

    refused = _refused(seal.seal(layout))

    assert _codes(refused.findings) == ["version.not_main_line"]
    assert _store(layout) == before
    assert layout.seal_intent("job-1").is_file()


def test_an_intent_whose_build_json_is_gone_is_cleaned_up_with_seal_incomplete_and_a_new_build_to_run(
    tmp_path: Path,
) -> None:
    """FR-060: an intent with no version published and its build gone can't be completed."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_intent")
    layout.staged_build_manifest("job-1").unlink()

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject, f.action) for f in refused.findings] == [
        ("version.seal_incomplete", "v1", "Run a build, then seal it.")
    ]
    assert os.listdir(layout.staging) == []
    assert not layout.sealed(BundleKind.versions).exists()


def test_a_listed_check_whose_staged_file_changed_by_one_byte_is_carry_lost(tmp_path: Path) -> None:
    """FR-060: a staged file that no longer hashes to its untouched staged manifest is never carried."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_publish")
    staged = layout.taken_results("job-1") / "checks/LMP-0002/result.json"
    data = bytearray(staged.read_bytes())
    data[-2] ^= 1
    staged.write_bytes(bytes(data))

    outcome = _sealed(seal.seal(layout))

    assert _finding(outcome, "version.carry_lost") == [
        (
            "v1",
            ".benchhand/sealed/checks/v1/LMP-0002",
            "The seal of v1 carried the checks result LMP-0002, but its staged result is changed or gone, so it "
            "couldn't be sealed; it isn't assessed.",
        )
    ]
    assert _check_folders(layout, "v1") == ["LMP-0001", "LMP-0003"]
    assert _codes(verify_versions(layout)) == ["version.file_missing"]  # the version lists it: never a pass


@pytest.mark.parametrize("change", ["manifest", "gone"])
def test_a_listed_check_whose_staged_manifest_changed_or_is_gone_is_carry_lost(
    tmp_path: Path, change: str
) -> None:
    """FR-060: a staged manifest without the listed sha256, or no staged result at all, is never carried."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_publish")
    staged = layout.taken_results("job-1") / "checks/LMP-0002"
    if change == "gone":
        shutil.rmtree(staged)
    else:
        (staged / "manifest.json").write_bytes((staged / "manifest.json").read_bytes() + b"\n")

    outcome = _sealed(seal.seal(layout))

    assert [path for _, path, _ in _finding(outcome, "version.carry_lost")] == [
        ".benchhand/sealed/checks/v1/LMP-0002"
    ]
    assert _check_folders(layout, "v1") == ["LMP-0001", "LMP-0003"]


def test_a_listed_check_already_at_its_target_with_the_same_bytes_is_accepted(tmp_path: Path) -> None:
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "during_carried:1")
    landed = _tree(layout.sealed(BundleKind.checks) / "v1/LMP-0001")

    outcome = _sealed(seal.seal(layout))

    assert outcome.recovered is not None
    assert _tree(layout.sealed(BundleKind.checks) / "v1/LMP-0001") == landed
    _assert_v1_complete(layout)


def test_a_listed_check_already_at_its_target_with_other_bytes_is_check_conflict_and_changes_nothing(
    tmp_path: Path,
) -> None:
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "during_carried:1")
    (layout.sealed(BundleKind.checks) / "v1/LMP-0001/result.json").write_bytes(b'{"other": true}')
    before = _store(layout)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject, f.path) for f in refused.findings] == [
        (
            "version.check_conflict",
            ".benchhand/sealed/checks/v1/LMP-0001",
            ".benchhand/sealed/checks/v1/LMP-0001",
        )
    ]
    assert _store(layout) == before


def test_an_intent_whose_version_digest_differs_from_the_published_manifest_is_check_conflict_and_changes_nothing(
    tmp_path: Path,
) -> None:
    """Re-check of e1dfc952, rulings 2 and 3: recovery never completes a version that its intent doesn't name."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_publish")
    intent = layout.seal_intent("job-1")
    document = json.loads(intent.read_bytes())
    intent.write_bytes(json.dumps(document | {"manifest_sha256": "f" * 64}).encode())
    before = _store(layout)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject) for f in refused.findings] == [
        ("version.check_conflict", ".benchhand/sealed/versions/v1")
    ]
    assert _store(layout) == before


def test_a_version_with_neither_claim_nor_intent_gets_its_claim(tmp_path: Path) -> None:
    """FR-060: staging was deleted after the commit point; the claim is derived from the verified version folder."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_publish")
    shutil.rmtree(layout.staging)

    outcome = _sealed(seal.seal(layout))

    assert (outcome.version, outcome.recovered) == (
        "v1",
        RecoveredSeal(version="v1", completed=[RecoveryStep.claim]),
    )
    assert _codes(verify_versions(layout)) == ["version.file_missing"] * 3  # its checks stay not assessed


def test_recovery_of_two_interrupted_seals_keeps_the_later_build_until_its_own_completion(
    tmp_path: Path,
) -> None:
    """Re-check of e1dfc952: the cleanup of claim-named builds never removes a build holding an intent that
    recovery still completes."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_publish")
    _checks(layout, _build(layout, "job-2", minute=2), "job-2")
    claim_failed = OSError(errno.EIO, "I/O error")
    with (
        mock.patch.object(seal, "recover", return_value=recovery.Recovery(())),
        mock.patch.object(seal, "write_label_claim", side_effect=claim_failed),
    ):
        assert _codes(_refused(seal.seal(layout)).findings) == ["version.seal_incomplete"]
    assert layout.seal_intent("job-1").is_file() and layout.seal_intent("job-2").is_file()

    outcome = _sealed(seal.seal(layout))

    assert outcome.version == "v2"
    assert outcome.recovered == RecoveredSeal(
        version="v2",
        completed=[RecoveryStep.claim, RecoveryStep.carried_checks, RecoveryStep.staging_cleanup],
    )
    assert _codes(f for f in outcome.findings if f.code in {"version.recovered", "storage.build_kept"}) == [
        "version.recovered",
        "storage.build_kept",
        "version.recovered",
    ]
    assert outcome.staging_removed == ("job-1", "job-2")
    assert (_check_folders(layout, "v1"), _check_folders(layout, "v2")) == (list(SUBJECTS), list(SUBJECTS))
    assert verify_versions(layout) == ()


def test_the_intent_and_its_folder_are_synced_before_the_version_rename_and_sealed_versions_after_it(
    tmp_path: Path,
) -> None:
    """FR-060: the intent is durable before the commit point, the version after it."""
    layout = _staged_project(tmp_path / "project")
    events: list[str] = []
    real_temporary, real_folder, real_rename = (
        atomic._synced_temporary,
        atomic.sync_folder,
        bundles.rename_noreplace,
    )

    def temporary(path: Path, data: bytes, **kwargs: Any) -> Path:
        written = real_temporary(path, data, **kwargs)
        events.append(f"file {path.relative_to(layout.root).as_posix()}")
        return written

    def folder(path: Path) -> None:
        real_folder(path)
        events.append(f"folder {Path(path).relative_to(layout.root).as_posix()}")

    def rename(source_fd: int, source: str, target_fd: int, target: str) -> None:
        real_rename(source_fd, source, target_fd, target)
        events.append(f"rename {target}")

    with (
        mock.patch.object(atomic, "_synced_temporary", temporary),
        mock.patch.object(atomic, "sync_folder", folder),
        mock.patch.object(bundles, "sync_folder", folder),
        mock.patch.object(bundles, "rename_noreplace", rename),
    ):
        _sealed(seal.seal(layout))

    intent = events.index("file .benchhand/staging/job-1/seal.json")
    synced = events.index("folder .benchhand/staging/job-1", intent)
    renamed = events.index("rename v1")
    assert intent < synced < renamed < events.index("folder .benchhand/sealed/versions", renamed)


def test_a_failed_sync_of_sealed_versions_is_durability_unconfirmed_and_a_seal_killed_after_it_is_committed(
    tmp_path: Path,
) -> None:
    """FR-060: a failed fsync after the publishing rename doesn't undo the commit."""
    layout = _staged_project(tmp_path / "first")
    real = bundles.sync_folder

    def sync(folder: Path) -> None:
        if Path(folder) == layout.sealed(BundleKind.versions):
            raise OSError(errno.EIO, "I/O error")
        real(folder)

    with mock.patch.object(bundles, "sync_folder", sync):
        outcome = _sealed(seal.seal(layout))

    assert "storage.durability_unconfirmed" in _codes(outcome.findings)
    assert verify_versions(layout) == ()

    killed = _staged_project(tmp_path / "killed")
    _killed(killed, "after_publish", fail_versions_sync=True)
    _delete_state(killed)

    recovered = _sealed(seal.seal(killed))

    assert recovered.recovered == RecoveredSeal(version="v1", completed=list(_ALL))
    _assert_v1_complete(killed)


@pytest.mark.parametrize("pause_at", ["publish", "claim"])
def test_a_second_seal_while_a_live_seal_holds_the_lock_is_busy_changes_nothing_and_the_live_seal_finishes(
    tmp_path: Path, pause_at: str
) -> None:
    """Re-check rulings 1 to 3, as ADR-0026 recut them: the live seal, paused after its intent and before its
    commit point (`publish`) or after it (`claim`), holds the project lock, so a second seal gets `storage.busy`
    (the history's `version.seal_busy`) and recovers nothing."""
    layout = _staged_project(tmp_path / "project")
    folder = tmp_path / "markers"
    folder.mkdir()
    holder = subprocess.Popen(
        [
            sys.executable,
            str(SEAL_IN_PROCESS),
            json.dumps(
                {
                    "root": str(layout.root),
                    "folder": str(folder),
                    "name": "holder",
                    "rounds": 1,
                    "role": "holder",
                    "pause_at": pause_at,
                }
            ),
        ]
    )
    try:
        _wait(folder / "ready-holder-1", holder)
        (folder / "go-holder-1").touch()
        _wait(folder / "holding-1", holder)
        assert layout.seal_intent("job-1").is_file()  # the live seal's intent, which the second seal leaves
        before = _store(layout)
        with mock.patch("benchhand_core.storage.lock.LOCK_WAIT_SECONDS", 0.5):
            second = _refused(seal.seal(layout))
        assert _codes(second.findings) == ["storage.busy"]
        assert _store(layout) == before
        (folder / "release-1").touch()
        _wait(folder / "result-holder-1.json", holder)
    finally:
        holder.kill()
        holder.wait(timeout=10)

    assert json.loads((folder / "result-holder-1.json").read_text())["version"] == "v1"
    _assert_v1_complete(layout)


def _wait(marker: Path, child: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + KILL_WAIT_SECONDS
    while not marker.exists():
        assert child.poll() is None or marker.exists(), (
            f"the holder exited ({child.returncode}) before {marker.name}"
        )
        assert time.monotonic() < deadline, f"no {marker.name} within {KILL_WAIT_SECONDS} s"
        time.sleep(0.005)


def test_a_seal_killed_in_its_cleanup_is_finished_by_a_retry_with_no_new_build(tmp_path: Path) -> None:
    """FR-060: a kill in step 13, after the intent's removal, leaves a sealed build with its taken results; the retry
    finishes that cleanup instead of handing the results back and answering `version.no_staged_build`."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "during_cleanup")

    outcome = _sealed(seal.seal(layout))

    assert (outcome.version, outcome.recovered, outcome.staging_removed) == (
        "v1",
        RecoveredSeal(version="v1", completed=[RecoveryStep.staging_cleanup]),
        ("job-1",),
    )
    assert _codes(f for f in outcome.findings if f.code == "version.recovered") == ["version.recovered"]
    assert os.listdir(layout.staging) == []
    _assert_v1_complete(layout)


@contextlib.contextmanager
def _unreadable(path: Path) -> Iterator[None]:
    """`path` with no permission to read it, its bytes untouched; given back on leaving."""
    mode = path.stat().st_mode
    path.chmod(0)
    try:
        yield
    finally:
        path.chmod(mode)


_NOT_AS_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its permissions")


@_NOT_AS_ROOT
def test_an_unreadable_staged_result_file_refuses_the_retry_and_removes_nothing(tmp_path: Path) -> None:
    """FR-060, review of #598: a read that fails with EACCES is no confirmed absence, so the check isn't lost and
    its only staged copy isn't removed."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_publish")
    staged = layout.taken_results("job-1") / "checks/LMP-0002/result.json"
    before = _store(layout)

    with _unreadable(staged):
        refused = _refused(seal.seal(layout))

    path = ".benchhand/staging/job-1/results.taken/checks/LMP-0002/result.json"
    assert [(f.code, f.subject, f.path, f.message) for f in refused.findings] == [
        (
            "version.seal_incomplete",
            path,
            path,
            f"{path} couldn't be read (EACCES), so the interrupted seal can't be judged; nothing was changed.",
        )
    ]
    assert _store(layout) == before


@_NOT_AS_ROOT
def test_an_unreadable_build_json_refuses_the_retry_and_removes_nothing(tmp_path: Path) -> None:
    """FR-060, review of #598: an unpublished seal's build whose build.json can't be read isn't gone."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_intent")
    before = _store(layout)

    with _unreadable(layout.staged_build_manifest("job-1")):
        refused = _refused(seal.seal(layout))

    path = ".benchhand/staging/job-1/build.json"
    assert [(f.code, f.subject, f.message) for f in refused.findings] == [
        (
            "version.seal_incomplete",
            path,
            f"{path} couldn't be read (EACCES), so the interrupted seal can't be judged; nothing was changed.",
        )
    ]
    assert _store(layout) == before


def _project_path(layout: ProjectLayout, path: Path | str) -> str:
    return Path(path).relative_to(layout.root).as_posix()


def _called_from(name: str, module: str) -> bool:
    """Whether a frame on the stack runs the function `name` of the module file `module`."""
    frame = sys._getframe(1)
    while frame is not None:
        if frame.f_code.co_name == name and frame.f_code.co_filename.endswith(module):
            return True
        frame = frame.f_back
    return False


def test_an_eio_on_the_verification_read_of_a_staged_manifest_refuses_the_retry_and_removes_nothing(
    tmp_path: Path,
) -> None:
    """FR-060, delta review of #598: the staged manifest read whole, then an EIO on the verification's own read of
    it; the check is neither lost nor its only staged copy removed."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_publish")
    staged = layout.taken_results("job-1") / "checks/LMP-0002/manifest.json"
    before = _store(layout)
    real = os.open

    def failing(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(path) == staged and _called_from("_read_manifest", "storage/verify.py"):
            raise OSError(errno.EIO, "injected", str(path))
        return real(path, flags, *args, **kwargs)

    with mock.patch.object(os, "open", failing):
        refused = _refused(seal.seal(layout))

    path = _project_path(layout, staged)
    assert [(f.code, f.subject, f.message) for f in refused.findings] == [
        (
            "version.seal_incomplete",
            path,
            f"{path} couldn't be read (EIO), so the interrupted seal can't be judged; nothing was changed.",
        )
    ]
    assert _store(layout) == before


@_NOT_AS_ROOT
def test_a_committed_intent_whose_build_json_is_unreadable_refuses_the_retry_and_removes_nothing(
    tmp_path: Path,
) -> None:
    """FR-060, delta review of #598: the cleanup of a committed seal never removes a build it couldn't read."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_publish")
    before = _store(layout)

    with _unreadable(layout.staged_build_manifest("job-1")):
        refused = _refused(seal.seal(layout))

    path = ".benchhand/staging/job-1/build.json"
    assert [(f.code, f.subject) for f in refused.findings] == [("version.seal_incomplete", path)]
    assert "(EACCES)" in refused.findings[0].message
    assert _store(layout) == before


@_NOT_AS_ROOT
def test_an_unreadable_claim_after_a_kill_in_cleanup_refuses_the_retry_and_hands_nothing_back(
    tmp_path: Path,
) -> None:
    """FR-060, delta review of #598: a claim file that can't be read is no missing claim, so the sealed build's
    taken results aren't handed back as a dead seal's take."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "during_cleanup")
    (claim,) = layout.sealed(BundleKind.versions).glob("v1.*.claim.json")
    before = _store(layout)

    with _unreadable(claim):
        refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject) for f in refused.findings] == [
        ("version.seal_incomplete", _project_path(layout, claim))
    ]
    assert _store(layout) == before


def test_recovery_leaves_a_folder_and_a_temporary_name_that_no_seal_made(tmp_path: Path) -> None:
    """FR-060, delta review of #598: only `.seal-assembly-<16 hex>/` folders and `.seal.json.<16 hex>.tmp` files
    are a dead seal's debris; a folder that merely starts with the prefix, or a folder with a temporary's name, stays."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_intent")
    backup = layout.staging / ".seal-assembly-backup"
    (backup / "kept").mkdir(parents=True)
    named = layout.staging / "job-9" / ".seal.json.0123456789abcdef.tmp"  # a running job's folder
    (named / "kept").mkdir(parents=True)

    _sealed(seal.seal(layout))

    assert (backup / "kept").is_dir()
    assert (named / "kept").is_dir()


STALE = b"# an older managed file\n"


def _stale_managed_files(layout: ProjectLayout) -> None:
    """Both managed files with other bytes than their content, so a seal's step 12 restores them."""
    for name in (".gitignore", ".gitattributes"):
        (layout.machine / name).write_bytes(STALE)


def _managed(layout: ProjectLayout) -> dict[str, dict[str, bytes | None]]:
    return {
        "managed": {
            name: (path.read_bytes() if (path := layout.machine / name).is_file() else None)
            for name in (".gitignore", ".gitattributes")
        }
    }


def _post_plan_reads(layout: ProjectLayout) -> list[tuple[str, str, int]]:
    """The looks that steps 10 to 12 of a seal killed after its publish once made after recovery's first write, as
    the plan now makes them: whether its claim stands, the text file of each listed check, and the managed files."""
    digest = hashlib.sha256((layout.sealed_version("v1") / "manifest.json").read_bytes()).hexdigest()
    taken = ".benchhand/staging/job-1/results.taken/checks"
    return [
        ("stat", f".benchhand/sealed/versions/v1.{digest[:12]}.claim.json", 0),
        *(("read", f"{taken}/{subject}/result.json", 0) for subject in SUBJECTS),
        ("read", ".benchhand/.gitignore", 0),
        ("read", ".benchhand/.gitattributes", 0),
    ]


def _failing_at(real: Any, layout: ProjectLayout, key: tuple[str, str, int], fired: list[str]) -> Any:
    """`strict_read.strictly` with the `key[2]`-th look (from 0) of `key[1]`'s kind `key[0]`, its project path,
    failing with EIO, noted in `fired`."""
    seen: dict[tuple[str, str], int] = {}

    def failing(kind: str, path: Path, look: Any) -> Any:
        call = (kind, _project_path(layout, path))
        seen[call] = seen.get(call, -1) + 1
        if (*call, seen[call]) == key:
            fired.append(key[1])

            def eio() -> Any:
                raise OSError(errno.EIO, "injected", str(path))

            return real(kind, path, eio)
        return real(kind, path, look)

    return failing


@pytest.mark.parametrize(
    ("kill_at", "nested"),
    [("after_intent", False), ("after_publish", False), ("after_publish", True), ("during_cleanup", False)],
)
def test_an_eio_on_any_read_of_the_recovery_plan_refuses_the_retry_and_changes_no_byte(
    tmp_path: Path, kill_at: str, nested: bool
) -> None:
    """FR-060, lead rulings of fix rounds 2 and 3 on #598: recovery plans with strict reads and only then acts. Each
    look the plan makes, every occurrence of each, made to fail with EIO in turn, refuses the retry with
    `version.seal_incomplete` naming that path, and the sealed and staging trees are byte for byte what they were.
    With `nested`, a staged check holds a subfolder, so its entry lookup in the strict walk is among the looks."""
    from benchhand_core.storage import strict_read, verify  # noqa: PLC0415 - helpers of this design

    template = tmp_path / "template"
    layout = _staged_project(template, nested=nested)
    _stale_managed_files(layout)
    _killed(layout, kill_at)
    real = strict_read.strictly

    def patched(strictly: Any) -> contextlib.ExitStack:
        stack = contextlib.ExitStack()
        for module in (strict_read, recovery, verify):
            stack.enter_context(mock.patch.object(module, "strictly", strictly))
        return stack

    reads: list[tuple[str, str, int]] = []
    recorded = ProjectLayout(shutil.copytree(template, tmp_path / "recorded", symlinks=True))
    seen: dict[tuple[str, str], int] = {}

    def recording(kind: str, path: Path, look: Any) -> Any:
        call = (kind, _project_path(recorded, path))
        seen[call] = seen.get(call, -1) + 1
        reads.append((*call, seen[call]))
        return real(kind, path, look)

    with patched(recording):
        _sealed(seal.seal(recorded))
    if nested:
        assert ("stat", ".benchhand/staging/job-1/results.taken/checks/LMP-0002/evidence", 0) in reads
    if kill_at == "after_publish":
        assert set(_post_plan_reads(recorded)) <= set(reads)

    for index, key in enumerate(reads):
        copy = ProjectLayout(shutil.copytree(template, tmp_path / f"run-{index}", symlinks=True))
        before = _store(copy) | _managed(copy)
        fired: list[str] = []
        with patched(_failing_at(real, copy, key, fired)):
            outcome = seal.seal(copy)

        assert fired, key
        assert isinstance(outcome, SealRefused), (key, outcome)
        assert [(f.code, f.subject) for f in outcome.findings] == [("version.seal_incomplete", key[1])], key
        assert "(EIO)" in outcome.findings[0].message
        assert _store(copy) | _managed(copy) == before, key
        shutil.rmtree(copy.root)


class _EntryFailing:
    """An `os.DirEntry` whose `is_dir` fails with EIO when it is `failing`."""

    def __init__(self, entry: os.DirEntry[str], failing: Path) -> None:
        self._entry = entry
        self._failing = failing

    def __getattr__(self, name: str) -> Any:
        return getattr(self._entry, name)

    def is_dir(self, **kwargs: Any) -> bool:
        if Path(self._entry.path) == self._failing:
            raise OSError(errno.EIO, "injected", self._entry.path)
        return self._entry.is_dir(**kwargs)


class _ScandirFailing:
    """`os.scandir`'s iterator, a context manager too, whose entry `failing` fails to say whether it is a folder."""

    def __init__(self, entries: Any, failing: Path) -> None:
        self._entries = entries
        self._failing = failing

    def __iter__(self) -> Iterator[_EntryFailing]:
        return self

    def __next__(self) -> _EntryFailing:
        return _EntryFailing(next(self._entries), self._failing)

    def __enter__(self) -> _ScandirFailing:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self._entries.close()

    def close(self) -> None:
        self._entries.close()


def test_an_eio_classifying_a_staged_check_subfolder_refuses_the_retry_and_removes_nothing(
    tmp_path: Path,
) -> None:
    """FR-060, delta2 review of #598: an EIO telling what a staged check's subfolder is, below `strictly`, is never
    taken for an unlisted file; the check isn't lost and its only staged copy isn't removed. Both ways of asking fail:
    a `DirEntry.is_dir` and the strict walk's own `lstat`."""
    layout = _staged_project(tmp_path / "project", nested=True)
    _killed(layout, "after_publish")
    subfolder = layout.taken_results("job-1") / "checks/LMP-0002/evidence"
    before = _store(layout)
    real_scandir, real_lstat = os.scandir, os.lstat

    def lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(path) == subfolder and _called_from("walk_strict", "storage/strict_read.py"):
            raise OSError(errno.EIO, "injected", str(path))
        return real_lstat(path, *args, **kwargs)

    with (
        mock.patch.object(os, "scandir", lambda path=".": _ScandirFailing(real_scandir(path), subfolder)),
        mock.patch.object(os, "lstat", lstat),
    ):
        refused = _refused(seal.seal(layout))

    path = _project_path(layout, subfolder)
    assert [(f.code, f.subject) for f in refused.findings] == [("version.seal_incomplete", path)]
    assert "(EIO)" in refused.findings[0].message
    assert _store(layout) == before


def _watched(layout: ProjectLayout) -> tuple[Path, ...]:
    """What steps 10 to 12 write from: the version folder, the taken results and the managed files."""
    return (
        layout.sealed_version("v1"),
        layout.taken_results("job-1"),
        layout.machine / ".gitignore",
        layout.machine / ".gitattributes",
    )


@contextlib.contextmanager
def _rereads_failing(watched: tuple[Path, ...], fired: list[Path]) -> Iterator[list[bool]]:
    """While the switch it yields holds True, each open for reading of a regular file at or below one of `watched`
    fails with EIO, and is noted in `fired`. An open relative to a folder handle, as `shutil.rmtree` makes, is
    passed through: it removes, and reads nothing."""
    switch = [False]
    real = os.open

    def failing(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        target = Path(os.fsdecode(path))
        if (
            switch[0]
            and kwargs.get("dir_fd") is None
            and target.is_absolute()
            and not flags & (os.O_WRONLY | os.O_RDWR)
            and target.is_file()
            and any(target.is_relative_to(folder) for folder in watched)
        ):
            fired.append(target)
            raise OSError(errno.EIO, "injected", str(path))
        return real(path, flags, *args, **kwargs)

    with mock.patch.object(os, "open", failing):
        yield switch


def _switched_on(switch: list[bool], real: Any) -> Any:
    def run(*args: Any, **kwargs: Any) -> Any:
        switch[0] = True
        try:
            return real(*args, **kwargs)
        finally:
            switch[0] = False

    return run


def test_recovery_reads_nothing_after_its_plan_so_an_eio_on_any_reread_never_stops_it(tmp_path: Path) -> None:
    """bhn-mol-9jv.15, review of #598: recovery writes the claim from the version manifest its plan judged, the
    listed checks from the staged bytes its plan read and the managed files its plan found to differ. An EIO on any
    read of those files once recovery acts never fires, and the interrupted seal is completed. The plan's reads that
    decide the cleanup and the restore are reported before it acts, by the bytes that stood (FR-051)."""
    layout = _staged_project(tmp_path / "project")
    _stale_managed_files(layout)
    _killed(layout, "after_publish")
    build_json = hashlib.sha256((layout.staged_build("job-1") / "build.json").read_bytes()).hexdigest()
    fired: list[Path] = []
    reported: dict[str, str] = {}
    at_act: dict[str, str] = {}

    def act(*args: Any, **kwargs: Any) -> Any:
        at_act.update(reported)  # what recovery's plan had reported when it began to act
        return real_act(*args, **kwargs)

    real_act = recovery._act
    with _rereads_failing(_watched(layout), fired) as switch:
        with mock.patch.object(recovery, "_act", _switched_on(switch, act)):
            outcome = seal.seal(layout, reads=reported.update)

    assert fired == []
    assert {path: at_act[path] for path in at_act if path.startswith(".benchhand/")} == {
        ".benchhand/staging/job-1/build.json": build_json,
        ".benchhand/.gitignore": hashlib.sha256(STALE).hexdigest(),
        ".benchhand/.gitattributes": hashlib.sha256(STALE).hexdigest(),
    }
    assert _sealed(outcome).recovered == RecoveredSeal(version="v1", completed=list(_ALL))
    assert _sealed(outcome).managed_files_restored == (".benchhand/.gitignore", ".benchhand/.gitattributes")
    assert (layout.machine / ".gitignore").read_bytes() == render_gitignore(None)
    assert (layout.machine / ".gitattributes").read_bytes() == render_gitattributes(None)
    _assert_v1_complete(layout)


def test_the_seal_reads_nothing_it_writes_from_after_its_commit_point(tmp_path: Path) -> None:
    """bhn-mol-9jv.15: the seal's steps 10 to 12 write from the bytes it read before its commit point, so an EIO on
    any read of the version folder, the taken results or the managed files after it never fires, and the seal
    succeeds. The cleanup and collection of step 13 come after and may read."""
    layout = _staged_project(tmp_path / "project")
    _stale_managed_files(layout)
    fired: list[Path] = []

    with _rereads_failing(_watched(layout), fired) as switch:
        real_clean = seal.clean_staging

        def clean(*args: Any, **kwargs: Any) -> Any:
            switch[0] = False
            return real_clean(*args, **kwargs)

        with (
            mock.patch.object(seal, "_complete", _switched_on(switch, seal._complete)),
            mock.patch.object(seal, "clean_staging", clean),
        ):
            outcome = seal.seal(layout)

    assert fired == []
    assert (_sealed(outcome).version, _sealed(outcome).managed_files_restored) == (
        "v1",
        (".benchhand/.gitignore", ".benchhand/.gitattributes"),
    )
    _assert_v1_complete(layout)


@pytest.mark.parametrize("kill_at", ["after_removing", "during_removing"])
def test_a_seal_killed_after_its_cleanup_renamed_the_build_to_removing_is_recovered_by_the_next_seal(
    tmp_path: Path, kill_at: str
) -> None:
    """bhn-mol-9jv.15: a kill after step 13 renamed the sealed build to `.removing-<job-id>/`, before or during its
    removal, leaves v1 complete, and the next seal's recovery removes what is left, so staging holds nothing of it
    and the bytes staging retains are known again."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, kill_at)
    assert os.listdir(layout.staging) == [".removing-job-1"]
    assert verify_versions(layout) == ()  # v1 stands with its claim and every carried check
    _build(layout, "job-2", minute=2)

    outcome = _sealed(seal.seal(layout))

    assert (outcome.version, outcome.recovered, outcome.staging_removed, outcome.staging_retained_bytes) == (
        "v2",
        None,
        ("job-2",),
        0,
    )
    assert os.listdir(layout.staging) == []
    _assert_v1_complete(layout)


def test_a_planned_cleanup_lists_no_staged_build_so_a_failing_listing_never_skips_it(tmp_path: Path) -> None:
    """Review of #598 (P2): the cleanup that recovery planned reads nothing of staging to count retained bytes, so a
    listing that would fail with EIO neither runs nor stops the removal."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_publish")
    listing = mock.Mock(side_effect=OSError(errno.EIO, "I/O error"))

    with mock.patch.object(cleanup, "staged_builds_in_order", listing):
        outcome = _sealed(seal.seal(layout))

    assert listing.call_count == 0
    assert (outcome.recovered, outcome.staging_removed) == (
        RecoveredSeal(version="v1", completed=list(_ALL)),
        ("job-1",),
    )
    assert "storage.cleanup_failed" not in _codes(outcome.findings)
    assert os.listdir(layout.staging) == []


def test_an_eio_on_a_version_manifest_in_the_label_preflight_refuses_the_seal_naming_it_and_changes_nothing(
    tmp_path: Path,
) -> None:
    """bhn-mol-9jv.15: the seal's label-collision preflight reads strictly, so a version manifest it can't read is
    neither passed over nor reported as a collision: the seal is refused, naming the path and the errno."""
    layout = _staged_project(tmp_path / "project")
    _sealed(seal.seal(layout))
    _build(layout, "job-2", minute=2)
    manifest = layout.sealed_version("v1") / "manifest.json"
    before = _store(layout)
    real = os.open

    def failing(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(os.fsdecode(path)) == manifest:
            raise OSError(errno.EIO, "injected", str(path))
        return real(path, flags, *args, **kwargs)

    with mock.patch.object(os, "open", failing):
        refused = _refused(seal.seal(layout))

    path = ".benchhand/sealed/versions/v1/manifest.json"
    assert [(f.code, f.subject, f.path, f.message) for f in refused.findings] == [
        (
            "version.seal_incomplete",
            path,
            path,
            f"{path} couldn't be read (EIO), so the version labels can't be judged; nothing was changed.",
        )
    ]
    assert _store(layout) == before


def test_an_eio_capturing_a_verified_staged_check_refuses_the_seal_and_a_retry_carries_it(
    tmp_path: Path,
) -> None:
    """bhn-mol-9jv.15, lead ruling of fix round 1 on #651 (P1): the seal verifies a staged check, then reads its
    `result.json` again to capture the bytes it publishes. An EIO on that second open confirms no mismatch, so the
    check isn't dropped as `manifest_unverified`: the seal refuses before its commit point, naming the path and the
    errno, staging is byte for byte what it was, and a retry with no fault carries the check."""
    layout = _staged_project(tmp_path / "project")
    taken = layout.taken_results("job-1") / "checks/LMP-0002/result.json"
    before = _store(layout)
    real = os.open
    opens: list[Path] = []

    def failing(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(os.fsdecode(path)) == taken and kwargs.get("dir_fd") is None:
            opens.append(taken)
            if len(opens) == 2:
                raise OSError(errno.EIO, "injected", str(path))
        return real(path, flags, *args, **kwargs)

    with mock.patch.object(os, "open", failing):
        refused = _refused(seal.seal(layout))

    path = _project_path(layout, taken)
    assert [(f.code, f.subject, f.message) for f in refused.findings] == [
        (
            "version.seal_incomplete",
            path,
            f"{path} couldn't be read (EIO), so the staged results of build job-1 can't be judged; nothing was "
            "changed.",
        )
    ]
    assert _version_folders_without_manifest(layout) == []
    assert not layout.sealed_version("v1").exists()
    assert _store(layout) == before

    outcome = _sealed(seal.seal(layout))
    assert ([entry.subject for entry in outcome.carried], outcome.not_carried) == (list(SUBJECTS), ())
    _assert_v1_complete(layout)


def test_an_eio_removing_a_cut_short_removal_is_a_cleanup_warning_and_the_next_build_is_sealed(
    tmp_path: Path,
) -> None:
    """FR-060, lead ruling of fix round 1 on #651 (P2): nothing reads a `.removing-<job-id>/` folder, so an EIO
    removing it in recovery is the warning `storage.cleanup_failed`, naming it; the folder stays for a later seal,
    and recovery and the seal of the next build go on. A later seal with no fault removes it."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_removing")
    removing = layout.staging / ".removing-job-1"
    _build(layout, "job-2", minute=2)
    real = shutil.rmtree

    def failing(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path) == removing:
            raise OSError(errno.EIO, "injected", str(path))
        real(path, *args, **kwargs)

    with mock.patch.object(shutil, "rmtree", failing):
        outcome = _sealed(seal.seal(layout))

    shown = ".benchhand/staging/.removing-job-1"
    assert (outcome.version, outcome.staging_removed) == ("v2", ("job-2",))
    assert _finding(outcome, "storage.cleanup_failed") == [
        (
            "staging",
            shown,
            f"{shown}, left by a seal that stopped, couldn't be removed (EIO); it stays in staging.",
        )
    ]
    assert os.listdir(layout.staging) == [".removing-job-1"]
    _assert_v1_complete(layout)

    _build(layout, "job-3", minute=3)
    assert "storage.cleanup_failed" not in _codes(_sealed(seal.seal(layout)).findings)
    assert os.listdir(layout.staging) == []


def test_a_retry_with_no_new_build_after_a_kill_in_the_removal_answers_no_staged_build(
    tmp_path: Path,
) -> None:
    """bhn-mol-9jv.15, known gap pinned by the lead ruling of fix round 1 on #651: a kill after step 13 renamed the
    sealed build to `.removing-<job-id>/` leaves v1 complete; a retry with no new build removes what is left, and
    answers `version.no_staged_build` today, not v1's seal. The answer isn't inferred from the newest label."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_removing")

    refused = _refused(seal.seal(layout))

    assert _codes(refused.findings) == ["version.no_staged_build"]
    assert os.listdir(layout.staging) == []
    _assert_v1_complete(layout)


def test_a_retry_with_no_new_build_that_cannot_remove_a_cut_short_removal_keeps_its_cleanup_warning(
    tmp_path: Path,
) -> None:
    """FR-060, bhn-8w8sq: recovery keeps a `.removing-<job-id>/` folder it can't remove and warns
    `storage.cleanup_failed`; a retry with no new build still answers `version.no_staged_build`, and the warning
    naming the folder comes with that refusal instead of being lost."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_removing")
    removing = layout.staging / ".removing-job-1"
    real = shutil.rmtree

    def failing(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path) == removing:
            raise OSError(errno.EIO, "injected", str(path))
        real(path, *args, **kwargs)

    with mock.patch.object(shutil, "rmtree", failing):
        refused = _refused(seal.seal(layout))

    shown = ".benchhand/staging/.removing-job-1"
    assert _codes(refused.findings) == ["version.no_staged_build", "storage.cleanup_failed"]
    assert [(f.severity.value, f.subject, f.path, f.message) for f in refused.findings[1:]] == [
        (
            "warning",
            "staging",
            shown,
            f"{shown}, left by a seal that stopped, couldn't be removed (EIO); it stays in staging.",
        )
    ]
    assert os.listdir(layout.staging) == [".removing-job-1"]
    _assert_v1_complete(layout)


def test_recovery_refuses_a_managed_file_linked_outside_the_project_before_it_reads_or_writes(
    tmp_path: Path,
) -> None:
    """FR-063, lead ruling of fix round 1 on #651 (P2): recovery's plan runs the managed files' containment check
    before it reads them, so a `.gitattributes` linked to a shared file outside the project is never followed. The
    retry refuses with `storage.path_refused` before it writes the claim or a carried check, and nothing changes."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_publish")
    shared = tmp_path / "shared.gitattributes"
    shared.write_bytes(STALE)
    link = layout.machine / ".gitattributes"
    link.unlink(missing_ok=True)
    link.symlink_to(shared)
    before = _store(layout) | _managed(layout)
    real = os.open
    followed: list[Path] = []

    def watching(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(os.fsdecode(path)) in (link, shared):
            followed.append(Path(os.fsdecode(path)))
        return real(path, flags, *args, **kwargs)

    with mock.patch.object(os, "open", watching):
        refused = _refused(seal.seal(layout))

    assert [(f.code, f.path) for f in refused.findings] == [("storage.path_refused", ".benchhand")]
    assert followed == []
    assert _store(layout) | _managed(layout) == before
    assert (link.is_symlink(), shared.read_bytes()) == (True, STALE)


def test_recovery_hands_back_the_results_its_plan_found_so_an_eio_on_a_later_look_never_stops_it(
    tmp_path: Path,
) -> None:
    """bhn-mol-9jv.15, review of #651 (P2): whether an abandoned seal's `results.taken/` goes back to `results/` is
    the plan's decision, so a look at either name that fails with EIO once recovery acts never skips the hand-back,
    and the build is sealed with its checks."""
    layout = _staged_project(tmp_path / "project")
    _killed(layout, "after_intent")
    looked = {layout.taken_results("job-1"), layout.staged_build("job-1") / "results"}
    switch = [False]
    fired: list[Path] = []
    real_stat, real_lstat = os.stat, os.lstat

    def failing(real: Any) -> Any:
        def look(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
            if switch[0] and kwargs.get("dir_fd") is None and Path(os.fsdecode(path)) in looked:
                fired.append(Path(os.fsdecode(path)))
                raise OSError(errno.EIO, "injected", str(path))
            return real(path, *args, **kwargs)

        return look

    with (
        mock.patch.object(os, "stat", failing(real_stat)),
        mock.patch.object(os, "lstat", failing(real_lstat)),
        mock.patch.object(recovery, "_act", _switched_on(switch, recovery._act)),
    ):
        outcome = _sealed(seal.seal(layout))

    assert fired == []
    assert ([entry.subject for entry in outcome.carried], outcome.not_carried) == (list(SUBJECTS), ())
    _assert_v1_complete(layout)


def _claims(layout: ProjectLayout) -> list[str]:
    return sorted(path.name for path in layout.sealed(BundleKind.versions).glob("*.claim.json"))


class _Stopped(BaseException):
    """A seal stopped in this process at a boundary after its commit point."""


def _stopped_after_first(real: Any) -> Any:
    def publish(*args: Any, **kwargs: Any) -> Any:
        real(*args, **kwargs)
        raise _Stopped

    return publish


def _stopped_after_intent_removed(layout: ProjectLayout) -> Any:
    real = cleanup.sync_folder

    def sync(folder: Path) -> None:
        real(folder)
        if Path(folder).parent == layout.staging and not (Path(folder) / "seal.json").exists():
            raise _Stopped

    return sync


def _stopped(layout: ProjectLayout, kill_at: str) -> None:
    """Seal in this process, stopped by `_Stopped` at `kill_at`, a boundary after the commit point that `_killed`
    names: `after_publish`, `during_carried:1` or `during_cleanup`. Nothing after the commit point handles a
    `BaseException` by writing, so the stop leaves what the kill there leaves; the boundary tests kill real
    processes."""
    hooks = {
        "after_publish": (seal, "write_label_claim", mock.Mock(side_effect=_Stopped)),
        "during_carried:1": (carry, "publish_bundle", _stopped_after_first(carry.publish_bundle)),
        "during_cleanup": (cleanup, "sync_folder", _stopped_after_intent_removed(layout)),
    }
    module, name, hook = hooks[kill_at]
    with mock.patch.object(module, name, hook), pytest.raises(_Stopped):
        seal.seal(layout)


class _StoppedProjects:
    """Projects with a seal stopped at a boundary of `_stopped`, each built on first use and kept for the module, from
    copies of one staged project. Their durability syncs are skipped: these tests race a replacement against the
    recovery reads, and the boundary tests with real killed processes keep the real syncs."""

    def __init__(self, base: Path) -> None:
        self._base = base
        self._staged: Path | None = None
        self._prepared: dict[str, Path] = {}

    def __getitem__(self, kill_at: str) -> Path:
        if kill_at not in self._prepared:
            with mock.patch.object(atomic, "_sync", _no_sync):
                if self._staged is None:
                    self._staged = _staged_project(self._base / "staged").root
                layout = _copied({"staged": self._staged}, "staged", self._base / kill_at.replace(":", "-"))
                _stopped(layout, kill_at)
            self._prepared[kill_at] = layout.root
        return self._prepared[kill_at]


def _no_sync(fd: int) -> None:
    """Stands for `atomic._sync`, which every durability sync of the storage layer goes through."""


@pytest.fixture(scope="module")
def stopped(tmp_path_factory: pytest.TempPathFactory) -> _StoppedProjects:
    """Guards the contract that no credit goes to a bundle replaced between recovery's reads, which a PR touching
    recovery must catch."""
    return _StoppedProjects(tmp_path_factory.mktemp("stopped"))


@pytest.fixture
def unsynced(monkeypatch: pytest.MonkeyPatch) -> None:
    """The durability syncs skipped for one race test's seal."""
    monkeypatch.setattr(atomic, "_sync", _no_sync)


def _copied(stopped: Mapping[str, Path] | _StoppedProjects, kill_at: str, folder: Path) -> ProjectLayout:
    """A copy at `folder` of the project `stopped` prepared at `kill_at`, for one test to seal."""
    shutil.copytree(stopped[kill_at], folder, symlinks=True)
    return ProjectLayout(folder.resolve())


def _replaced_between_reads(monkeypatch: pytest.MonkeyPatch, layout: ProjectLayout, bundle: str) -> list[str]:
    """Replace the bundle at `bundle` with a coherent other one, its manifest rewritten with the same entries, after
    recovery read its manifest and before the strict verification reads it again. The replacements made."""
    real = recovery.verify_bundle_strict
    replaced: list[str] = []

    def verify(_layout: ProjectLayout, path: str, *args: Any) -> Any:
        if path == bundle and not replaced:
            manifest = layout.root / bundle / "manifest.json"
            manifest.chmod(0o644)
            manifest.write_text(json.dumps(json.loads(manifest.read_bytes()), indent=1), encoding="utf-8")
            replaced.append(path)
        return real(_layout, path, *args)

    monkeypatch.setattr(recovery, "verify_bundle_strict", verify)
    return replaced


@pytest.mark.usefixtures("unsynced")
def test_a_version_replaced_between_the_recovery_reads_refuses_the_seal_and_credits_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stopped: _StoppedProjects
) -> None:
    """bhn-r6qay: a committed intent's version replaced after recovery checked its digest is never completed."""
    layout = _copied(stopped, "after_publish", tmp_path / "project")
    replaced = _replaced_between_reads(monkeypatch, layout, ".benchhand/sealed/versions/v1")
    staging = _tree(layout.staging)

    refused = _refused(seal.seal(layout))

    assert replaced == [".benchhand/sealed/versions/v1"]
    assert [(f.code, f.path) for f in refused.findings] == [
        ("version.file_changed", ".benchhand/sealed/versions/v1/manifest.json")
    ]
    assert _claims(layout) == []
    assert _check_folders(layout, "v1") == []
    assert _tree(layout.staging) == staging


@pytest.mark.usefixtures("unsynced")
def test_an_unclaimed_version_replaced_between_the_recovery_reads_gets_no_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stopped: _StoppedProjects
) -> None:
    """bhn-r6qay: a version folder that no claim or intent names gets no claim from a manifest it no longer holds."""
    layout = _copied(stopped, "after_publish", tmp_path / "project")
    shutil.rmtree(layout.staging)
    replaced = _replaced_between_reads(monkeypatch, layout, ".benchhand/sealed/versions/v1")

    outcome = seal.seal(layout)

    assert replaced == [".benchhand/sealed/versions/v1"]
    assert _codes(outcome.findings) == ["version.no_staged_build"]
    assert _claims(layout) == []


@pytest.mark.usefixtures("unsynced")
def test_a_version_replaced_between_the_recovery_reads_after_a_kill_in_cleanup_is_not_resumed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stopped: _StoppedProjects
) -> None:
    """bhn-r6qay: a cleanup killed after the intent's removal isn't finished for a version replaced meanwhile."""
    layout = _copied(stopped, "during_cleanup", tmp_path / "project")
    replaced = _replaced_between_reads(monkeypatch, layout, ".benchhand/sealed/versions/v1")

    outcome = seal.seal(layout)

    assert replaced == [".benchhand/sealed/versions/v1"]
    assert "version.recovered" not in _codes(outcome.findings)
    assert layout.staged_build_manifest("job-1").is_file()


@pytest.mark.usefixtures("unsynced")
def test_a_staged_check_replaced_between_the_recovery_reads_is_carry_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stopped: _StoppedProjects
) -> None:
    """bhn-r6qay: a staged result replaced after recovery checked its listed sha256 is never carried."""
    layout = _copied(stopped, "after_publish", tmp_path / "project")
    staged = ".benchhand/staging/job-1/results.taken/checks/LMP-0002"
    replaced = _replaced_between_reads(monkeypatch, layout, staged)

    outcome = _sealed(seal.seal(layout))

    assert replaced == [staged]
    assert [path for _, path, _ in _finding(outcome, "version.carry_lost")] == [
        ".benchhand/sealed/checks/v1/LMP-0002"
    ]
    assert _check_folders(layout, "v1") == ["LMP-0001", "LMP-0003"]


@pytest.mark.usefixtures("unsynced")
def test_a_landed_check_replaced_between_the_recovery_reads_is_check_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stopped: _StoppedProjects
) -> None:
    """bhn-r6qay: a carried check at its target replaced after recovery compared its manifest isn't accepted."""
    layout = _copied(stopped, "during_carried:1", tmp_path / "project")
    landed = ".benchhand/sealed/checks/v1/LMP-0001"
    replaced = _replaced_between_reads(monkeypatch, layout, landed)
    staging = _tree(layout.staging)

    refused = _refused(seal.seal(layout))

    assert replaced == [landed]
    assert [(f.code, f.path) for f in refused.findings] == [("version.check_conflict", landed)]
    assert _check_folders(layout, "v1") == ["LMP-0001"]
    assert _tree(layout.staging) == staging
