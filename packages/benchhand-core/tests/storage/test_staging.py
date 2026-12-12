# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The staged-build writer (spec 003, FR-022, FR-054): the folder `staging/<job-id>/` with `build/`, binaries linked
from the object store, `build.json` written last as the complete mark, its build digest, and the project lock and
the stop on a folder that is gone that stand in for the removed run leases (ADR-0026)."""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from benchhand_contracts.models.record.bundle_manifest_schema import VersionPart
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.storage import atomic, lock, staging
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock, StorageBusyError
from benchhand_core.storage.staging import (
    BuildWriter,
    StagingError,
    build_digest,
    completed_builds,
    is_complete,
)

FIXED = datetime(2026, 11, 28, 9, 45, tzinfo=UTC)
INPUT = hashlib.sha256(b"product: lamp").hexdigest()
STL = b"solid arm\nendsolid arm\n"
STL_SHA = hashlib.sha256(STL).hexdigest()
REPORT = b'{"mass_g": 41}'
REPORT_SHA = hashlib.sha256(REPORT).hexdigest()
FIXED_DIGEST = (
    "281c87c95d9e37b5118846679e0390b39e856c38f576a8fd15d9e1f5130087fe"  # sha256 of the sorted, compact JSON
)


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    return ProjectLayout(tmp_path.resolve())


def put_object(layout: ProjectLayout, data: bytes) -> str:
    """Put `data` in the object store by hand, as bhn-5852's `put` will."""
    sha256 = hashlib.sha256(data).hexdigest()
    path = layout.object_file(sha256)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return sha256


def finished(layout: ProjectLayout, job_id: str = "job-1") -> BuildWriter:
    """A build with one text output and one linked binary, started and not completed."""
    sha256 = put_object(layout, STL)
    writer = BuildWriter.start(layout, job_id)
    writer.write_output("metrics/report.json", REPORT)
    writer.link_binary(sha256, "arm.stl")
    return writer


def complete(writer: BuildWriter) -> str:
    return writer.complete(
        {"product.yaml": INPUT}, {"arm": VersionPart(outputs=["arm.stl"])}, completed_at=FIXED
    )


def listing(folder: Path) -> list[str]:
    return sorted(entry.name for entry in folder.iterdir())


def test_a_staged_build_holds_build_and_build_json_and_is_named_by_its_job_id(layout: ProjectLayout) -> None:
    writer = finished(layout, "job-1")
    complete(writer)

    folder = layout.staging / "job-1"
    assert listing(layout.staging) == ["job-1"]
    assert listing(folder) == ["build", "build.json", "results"]
    assert listing(folder / "build") == ["arm.stl", "metrics"]
    manifest = json.loads((folder / "build.json").read_bytes())
    assert manifest == {
        "job_id": "job-1",
        "completed_at": "2026-11-28T09:45:00Z",
        "inputs": {"product.yaml": INPUT},
        "outputs": {"arm.stl": STL_SHA, "metrics/report.json": REPORT_SHA},
        "binaries": ["arm.stl"],
        "parts": {"arm": {"outputs": ["arm.stl"]}},
    }
    assert (folder / "results").is_dir()


def test_a_folder_without_build_json_is_incomplete(layout: ProjectLayout) -> None:
    writer = finished(layout, "job-1")

    assert (layout.staging / "job-1" / "build").is_dir()
    assert not layout.staged_build_manifest("job-1").exists()
    assert not is_complete(layout, "job-1")
    assert completed_builds(layout) == []

    complete(writer)

    assert is_complete(layout, "job-1")
    assert [build.job_id for build in completed_builds(layout)] == ["job-1"]


def test_build_json_is_written_after_results_and_last(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = finished(layout)
    seen: list[list[str]] = []
    real = staging.write_atomic

    def spy(path: Path, data: bytes) -> None:
        seen.append(listing(path.parent))
        real(path, data)

    monkeypatch.setattr(staging, "write_atomic", spy)
    complete(writer)

    assert seen == [["build", "results"]]


def test_the_build_digest_is_the_middleware_digest_of_build_json(layout: ProjectLayout) -> None:
    digest = complete(finished(layout))

    document = json.loads(layout.staged_build_manifest("job-1").read_bytes())
    assert digest == canonical_sha256(document)
    assert build_digest(layout, "job-1") == digest
    assert [build.digest for build in completed_builds(layout)] == [digest]
    assert digest == FIXED_DIGEST


def test_rfc8785_is_imported_only_by_the_digest_module() -> None:
    source = Path(staging.__file__).parents[1]
    importers = sorted(
        path.relative_to(source).as_posix()
        for path in source.rglob("*.py")
        if re.search(r"^\s*(import rfc8785|from rfc8785)", path.read_text(), re.MULTILINE)
    )
    assert importers == ["middleware/digest.py"]


def test_binaries_in_build_are_hard_links_to_store_objects(layout: ProjectLayout) -> None:
    finished(layout)

    linked = layout.staging / "job-1" / "build" / "arm.stl"
    stored = layout.object_file(STL_SHA)
    assert os.path.samefile(linked, stored)
    assert stored.stat().st_nlink == 2
    assert linked.read_bytes() == STL


def test_where_the_file_system_cannot_link_the_binary_is_a_verified_copy(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    sha256 = put_object(layout, STL)

    def no_link(source: Path, destination: Path) -> None:
        raise OSError(errno.EXDEV, "cross-device link")

    monkeypatch.setattr(os, "link", no_link)
    writer = BuildWriter.start(layout, "job-1")
    writer.link_binary(sha256, "arm.stl")

    copy = layout.staging / "job-1" / "build" / "arm.stl"
    assert copy.read_bytes() == STL
    assert not os.path.samefile(copy, layout.object_file(sha256))
    assert listing(copy.parent) == ["arm.stl"]


def test_a_copy_whose_bytes_differ_from_the_object_is_refused(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    sha256 = put_object(layout, STL)
    monkeypatch.setattr(
        os, "link", lambda *_: (_ for _ in ()).throw(OSError(errno.EXDEV, "cross-device link"))
    )
    monkeypatch.setattr(staging.shutil, "copyfile", lambda _source, target: Path(target).write_bytes(b"torn"))
    writer = BuildWriter.start(layout, "job-1")

    with pytest.raises(StagingError) as caught:
        writer.link_binary(sha256, "arm.stl")

    assert caught.value.code == "storage.object_unusable"
    assert listing(layout.staging / "job-1" / "build") == []


def test_an_object_missing_from_the_store_is_refused(layout: ProjectLayout) -> None:
    writer = BuildWriter.start(layout, "job-1")

    with pytest.raises(StagingError) as caught:
        writer.link_binary(STL_SHA, "arm.stl")

    assert caught.value.code == "storage.object_unusable"


def test_an_output_outside_build_is_refused(layout: ProjectLayout) -> None:
    writer = BuildWriter.start(layout, "job-1")

    with pytest.raises(StagingError) as caught:
        writer.write_output("../escape.txt", b"x")

    assert caught.value.code == "storage.path_refused"
    assert listing(layout.staging / "job-1") == ["build"]


def test_only_names_that_match_a_job_id_are_judged(layout: ProjectLayout) -> None:
    complete(finished(layout, "job-1"))
    # What a seal assembles, and what spec 004's start is removing, each holding a build.json, are no builds.
    for name in (".seal-4242-start-77", ".removing-job-2", "not a job id"):
        folder = layout.staging / name
        folder.mkdir()
        (folder / "build.json").write_bytes((layout.staging / "job-1" / "build.json").read_bytes())
    (layout.staging / "stray-file").write_text("x")

    assert [build.job_id for build in completed_builds(layout)] == ["job-1"]


def test_a_build_json_of_another_job_or_a_torn_one_is_not_a_completed_build(layout: ProjectLayout) -> None:
    complete(finished(layout, "job-1"))
    other = layout.staging / "job-2"
    other.mkdir()
    (other / "build.json").write_bytes((layout.staging / "job-1" / "build.json").read_bytes())
    torn = layout.staging / "job-3"
    torn.mkdir()
    (torn / "build.json").write_bytes(b'{"job_id": "job-3", "comp')

    assert [build.job_id for build in completed_builds(layout)] == ["job-1"]


def test_a_leftover_incomplete_folder_blocks_neither_the_listing_nor_the_next_build(
    layout: ProjectLayout,
) -> None:
    leftover = BuildWriter.start(layout, "job-old")
    leftover.write_output("half.txt", b"half")

    complete(finished(layout, "job-new"))

    assert listing(layout.staging) == ["job-new", "job-old"]
    assert [build.job_id for build in completed_builds(layout)] == ["job-new"]


def test_a_completed_staged_build_stays(layout: ProjectLayout) -> None:
    complete(finished(layout, "job-1"))
    BuildWriter.start(layout, "job-2")

    assert [build.job_id for build in completed_builds(layout)] == ["job-1"]
    assert (layout.staging / "job-1" / "build" / "arm.stl").read_bytes() == STL


def test_a_second_start_under_the_same_job_id_is_refused_and_changes_nothing(layout: ProjectLayout) -> None:
    complete(finished(layout, "job-1"))
    before = (layout.staging / "job-1" / "build.json").read_bytes()

    with pytest.raises(StagingError) as caught:
        BuildWriter.start(layout, "job-1")

    assert caught.value.code == "staging.build_exists"
    assert (layout.staging / "job-1" / "build.json").read_bytes() == before


@pytest.mark.parametrize("job_id", [".seal-1-x", ".removing-job-1", "../x", "a/b", ""])
def test_a_job_id_that_is_not_a_job_id_starts_no_build(layout: ProjectLayout, job_id: str) -> None:
    with pytest.raises(ValueError, match="job id"):
        BuildWriter.start(layout, job_id)

    assert not layout.staging.exists()


def test_a_part_that_lists_a_missing_output_is_refused_and_writes_no_build_json(
    layout: ProjectLayout,
) -> None:
    writer = finished(layout)

    with pytest.raises(ValueError, match="nope.stl"):
        writer.complete({}, {"arm": VersionPart(outputs=["nope.stl"])})

    assert not layout.staged_build_manifest("job-1").exists()


def test_the_publication_takes_the_project_lock_and_a_busy_lock_writes_no_build_json(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = finished(layout)
    monkeypatch.setattr(lock, "LOCK_WAIT_SECONDS", 0.2)
    with ProjectLock.hold(layout.root):
        pass  # creates .benchhand/lock
    fd = os.open(layout.lock, os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        with pytest.raises(StorageBusyError):
            complete(writer)
    finally:
        os.close(fd)

    assert not layout.staged_build_manifest("job-1").exists()
    assert not (layout.staging / "job-1" / "results").exists()
    complete(writer)  # the lock is free again
    assert is_complete(layout, "job-1")


def test_a_held_project_lock_is_passed_down_and_never_taken_twice(layout: ProjectLayout) -> None:
    writer = finished(layout)

    with ProjectLock.hold(layout.root) as held:
        complete_with = writer.complete({"product.yaml": INPUT}, completed_at=FIXED, lock=held)

    assert complete_with == build_digest(layout, "job-1")


def test_a_folder_renamed_by_spec_004s_start_fails_each_step_with_build_gone_and_is_not_recreated(
    layout: ProjectLayout,
) -> None:
    sha256 = put_object(layout, STL)
    writer = BuildWriter.start(layout, "job-1")
    writer.write_output("early.txt", b"before the removal")
    with ProjectLock.hold(layout.root):  # spec 004's start, removing the build's folder by a rename
        (layout.staging / "job-1").rename(layout.removing_build("job-1"))

    for step in (
        lambda: writer.write_output("late.txt", b"x"),
        lambda: writer.link_binary(sha256, "arm.stl"),
        lambda: writer.complete({"product.yaml": INPUT}, completed_at=FIXED),
    ):
        with pytest.raises(StagingError) as caught:
            step()
        assert caught.value.code == "staging.build_gone"
        assert caught.value.finding().code == "staging.build_gone"

    assert listing(layout.staging) == [".removing-job-1"]
    assert listing(layout.removing_build("job-1")) == ["build"]
    assert listing(layout.removing_build("job-1") / "build") == ["early.txt"]
    assert completed_builds(layout) == []


def test_a_folder_removed_while_the_build_was_hashing_is_found_gone_under_the_lock(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = finished(layout)
    hashed = writer._hash_outputs

    def hash_then_remove() -> dict[str, str]:
        outputs = hashed()
        (layout.staging / "job-1").rename(layout.removing_build("job-1"))
        return outputs

    monkeypatch.setattr(writer, "_hash_outputs", hash_then_remove)

    with pytest.raises(StagingError) as caught:
        complete(writer)

    assert caught.value.code == "staging.build_gone"
    assert listing(layout.staging) == [".removing-job-1"]
    assert not (layout.removing_build("job-1") / "build.json").exists()
    assert not (layout.removing_build("job-1") / "results").exists()


def test_a_removing_folder_is_never_a_build_and_leaves_the_next_build_unblocked(
    layout: ProjectLayout,
) -> None:
    complete(finished(layout, "job-1"))
    (layout.staging / "job-1").rename(layout.removing_build("job-1"))

    assert completed_builds(layout) == []
    complete(finished(layout, "job-1"))  # the job id is free again
    assert [build.job_id for build in completed_builds(layout)] == ["job-1"]


def test_a_full_disk_gives_disk_full_and_no_build_json(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = finished(layout)

    def full(_fd: int, _data: bytes) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(atomic, "_write_all", full)
    with pytest.raises(StagingError) as caught:
        complete(writer)

    assert caught.value.code == "storage.disk_full"
    assert caught.value.finding().code == "storage.disk_full"
    assert listing(layout.staging / "job-1") == ["build", "results"]  # no build.json, no temporary file
    assert not is_complete(layout, "job-1")
