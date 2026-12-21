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
import selectors
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind, VersionPart
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.storage import atomic, lock, staged_results, staging
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock, StorageBusyError
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.staged_results import write_staged_result
from benchhand_core.storage.staging import (
    BuildWriter,
    StagingError,
    build_digest,
    completed_builds,
    hand_back,
    is_complete,
    latest_staged_build,
    staged_builds_in_order,
    take_results,
)

FIXED = datetime(2026, 11, 28, 9, 45, tzinfo=UTC)
INPUT = hashlib.sha256(b"product: lamp").hexdigest()
STL = b"solid arm\nendsolid arm\n"
STL_SHA = hashlib.sha256(STL).hexdigest()
REPORT = b'{"mass_g": 41}'
REPORT_SHA = hashlib.sha256(REPORT).hexdigest()
FIXED_DIGEST = (
    "d912d8e868539f86ccd71a0762fb9d41b05dbdbd78bc896d89b2b0191b6807e2"  # sha256 of the sorted, compact JSON
)


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    (tmp_path / "design").mkdir()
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
        "output_bytes": 37,
    }
    assert (folder / "results").is_dir()


def test_build_json_records_the_sum_of_the_output_sizes_so_a_seal_knows_them(layout: ProjectLayout) -> None:
    """FR-064: the build writes the bytes of its outputs into `build.json`, the 23-byte STL linked from the object
    store and the 14-byte report alike, and a reader of the completed build gets them back."""
    complete(finished(layout, "job-1"))

    (build,) = completed_builds(layout)
    assert json.loads(layout.staged_build_manifest("job-1").read_bytes())["output_bytes"] == 37
    assert build.manifest.output_bytes == 37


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


@pytest.mark.parametrize(
    "key",
    [
        "/etc/product.yaml",
        "../product.yaml",
        "parts/../product.yaml",
        "./product.yaml",
        "parts//part.yaml",
        "parts\\part.yaml",
        "parts/",
        "",
    ],
)
def test_an_input_key_that_is_not_a_relative_path_below_design_is_refused(
    layout: ProjectLayout, key: str
) -> None:
    """P1 (delta3): each input key names a record file by its normalized POSIX path below `design/`; an absolute
    one, one with a `.`, `..` or empty segment and one with a backslash are refused, with no `build.json`."""
    writer = finished(layout)

    with pytest.raises(StagingError) as caught:
        writer.complete({"product.yaml": INPUT, key: INPUT}, completed_at=FIXED)

    assert caught.value.code == "storage.path_refused"
    assert "build.json" not in listing(layout.staging / "job-1")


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


@pytest.mark.parametrize("target", ["outside", "inside"])
def test_a_staging_folder_that_is_a_link_is_refused_and_nothing_is_written_through_it(
    layout: ProjectLayout, tmp_path_factory: pytest.TempPathFactory, target: str
) -> None:
    """FR-063: `.benchhand/staging/` is a real folder. A link there, to a scratch folder outside the project or to
    one inside it, is refused before the job folder is made, and nothing is written where it points."""
    elsewhere = (
        tmp_path_factory.mktemp("scratch") if target == "outside" else layout.root / "design" / "scratch"
    )
    elsewhere.mkdir(exist_ok=True)
    layout.machine.mkdir()
    layout.staging.symlink_to(elsewhere, target_is_directory=True)

    with pytest.raises(StagingError) as caught:
        BuildWriter.start(layout, "job-1")

    assert caught.value.code == "storage.path_refused"
    assert list(elsewhere.iterdir()) == []
    assert layout.staging.is_symlink()


def test_a_start_that_fails_after_making_its_folder_removes_it(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start that made the job folder and then failed, here the sync of `staging/`, leaves no folder."""
    real = staging.sync_folder

    def failing(folder: Path) -> None:
        if folder == layout.staging:
            raise OSError(errno.EIO, "input/output error")
        real(folder)

    monkeypatch.setattr(staging, "sync_folder", failing)

    with pytest.raises(OSError, match="input/output error"):
        BuildWriter.start(layout, "job-1")

    assert listing(layout.staging) == []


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


def test_a_folder_moved_away_between_the_rename_and_the_folder_sync_is_build_gone(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = BuildWriter.start(layout, "job-1")
    real = atomic.sync_folder

    def moved_then_sync(folder: Path) -> None:
        (layout.staging / "job-1").rename(
            layout.removing_build("job-1")
        )  # spec 004's start, after the rename
        real(folder)

    monkeypatch.setattr(atomic, "sync_folder", moved_then_sync)
    with pytest.raises(StagingError) as caught:
        writer.write_output("late.txt", b"x")
    assert caught.value.code == "staging.build_gone"


def test_a_folder_removed_while_the_build_was_hashing_is_found_gone_under_the_lock(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = finished(layout)
    hashed = writer._hash_outputs

    def hash_then_remove() -> tuple[dict[str, str], int]:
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
    assert listing(layout.staging / "job-1") == ["build"]  # no build.json, no temporary file, no results/
    assert not is_complete(layout, "job-1")


def test_a_full_disk_on_the_directory_sync_after_the_rename_removes_the_build_json_it_published(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = finished(layout)
    folder = layout.staging / "job-1"
    real = atomic.sync_folder
    published: list[bool] = []

    def full_after_rename(path: Path) -> None:
        if path == folder:  # write_atomic's own sync of the folder that holds build.json
            published.append((folder / "build.json").exists())
            raise OSError(errno.ENOSPC, "No space left on device")
        real(path)

    monkeypatch.setattr(atomic, "sync_folder", full_after_rename)
    with pytest.raises(StagingError) as caught:
        complete(writer)

    assert published == [True]  # the rename had happened when the sync failed
    assert caught.value.code == "storage.disk_full"
    assert listing(folder) == ["build"]
    assert not is_complete(layout, "job-1")
    assert completed_builds(layout) == []

    monkeypatch.undo()
    assert complete(writer) == FIXED_DIGEST  # the build can still finish
    assert is_complete(layout, "job-1")


def test_a_full_disk_before_the_rename_removes_the_results_folder_this_call_made(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = finished(layout)
    monkeypatch.setattr(
        staging, "write_atomic", lambda *_: (_ for _ in ()).throw(OSError(errno.ENOSPC, "full"))
    )

    with pytest.raises(StagingError) as caught:
        complete(writer)

    assert caught.value.code == "storage.disk_full"
    assert listing(layout.staging / "job-1") == ["build"]


def test_a_results_folder_that_was_already_there_is_kept_when_the_publication_fails(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = finished(layout)
    (layout.staging / "job-1" / "results").mkdir()
    monkeypatch.setattr(
        staging, "write_atomic", lambda *_: (_ for _ in ()).throw(OSError(errno.ENOSPC, "full"))
    )

    with pytest.raises(StagingError):
        complete(writer)

    assert listing(layout.staging / "job-1") == ["build", "results"]


def test_a_full_disk_taking_the_lock_in_start_is_disk_full_not_a_raw_error(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(_folder: Path) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(lock, "sync_folder", full)  # ProjectLock.hold creating .benchhand/
    with pytest.raises(StagingError) as caught:
        BuildWriter.start(layout, "job-1")

    assert caught.value.code == "storage.disk_full"


def test_the_rename_of_build_json_happens_while_the_project_lock_is_held(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = finished(layout)
    with ProjectLock.hold(layout.root):
        pass  # creates .benchhand/lock
    real = os.replace
    held_at_rename: list[bool] = []

    def spy(source: Path, destination: Path) -> None:
        if Path(destination).name == "build.json":
            fd = os.open(layout.lock, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                held_at_rename.append(True)  # someone else holds it: the publisher
            else:
                held_at_rename.append(False)
            finally:
                os.close(fd)
        real(source, destination)

    monkeypatch.setattr(os, "replace", spy)
    complete(writer)

    assert held_at_rename == [True]


def test_a_writer_killed_mid_publication_leaves_the_folder_incomplete_and_the_lock_free(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-007: one real SIGKILL of a build before `build.json` is published leaves no `build.json`."""
    script = """
import os, sys, time
from pathlib import Path
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.staging import BuildWriter

writer = BuildWriter.start(ProjectLayout(Path(sys.argv[1])), "job-1")
writer.write_output("half.txt", b"half")
real = os.replace

def stuck(source, destination):
    if Path(destination).name == "build.json":
        print("ready", flush=True)
        time.sleep(600)
    real(source, destination)

os.replace = stuck
writer.complete({})
"""
    child = subprocess.Popen(
        [sys.executable, "-c", script, str(layout.root)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert child.stdout is not None
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ)
            assert selector.select(timeout=60), "the writer never reached its rename"
        assert child.stdout.readline().strip() == "ready"
        child.send_signal(signal.SIGKILL)
        child.wait(timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=30)

    assert not layout.staged_build_manifest("job-1").exists()
    assert not is_complete(layout, "job-1")
    assert completed_builds(layout) == []
    monkeypatch.setattr(lock, "LOCK_WAIT_SECONDS", 2.0)
    with ProjectLock.hold(layout.root):  # the kernel dropped the dead writer's lock
        pass


def test_a_copy_and_the_results_folder_are_synced_before_build_json_is_published(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    sha256 = put_object(layout, STL)
    monkeypatch.setattr(
        os, "link", lambda *_: (_ for _ in ()).throw(OSError(errno.EXDEV, "cross-device link"))
    )
    events: list[str] = []
    real_file, real_folder, real_replace = staging.sync_file, staging.sync_folder, os.replace

    def file_spy(path: Path) -> None:
        events.append(f"file:{path.parent.name}:{path.read_bytes() == STL}")
        real_file(path)

    def folder_spy(path: Path) -> None:
        events.append(f"folder:{path.name}")
        real_folder(path)

    def replace_spy(source: Path, destination: Path) -> None:
        events.append(f"replace:{Path(destination).name}")
        real_replace(source, destination)

    monkeypatch.setattr(staging, "sync_file", file_spy)
    monkeypatch.setattr(staging, "sync_folder", folder_spy)
    monkeypatch.setattr(os, "replace", replace_spy)
    writer = BuildWriter.start(layout, "job-1")
    events.clear()
    writer.link_binary(sha256, "arm.stl")
    writer.complete({"product.yaml": INPUT}, completed_at=FIXED)

    assert events[0] == "file:build:True"  # the copy's verified bytes, before it took its name
    assert events.index("folder:results") < events.index("replace:build.json")
    assert events.index("folder:job-1") < events.index("replace:build.json")


def test_each_folder_made_below_build_is_synced_in_its_parent_before_build_json_is_published(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash after `build.json` reached the disk finds every folder it vouches for: each folder an output or a
    binary made below `build/` is synced in its parent, after it was made, before `build.json` is renamed in."""
    sha256 = put_object(layout, STL)
    synced: list[tuple[Path, frozenset[str]]] = []  # each folder synced, with the folders it held then
    published: list[int] = []
    real_staging, real_atomic, real_replace = staging.sync_folder, atomic.sync_folder, os.replace

    def spy(real: Callable[[Path], None]) -> Callable[[Path], None]:
        def sync(folder: Path) -> None:
            synced.append((Path(folder), frozenset(e.name for e in Path(folder).iterdir() if e.is_dir())))
            real(folder)

        return sync

    def replace_spy(source: Path, destination: Path) -> None:
        if Path(destination).name == "build.json" and Path(destination).parent.name == "job-1":
            published.append(len(synced))
        real_replace(source, destination)

    monkeypatch.setattr(staging, "sync_folder", spy(real_staging))
    monkeypatch.setattr(atomic, "sync_folder", spy(real_atomic))
    monkeypatch.setattr(os, "replace", replace_spy)
    writer = BuildWriter.start(layout, "job-1")
    writer.write_output("parts/arm/report.json", REPORT)
    writer.link_binary(sha256, "models/lamp/meshes/arm.stl")
    writer.complete({"product.yaml": INPUT}, completed_at=FIXED)

    build = layout.staging / "job-1" / "build"
    made = sorted(path for path in build.rglob("*") if path.is_dir())
    assert [path.relative_to(build).as_posix() for path in made] == [
        "models",
        "models/lamp",
        "models/lamp/meshes",
        "parts",
        "parts/arm",
    ]
    [before] = published
    for folder in made:
        assert any(parent == folder.parent and folder.name in held for parent, held in synced[:before]), (
            f"{folder.relative_to(build)} was not synced in its parent before build.json"
        )


def test_an_output_written_to_a_path_linked_as_a_binary_is_refused(layout: ProjectLayout) -> None:
    writer = finished(layout)

    with pytest.raises(StagingError) as caught:
        writer.write_output("arm.stl", b"overwrite")

    assert caught.value.code == "staging.path_taken"
    assert layout.object_file(STL_SHA).read_bytes() == STL
    assert (layout.staging / "job-1" / "build" / "arm.stl").read_bytes() == STL


def test_a_binary_linked_to_a_path_already_written_as_an_output_is_refused(layout: ProjectLayout) -> None:
    sha256 = put_object(layout, STL)
    writer = BuildWriter.start(layout, "job-1")
    writer.write_output("arm.stl", b"text")

    with pytest.raises(StagingError) as caught:
        writer.link_binary(sha256, "arm.stl")

    assert caught.value.code == "staging.path_taken"
    assert (layout.staging / "job-1" / "build" / "arm.stl").read_bytes() == b"text"


def test_a_binary_linked_twice_to_one_path_is_refused_also_where_files_are_copied(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    sha256 = put_object(layout, STL)
    other = put_object(layout, b"solid other\n")
    monkeypatch.setattr(
        os, "link", lambda *_: (_ for _ in ()).throw(OSError(errno.EXDEV, "cross-device link"))
    )
    writer = BuildWriter.start(layout, "job-1")
    writer.link_binary(sha256, "arm.stl")

    with pytest.raises(StagingError) as caught:
        writer.link_binary(other, "arm.stl")  # a copy's rename would have replaced the first

    assert caught.value.code == "staging.path_taken"
    assert (layout.staging / "job-1" / "build" / "arm.stl").read_bytes() == STL


def test_a_complete_build_takes_no_write_link_or_second_complete(layout: ProjectLayout) -> None:
    sha256 = put_object(layout, b"solid late\n")
    writer = finished(layout)
    complete(writer)
    folder = layout.staging / "job-1"
    before = (folder / "build.json").read_bytes()

    for step in (
        lambda: writer.write_output("late.txt", b"x"),
        lambda: writer.link_binary(sha256, "late.stl"),
        lambda: complete(writer),
    ):
        with pytest.raises(StagingError) as caught:
            step()
        assert caught.value.code == "staging.build_complete"

    assert (folder / "build.json").read_bytes() == before
    assert listing(folder / "build") == ["arm.stl", "metrics"]
    assert is_complete(layout, "job-1")


def test_a_build_json_over_the_size_limit_is_refused_with_a_named_code_and_none_is_published(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = finished(layout)
    monkeypatch.setattr(staging, "MANIFEST_CAP", 100)

    with pytest.raises(StagingError) as caught:
        complete(writer)

    assert caught.value.code == "staging.manifest_too_large"
    assert caught.value.finding().code == "staging.manifest_too_large"
    assert listing(layout.staging / "job-1") == ["build"]
    assert not is_complete(layout, "job-1")


def test_a_build_json_at_the_size_limit_is_published_and_read_back(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = finished(layout)
    size = len(json.dumps(json.loads(complete_size_probe(layout)), separators=(",", ":")))
    monkeypatch.setattr(staging, "MANIFEST_CAP", size)

    digest = complete(writer)

    assert is_complete(layout, "job-1")
    assert build_digest(layout, "job-1") == digest


def complete_size_probe(layout: ProjectLayout) -> bytes:
    """The bytes `complete` writes for `finished(layout, 'probe')`, in a project of its own."""
    probe = ProjectLayout((layout.root / "probe-project").resolve())
    (probe.root / "design").mkdir(parents=True)
    complete(finished(probe))
    return probe.staged_build_manifest("job-1").read_bytes()


def test_the_build_digest_refuses_an_empty_manifest_a_manifest_of_another_job_and_a_missing_one(
    layout: ProjectLayout,
) -> None:
    complete(finished(layout, "job-1"))
    empty = layout.staging / "job-2"
    empty.mkdir()
    (empty / "build.json").write_bytes(b"{}")
    other = layout.staging / "job-3"
    other.mkdir()
    (other / "build.json").write_bytes(layout.staged_build_manifest("job-1").read_bytes())
    layout.staging.joinpath("job-4").mkdir()

    for job_id in ("job-2", "job-3", "job-4"):
        with pytest.raises(StagingError) as caught:
            build_digest(layout, job_id)
        assert caught.value.code == "staging.build_incomplete"
    assert build_digest(layout, "job-1") == FIXED_DIGEST


def test_a_file_link_that_resolves_inside_build_is_followed_and_hashed(layout: ProjectLayout) -> None:
    writer = finished(layout)
    (writer.build_dir / "alias.json").symlink_to("metrics/report.json")

    complete(writer)

    outputs = json.loads(layout.staged_build_manifest("job-1").read_bytes())["outputs"]
    assert outputs["alias.json"] == REPORT_SHA


@pytest.mark.parametrize("target", ["metrics", "..", "outside"])
def test_a_link_to_a_directory_is_refused_whatever_it_points_at_and_writes_no_build_json(
    layout: ProjectLayout, target: str
) -> None:
    """In build/, beside it, or back up at an ancestor: the walk never follows a directory link, so a link out
    of build/ can't publish and a link to an ancestor can't loop."""
    writer = finished(layout)
    (layout.root / "outside").mkdir()
    pointed = {"metrics": "metrics", "..": "..", "outside": str(layout.root / "outside")}[target]
    (writer.build_dir / "linked").symlink_to(pointed, target_is_directory=True)

    with pytest.raises(StagingError) as caught:
        complete(writer)

    assert caught.value.code == "storage.path_refused"
    assert not layout.staged_build_manifest("job-1").exists()


def test_a_link_that_resolves_outside_build_is_refused_and_writes_no_build_json(
    layout: ProjectLayout,
) -> None:
    writer = finished(layout)
    (layout.root / "secret.txt").write_text("outside")
    (writer.build_dir / "leak.txt").symlink_to(layout.root / "secret.txt")

    with pytest.raises(StagingError) as caught:
        complete(writer)

    assert caught.value.code == "storage.path_refused"
    assert not layout.staged_build_manifest("job-1").exists()


def test_a_dangling_link_and_a_fifo_in_build_are_refused(layout: ProjectLayout) -> None:
    writer = finished(layout)
    (writer.build_dir / "dangling").symlink_to("nowhere")

    with pytest.raises(StagingError) as caught:
        complete(writer)
    assert caught.value.code == "storage.path_refused"

    (writer.build_dir / "dangling").unlink()
    os.mkfifo(writer.build_dir / "pipe")
    with pytest.raises(StagingError) as caught:
        complete(writer)
    assert caught.value.code == "storage.path_refused"


def complete_at(layout: ProjectLayout, job_id: str, completed_at: datetime) -> None:
    BuildWriter.start(layout, job_id).complete({}, completed_at=completed_at)


def test_order_builds_with_equal_completed_at_sort_by_job_id(layout: ProjectLayout) -> None:
    for job_id in ("job-b", "job-a", "job-c"):
        complete_at(layout, job_id, FIXED)

    ordered = staged_builds_in_order(layout)

    assert [build.job_id for build in ordered] == ["job-a", "job-b", "job-c"]


def test_order_latest_staged_build_is_the_last_by_completed_at_then_job_id(layout: ProjectLayout) -> None:
    assert latest_staged_build(layout) is None
    complete_at(layout, "job-z", datetime(2026, 11, 28, 9, 0, tzinfo=UTC))
    complete_at(layout, "job-a", FIXED)
    complete_at(layout, "job-b", FIXED)

    latest = latest_staged_build(layout)

    assert latest is not None
    assert latest.job_id == "job-b"


def test_order_a_result_writer_is_refused_after_take_results(layout: ProjectLayout) -> None:
    complete(finished(layout, "job-1"))
    build = completed_builds(layout)[0]
    pending = layout.staged_results("job-1") / ".check.tmp"
    pending.write_bytes(b"late")

    with ProjectLock.hold(layout.root) as held:
        take_results(build, held)

    assert not layout.staged_results("job-1").exists()
    with pytest.raises(FileNotFoundError):
        os.rename(pending, layout.staged_results("job-1") / "check.json")


def test_order_hand_back_restores_results_byte_for_byte(layout: ProjectLayout) -> None:
    complete(finished(layout, "job-1"))
    build = completed_builds(layout)[0]
    (layout.staged_results("job-1") / "lint").mkdir()
    (layout.staged_results("job-1") / "lint" / "r.json").write_bytes(b'{"ok": true}')
    (layout.staged_results("job-1") / "top.bin").write_bytes(b"\x00\x01")

    with ProjectLock.hold(layout.root) as held:
        take_results(build, held)
        assert layout.taken_results("job-1").is_dir()
        hand_back(build, held)

    assert not layout.taken_results("job-1").exists()
    assert (layout.staged_results("job-1") / "lint" / "r.json").read_bytes() == b'{"ok": true}'
    assert (layout.staged_results("job-1") / "top.bin").read_bytes() == b"\x00\x01"


# Staged check results (B6, FR-055, FR-061, FR-062).

CHECK_INPUT = (
    "f6291db893abd8e8317f2813e207ed935f7ba4cf59b836649618762e886f38fd"  # sha256 of b"design/product.yaml"
)
CHECK_REPORT = b'{"pass": true}'
CHECK_REPORT_SHA = "3566611fb74fefd9c4bf235acf0c7993e9c056ea186be538ba0ee84b63151321"
OTHER_REPORT = b'{"pass": false}'
CHECK_MANIFEST_SHA = "9103ead9c610488319cb1badefa6d21141a6556fc357e2e908a6cc172effea00"


def built(layout: ProjectLayout, job_id: str = "job-1") -> str:
    """A completed build; its build digest."""
    return complete(finished(layout, job_id))


def write_result(layout: ProjectLayout, digest: str, job_id: str = "job-1", subject: str = "LMP-0001"):
    return write_staged_result(
        layout,
        FilesystemObjectStore(layout),
        job_id=job_id,
        build_digest=digest,
        kind=BundleKind.checks,
        subject=subject,
        files={"report.json": CHECK_REPORT},
        inputs={"design/product.yaml": CHECK_INPUT},
    )


def rows(layout: ProjectLayout) -> list[tuple]:
    connection = sqlite3.connect(layout.state_database)
    try:
        return connection.execute(
            "SELECT build_digest, kind, subject, manifest_sha256, job_id FROM staged_results ORDER BY subject"
        ).fetchall()
    finally:
        connection.close()


def test_result_lands_beside_its_build_with_its_staged_results_row(layout: ProjectLayout) -> None:
    digest = built(layout)
    assert digest == FIXED_DIGEST

    result = write_result(layout, digest)

    folder = layout.staged_results("job-1") / "checks" / "LMP-0001"
    assert result.folder == folder
    assert result.carried is True
    assert result.findings == ()
    assert listing(folder) == ["manifest.json", "report.json"]
    manifest_bytes = (folder / "manifest.json").read_bytes()
    assert json.loads(manifest_bytes) == {
        "files": {"report.json": CHECK_REPORT_SHA},
        "kind": "checks",
        "build_digest": FIXED_DIGEST,
        "inputs": {"design/product.yaml": CHECK_INPUT},
    }
    assert hashlib.sha256(manifest_bytes).hexdigest() == CHECK_MANIFEST_SHA
    assert result.manifest_sha256 == CHECK_MANIFEST_SHA
    assert rows(layout) == [(FIXED_DIGEST, "checks", "LMP-0001", CHECK_MANIFEST_SHA, "job-1")]
    assert listing(layout.staging) == ["job-1"]  # the assembly folder is gone


def test_result_manifest_names_no_staging_path(layout: ProjectLayout) -> None:
    digest = built(layout)

    write_result(layout, digest)

    text = (layout.staged_results("job-1") / "checks" / "LMP-0001" / "manifest.json").read_text()
    assert "staging" not in text
    assert "path" not in json.loads(text)


def test_result_row_is_inserted_before_the_result_is_renamed_in(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = built(layout)
    seen: list[tuple[list[tuple], bool]] = []
    real = staged_results.rename_noreplace

    def spy(*arguments):
        seen.append((rows(layout), (layout.staged_results("job-1") / "checks" / "LMP-0001").exists()))
        real(*arguments)

    monkeypatch.setattr(staged_results, "rename_noreplace", spy)
    write_result(layout, digest)

    assert len(seen) == 1
    assert [row[:3] for row in seen[0][0]] == [(digest, "checks", "LMP-0001")]
    assert seen[0][1] is False


def test_result_row_survives_the_writer_process_and_a_new_one_opens_the_database(
    layout: ProjectLayout,
) -> None:
    digest = built(layout)
    script = """
import sys
from pathlib import Path
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.staged_results import write_staged_result

layout = ProjectLayout(Path(sys.argv[1]))
write_staged_result(layout, FilesystemObjectStore(layout), job_id="job-1", build_digest=sys.argv[2],
    kind=BundleKind.checks, subject="LMP-0001", files={"report.json": b"{}"}, inputs={})
"""
    subprocess.run([sys.executable, "-c", script, str(layout.root), digest], check=True, timeout=120)

    assert [row[:3] for row in rows(layout)] == [(digest, "checks", "LMP-0001")]
    write_result(layout, digest, subject="LMP-0002")  # a new process opens the same database
    assert [row[2] for row in rows(layout)] == ["LMP-0001", "LMP-0002"]


def test_result_writer_killed_between_row_and_rename_leaves_a_row_and_no_result(
    layout: ProjectLayout,
) -> None:
    digest = built(layout)
    script = """
import os, signal, sys
from pathlib import Path
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core.storage import staged_results
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore

def killed(*arguments):
    os.kill(os.getpid(), signal.SIGKILL)

staged_results.rename_noreplace = killed
layout = ProjectLayout(Path(sys.argv[1]))
staged_results.write_staged_result(layout, FilesystemObjectStore(layout), job_id="job-1",
    build_digest=sys.argv[2], kind=BundleKind.checks, subject="LMP-0001",
    files={"report.json": b"{}"}, inputs={})
"""
    child = subprocess.run([sys.executable, "-c", script, str(layout.root), digest], timeout=120)

    assert child.returncode == -signal.SIGKILL
    assert [row[:3] for row in rows(layout)] == [(digest, "checks", "LMP-0001")]
    assert not (layout.staged_results("job-1") / "checks" / "LMP-0001").exists()
    with ProjectLock.hold(layout.root) as held:  # the next seal's take lists nothing and raises nothing
        take_results(completed_builds(layout)[0], held)
    assert list(layout.taken_results("job-1").rglob("manifest.json")) == []


def test_result_take_never_lists_a_result_whose_row_is_missing(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = built(layout)
    monkeypatch.setattr(lock, "LOCK_WAIT_SECONDS", 30.0)
    inserted = threading.Event()
    release = threading.Event()
    real = staged_results.rename_noreplace

    def paused(*arguments):
        inserted.set()  # the row is in, the result isn't
        assert release.wait(timeout=30)
        real(*arguments)

    monkeypatch.setattr(staged_results, "rename_noreplace", paused)
    writer = threading.Thread(target=write_result, args=(layout, digest))
    listed: list[bool] = []

    def take() -> None:
        with ProjectLock.hold(layout.root) as held:
            take_results(completed_builds(layout)[0], held)
            listed.append((layout.taken_results("job-1") / "checks" / "LMP-0001").is_dir())

    writer.start()
    assert inserted.wait(timeout=30)
    seal = threading.Thread(target=take)
    seal.start()
    seal.join(timeout=0.5)
    assert seal.is_alive(), "the take ran between the row and the rename"
    release.set()
    writer.join(timeout=30)
    seal.join(timeout=30)

    assert listed == [True]  # the result the take lists is the one whose row is there
    assert [row[:3] for row in rows(layout)] == [(digest, "checks", "LMP-0001")]


def test_result_for_a_removed_build_is_build_gone_and_names_the_build(layout: ProjectLayout) -> None:
    digest = built(layout)
    shutil.rmtree(layout.staged_build("job-1"))

    with pytest.raises(StagingError) as error:
        write_result(layout, digest)

    assert error.value.code == "staging.build_gone"
    assert error.value.path == ".benchhand/staging/job-1"
    assert "job-1" in error.value.message
    assert not layout.staged_build("job-1").exists()  # the writer recreates nothing
    assert listing(layout.staging) == []


def test_result_after_a_take_is_build_taken_and_names_the_build(layout: ProjectLayout) -> None:
    digest = built(layout)
    with ProjectLock.hold(layout.root) as held:
        take_results(completed_builds(layout)[0], held)

    with pytest.raises(StagingError) as error:
        write_result(layout, digest)

    assert error.value.code == "staging.build_taken"
    assert error.value.path == ".benchhand/staging/job-1"
    assert "job-1" in error.value.message
    assert not layout.staged_results("job-1").exists()  # results/ is never made again
    assert listing(layout.taken_results("job-1")) == []
    assert not layout.state_database.exists() or rows(layout) == []


def test_result_after_a_seal_removed_the_build_is_build_taken_when_a_claim_names_its_digest(
    layout: ProjectLayout,
) -> None:
    digest = built(layout)
    shutil.rmtree(layout.staged_build("job-1"))
    claims = layout.sealed(BundleKind.versions)
    claims.mkdir(parents=True)
    claim = {"version": "v1", "manifest_sha256": "a" * 64, "build_digest": digest}
    (claims / f"v1.{'a' * 12}.claim.json").write_text(json.dumps(claim))

    with pytest.raises(StagingError) as error:
        write_result(layout, digest)

    assert error.value.code == "staging.build_taken"


def test_result_under_a_seal_intent_is_build_taken(layout: ProjectLayout) -> None:
    digest = built(layout)
    intent = {"version": "v1", "manifest_sha256": "a" * 64, "build_digest": digest, "carried": []}
    layout.seal_intent("job-1").write_text(json.dumps(intent))

    with pytest.raises(StagingError) as error:
        write_result(layout, digest)

    assert error.value.code == "staging.build_taken"
    assert listing(layout.staged_results("job-1")) == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only file")
def test_result_is_published_and_not_carried_when_the_database_is_unavailable(layout: ProjectLayout) -> None:
    digest = built(layout)
    write_result(layout, digest, subject="LMP-0001")  # creates the database
    layout.state_database.chmod(0o400)
    try:
        result = write_result(layout, digest, subject="LMP-0002")
    finally:
        layout.state_database.chmod(0o600)

    assert result.carried is False
    assert (result.folder / "manifest.json").is_file()
    assert [(finding.code, finding.severity.value) for finding in result.findings] == [
        ("state.unavailable", "info"),
        ("staging.result_not_carried", "warning"),
    ]
    assert [row[2] for row in rows(layout)] == ["LMP-0001"]


def test_result_a_label_claim_names_the_digest_of_an_intact_build_is_build_taken(
    layout: ProjectLayout,
) -> None:
    digest = built(layout)
    claims = layout.sealed(BundleKind.versions)
    claims.mkdir(parents=True)
    claim = {"version": "v1", "manifest_sha256": "a" * 64, "build_digest": digest}
    (claims / f"v1.{'a' * 12}.claim.json").write_text(json.dumps(claim))

    with pytest.raises(StagingError) as error:
        write_result(layout, digest)

    assert error.value.code == "staging.build_taken"
    assert listing(layout.staged_results("job-1")) == []  # results/ is intact, and no result entered it
    assert not layout.state_database.exists()


def test_result_a_failed_rename_removes_its_row_and_leaves_no_result(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = built(layout)
    write_result(layout, digest, subject="LMP-0001")  # creates the database

    def refused(*arguments):
        raise OSError(errno.EIO, "rename failed")

    monkeypatch.setattr(staged_results, "rename_noreplace", refused)
    with pytest.raises(OSError, match="rename failed"):
        write_result(layout, digest, subject="LMP-0002")

    assert [row[2] for row in rows(layout)] == ["LMP-0001"]
    assert listing(layout.staged_results("job-1") / "checks") == ["LMP-0001"]


def test_result_a_failed_sync_after_the_rename_keeps_its_row_and_reports_it(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = built(layout)

    def failing(folder: Path) -> None:
        raise OSError(errno.EIO, "sync failed")

    monkeypatch.setattr(staged_results, "sync_folder", failing)
    result = write_result(layout, digest)

    assert result.carried is True
    assert (result.folder / "manifest.json").is_file()
    assert [(finding.code, finding.severity.value) for finding in result.findings] == [
        ("storage.durability_unconfirmed", "warning")
    ]
    assert rows(layout) == [(FIXED_DIGEST, "checks", "LMP-0001", CHECK_MANIFEST_SHA, "job-1")]


@pytest.mark.parametrize(
    "key",
    [
        ".benchhand/staging/job-1/build/part.step",
        ".benchhand/staging",
        "/etc/passwd",
        "../outside.yaml",
        "design/../../outside.yaml",
        "design//product.yaml",
        "design/./product.yaml",
        "design\\product.yaml",
        "",
    ],
)
def test_result_an_input_that_is_not_a_project_relative_path_or_names_staging_is_refused(
    layout: ProjectLayout, key: str
) -> None:
    digest = built(layout)

    with pytest.raises(ValueError, match="project-relative"):
        write_staged_result(
            layout,
            FilesystemObjectStore(layout),
            job_id="job-1",
            build_digest=digest,
            kind=BundleKind.checks,
            subject="LMP-0001",
            files={"report.json": CHECK_REPORT},
            inputs={key: CHECK_INPUT},
        )

    assert listing(layout.staging) == ["job-1"]  # nothing was assembled
    assert listing(layout.staged_results("job-1")) == []


def test_result_for_a_build_digest_the_folder_does_not_hold_is_build_gone_and_writes_nothing(
    layout: ProjectLayout,
) -> None:
    built(layout)

    with pytest.raises(StagingError) as error:
        write_result(layout, "b" * 64)

    assert error.value.code == "staging.build_gone"
    assert error.value.path == ".benchhand/staging/job-1"
    assert listing(layout.staged_results("job-1")) == []
    assert listing(layout.staging) == ["job-1"]
    assert not layout.state_database.exists()


def test_result_a_second_payload_for_the_same_subject_is_refused_and_the_first_stays(
    layout: ProjectLayout,
) -> None:
    digest = built(layout)
    first = write_result(layout, digest)

    with pytest.raises(StagingError) as error:
        write_staged_result(
            layout,
            FilesystemObjectStore(layout),
            job_id="job-1",
            build_digest=digest,
            kind=BundleKind.checks,
            subject="LMP-0001",
            files={"report.json": OTHER_REPORT},
            inputs={"design/product.yaml": CHECK_INPUT},
        )

    assert error.value.code == "bundle.exists"
    assert (first.folder / "report.json").read_bytes() == CHECK_REPORT
    assert rows(layout) == [(FIXED_DIGEST, "checks", "LMP-0001", CHECK_MANIFEST_SHA, "job-1")]
    assert listing(layout.staging) == ["job-1"]


def test_a_folder_whose_parent_sync_failed_is_made_and_synced_again_by_a_retried_write(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder made below `build/` whose parent then failed to sync is taken away again, so the retried write
    makes it anew and syncs its parent before `build.json` can vouch for it."""
    writer = BuildWriter.start(layout, "job-1")
    real = staging.sync_folder
    synced: list[str] = []
    failed: list[bool] = []

    def flaky(folder: Path) -> None:
        if folder == writer.build_dir and not failed:
            failed.append(True)
            raise OSError(errno.EIO, "input/output error")
        synced.append(folder.name)
        real(folder)

    monkeypatch.setattr(staging, "sync_folder", flaky)

    with pytest.raises(OSError, match="input/output error"):
        writer.write_output("models/lamp/product.step", b"step")
    assert not (writer.build_dir / "models").exists()

    writer.write_output("models/lamp/product.step", b"step")

    assert synced[:2] == ["build", "models"]
