# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Garbage collection from the manifests (spec 003, FR-034, FR-035, FR-068, SC-010; research R4; ADR-0026). Ports
the oracles `Collection.test_gc_keeps_what_any_sealed_manifest_names_and_removes_the_rest`,
`test_gc_refuses_an_unreadable_manifest` and `test_gc_reads_only_the_manifests_that_seal_their_folder` of
`reference/skills/cad-record/tests/test_store.py`. The prototype's pins don't exist here (ADR-0026): a put holds
nothing after it returns, and the 24-hour age and the project lock cover a publisher's window."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core import storage
from benchhand_core.storage import collection
from benchhand_core.storage.bundles import assemble_bundle, publish_bundle
from benchhand_core.storage.collection import collect
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.staging import BuildWriter
from benchhand_core.storage.state import StateUnavailable, storage_registry

STEP = b"ISO-10303-21;\n"
STEP_SHA = hashlib.sha256(STEP).hexdigest()
STL = b"solid arm\nendsolid arm\n"
STL_SHA = hashlib.sha256(STL).hexdigest()
ORPHAN = b"orphan bytes\n"
ORPHAN_SHA = hashlib.sha256(ORPHAN).hexdigest()
OTHER = b"other bytes\n"
OTHER_SHA = hashlib.sha256(OTHER).hexdigest()
EMPTY_JSON_SHA = hashlib.sha256(b"{}").hexdigest()  # the bundle's r.json
RENDER_PATH = ".benchhand/sealed/renders/v1/assembly"
DAY = 24 * 60 * 60


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    (tmp_path / "design").mkdir()
    return ProjectLayout(tmp_path.resolve())


@pytest.fixture
def store(layout: ProjectLayout) -> FilesystemObjectStore:
    return FilesystemObjectStore(layout)


@pytest.fixture
def work(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("work")


@pytest.fixture
def scene(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> tuple[ProjectLayout, FilesystemObjectStore, Path]:
    return layout, store, work


def put_aged(store: FilesystemObjectStore, layout: ProjectLayout, work: Path, data: bytes) -> str:
    """Put `data` in the store and make it two days old, so that age alone doesn't keep it."""
    source = work / hashlib.sha256(data).hexdigest()
    source.write_bytes(data)
    sha256 = store.put(source)
    age(layout, sha256)
    return sha256


def age(layout: ProjectLayout, sha256: str, seconds: int = 2 * DAY) -> None:
    then = time.time() - seconds
    os.utime(layout.object_file(sha256), (then, then))


def seal(
    layout: ProjectLayout, store: FilesystemObjectStore, path: str, kind: BundleKind, **named: str
) -> Path:
    """Publish a bundle at `path` that links each object `named` (its file name in the bundle -> sha256)."""
    staged = assemble_bundle(
        layout,
        store,
        path=path,
        kind=kind,
        files={"r.json": b"{}"},
        binaries={n: s for n, s in named.items()},
    )
    return publish_bundle(layout, staged)


def stage_build(layout: ProjectLayout, job_id: str, sha256: str, *, keep_binary: bool = True) -> None:
    """A completed staged build whose one output is the object `sha256`."""
    writer = BuildWriter.start(layout, job_id)
    writer.link_binary(sha256, "arm.stl")
    writer.complete({})
    if not keep_binary:  # only build.json names the object now, and the link count no longer holds it
        shutil.rmtree(writer.build_dir)


def objects_in(layout: ProjectLayout) -> list[str]:
    return sorted(p.name for p in layout.object_files.iterdir())


def test_with_the_object_index_deleted_nothing_a_sealed_manifest_names_is_removed(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    sha256 = put_aged(store=store, layout=layout, work=work, data=STEP)
    folder = seal(layout, store, RENDER_PATH, BundleKind.renders, **{"iso.step": sha256})
    (folder / "iso.step").unlink()  # the bundle's own link is gone; only its manifest names STEP
    layout.state_database.unlink(missing_ok=True)
    for sidecar in ("-wal", "-shm"):
        layout.state_database.with_name(layout.state_database.name + sidecar).unlink(missing_ok=True)
    assert layout.object_file(STEP_SHA).stat().st_nlink == 1

    result = collect(layout)

    assert (result.removed, result.findings) == ((), ())
    assert objects_in(layout) == [STEP_SHA]


def test_an_object_that_no_root_names_and_nothing_links_is_removed(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    put_aged(store, layout, work, ORPHAN)

    result = collect(layout)

    assert (result.removed, result.findings) == ((ORPHAN_SHA,), ())
    assert not layout.object_file(ORPHAN_SHA).exists()


def test_a_collection_keeps_what_any_manifest_names_and_removes_the_rest(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    version = put_aged(store, layout, work, STEP)
    bundle = put_aged(store, layout, work, STL)
    put_aged(store, layout, work, ORPHAN)
    for path, kind, sha256 in (
        (".benchhand/sealed/versions/v1", BundleKind.versions, version),
        (".benchhand/sealed/analysis/v1/beam", BundleKind.analysis, bundle),
    ):
        folder = seal(layout, store, path, kind, **{"model.bin": sha256})
        (folder / "model.bin").unlink()

    result = collect(layout)

    assert result.removed == (ORPHAN_SHA,)
    assert objects_in(layout) == sorted([STEP_SHA, STL_SHA])


@pytest.mark.parametrize("results", ["staged", "taken"])
def test_a_staged_build_and_a_staged_result_name_their_objects(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path, results: str
) -> None:
    built = put_aged(store, layout, work, STL)
    stage_build(layout, "job-1", built, keep_binary=False)
    taken = put_aged(
        store, layout, work, STEP
    )  # a copy-backed object: nothing links it, only the manifest names it
    folder = layout.staged_results("job-1") if results == "staged" else layout.taken_results("job-1")
    result_folder = folder / "checks" / "LMP-0001"
    result_folder.mkdir(parents=True)
    (result_folder / "manifest.json").write_text(json.dumps({"files": {"result.json": taken}}))
    put_aged(store, layout, work, ORPHAN)

    result = collect(layout)

    assert result.removed == (ORPHAN_SHA,)
    assert objects_in(layout) == sorted([STEP_SHA, STL_SHA])


def test_an_object_with_a_second_link_or_under_a_day_old_is_kept(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    linked = put_aged(store, layout, work, STL)
    os.link(layout.object_file(linked), work / "second-name")
    source = work / "young"
    source.write_bytes(OTHER)
    store.put(source)  # put just now

    result = collect(layout)

    assert (result.removed, objects_in(layout)) == ((), sorted([STL_SHA, OTHER_SHA]))


@pytest.mark.parametrize(
    ("relative", "content"),
    [
        pytest.param(f"{RENDER_PATH}/manifest.json", b"{", id="a sealed manifest that isn't JSON"),
        pytest.param(f"{RENDER_PATH}/manifest.json", b'{"files": []}', id="a sealed manifest that isn't one"),
        pytest.param(
            ".benchhand/staging/job-1/build.json",
            b'{"job_id": "job-1"}',
            id="a staged build.json that isn't one",
        ),
        pytest.param(
            ".benchhand/staging/job-1/results/checks/LMP-0001/manifest.json",
            b"[]",
            id="a staged result manifest",
        ),
        pytest.param(
            ".benchhand/staging/job-1/results.taken/checks/LMP-0001/manifest.json", b"x", id="a taken result"
        ),
    ],
)
def test_an_unreadable_manifest_stops_the_collection_and_removes_nothing(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path, relative: str, content: bytes
) -> None:
    put_aged(store, layout, work, ORPHAN)
    manifest = layout.root / relative
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(content)

    result = collect(layout)

    assert result.removed == ()
    assert [(f.code, f.path) for f in result.findings] == [("objects.manifest_unreadable", relative)]
    assert objects_in(layout) == [ORPHAN_SHA]


def test_a_manifest_over_its_cap_or_linking_out_of_the_project_is_unreadable(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    put_aged(store, layout, work, ORPHAN)
    folder = layout.root / RENDER_PATH
    folder.mkdir(parents=True)
    outside = work / "manifest.json"
    outside.write_text(json.dumps({"files": {}}))
    (folder / "manifest.json").symlink_to(outside)

    linked = collect(layout)

    (folder / "manifest.json").unlink()
    with (folder / "manifest.json").open("wb") as big:
        big.truncate(16 * 1024 * 1024 + 1)
    large = collect(layout)

    assert [(r.removed, [f.code for f in r.findings]) for r in (linked, large)] == [
        ((), ["objects.manifest_unreadable"]),
        ((), ["objects.manifest_unreadable"]),
    ]
    assert objects_in(layout) == [ORPHAN_SHA]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any folder")
def test_a_sealed_folder_that_cannot_be_listed_stops_the_collection(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    put_aged(store, layout, work, ORPHAN)
    closed = layout.root / RENDER_PATH
    closed.mkdir(parents=True)
    closed.chmod(0)
    try:
        result = collect(layout)
    finally:
        closed.chmod(0o755)

    assert (result.removed, [f.code for f in result.findings]) == ((), ["objects.manifest_unreadable"])
    assert objects_in(layout) == [ORPHAN_SHA]


def test_a_manifest_json_inside_a_bundle_is_not_a_manifest(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    named = put_aged(store, layout, work, STEP)
    folder = seal(layout, store, RENDER_PATH, BundleKind.renders, **{"iso.step": named})
    (folder / "iso.step").unlink()
    (folder / "evidence").mkdir()
    (folder / "evidence" / "manifest.json").write_text(json.dumps({"solver": "ccx"}))
    put_aged(store, layout, work, ORPHAN)

    result = collect(layout)

    assert (result.removed, result.findings) == ((ORPHAN_SHA,), ())
    assert objects_in(layout) == [STEP_SHA]


def test_a_leftover_staging_folder_does_not_block_a_collection(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    killed = BuildWriter.start(layout, "job-1")  # killed before build.json
    killed.write_output("partial.json", b"{}")
    removing = layout.removing_build("job-2")
    removing.mkdir(parents=True)
    (removing / "build.json").write_bytes(b"{")
    (removing / "results").mkdir()
    (layout.staging / ".bundle-ab12").mkdir()
    (layout.staging / ".bundle-ab12" / "manifest.json").write_bytes(b"{")
    put_aged(store, layout, work, ORPHAN)

    result = collect(layout)

    assert (result.removed, result.findings) == ((ORPHAN_SHA,), ())
    assert sorted(p.name for p in layout.staging.iterdir()) == [".bundle-ab12", ".removing-job-2", "job-1"]


def test_the_flow_and_jobs_folders_are_neither_read_nor_changed(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    for folder in (layout.flow / "states", layout.jobs):
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_bytes(b"{")
        (folder / "x.fence").write_bytes(b"fence")
    put_aged(store, layout, work, ORPHAN)
    before = {
        p: p.read_bytes()
        for p in layout.machine.rglob("*")
        if p.is_file() and p.suffix in {".json", ".fence"}
    }

    result = collect(layout)

    after = {p: p.read_bytes() for p in before}
    assert (result.removed, after == before) == ((ORPHAN_SHA,), True)


def test_the_index_is_rewritten_from_the_manifests_and_never_trusted(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    named = put_aged(store, layout, work, STEP)
    folder = seal(layout, store, RENDER_PATH, BundleKind.renders, **{"iso.step": named})
    collect(layout)
    with sqlite3.connect(layout.state_database) as connection:
        connection.execute("INSERT INTO objects_index VALUES (?, 1, NULL, 0)", (OTHER_SHA,))
        connection.execute("INSERT INTO object_uses VALUES (?, 'gone')", (OTHER_SHA,))
    connection.close()

    collect(layout)

    with sqlite3.connect(layout.state_database) as connection:
        index = connection.execute("SELECT sha256, size FROM objects_index").fetchall()
        uses = connection.execute("SELECT sha256, path FROM object_uses ORDER BY sha256").fetchall()
    connection.close()
    bundle = folder.relative_to(layout.root).as_posix()
    assert (index, uses) == (
        [(STEP_SHA, len(STEP))],
        sorted([(STEP_SHA, bundle), (EMPTY_JSON_SHA, bundle)]),
    )


def test_a_put_of_stored_bytes_renews_the_object_age_the_collection_judges(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    put_aged(store, layout, work, ORPHAN)
    store.put(work / ORPHAN_SHA)

    result = collect(layout)

    assert (result.removed, objects_in(layout)) == ((), [ORPHAN_SHA])


def test_collect_takes_the_lock_its_caller_holds_and_is_importable_from_storage(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    put_aged(store, layout, work, ORPHAN)

    with ProjectLock.hold(layout.root) as held:
        result = storage.collect(layout, held)  # type: ignore[attr-defined]

    assert (storage.collect, storage.CollectionResult) == (collect, type(result))  # type: ignore[attr-defined]
    assert result.removed == (ORPHAN_SHA,)


# One publisher's three steps and the collector's scan, in each order the lock leaves possible. The collector runs
# before the first step, between any two, and after the last. A live staged build elsewhere names OTHER, and an old
# unnamed object stands in the store: the scan must remove only that one.


def _link_across_file_systems(monkeypatch: pytest.MonkeyPatch, layout: ProjectLayout) -> None:
    real = os.link

    def link(source: os.PathLike[str] | str, destination: os.PathLike[str] | str, **kwargs: object) -> None:
        if Path(source).parent == layout.object_files and Path(destination).parent != layout.object_files:
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))
        real(source, destination, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "link", link)


def _build_steps(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> list[Callable[[], object]]:
    writer = BuildWriter.start(layout, "job-2")
    source = work / "arm.stl"
    source.write_bytes(STL)
    return [
        lambda: store.put(source),
        lambda: writer.link_binary(STL_SHA, "arm.stl"),
        lambda: writer.complete({}),
    ]


def _bundle_steps(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> list[Callable[[], object]]:
    source = work / "arm.stl"
    source.write_bytes(STL)
    staged = []
    return [
        lambda: store.put(source),
        lambda: staged.append(
            assemble_bundle(
                layout,
                store,
                path=RENDER_PATH,
                kind=BundleKind.renders,
                files={"r.json": b"{}"},
                binaries={"arm.stl": STL_SHA},
            )
        ),
        lambda: publish_bundle(layout, staged[0]),
    ]


def _make_state_database_unavailable(layout: ProjectLayout) -> None:
    """A folder where `state.sqlite` belongs, so that the database can't open; the opening is checked to say so."""
    layout.state_database.mkdir(parents=True)
    opening = storage_registry().open(layout)
    assert isinstance(opening.state, StateUnavailable)


@pytest.mark.parametrize("publisher", [_build_steps, _bundle_steps], ids=["staged build", "sealed bundle"])
@pytest.mark.parametrize("scan_before_step", [0, 1, 2, 3])
@pytest.mark.parametrize("mode", ["link", "copy", "link, aged after the link"])
@pytest.mark.parametrize("existing", [False, True], ids=["new digest", "aged existing digest"])
def test_no_interleaving_of_a_publisher_and_a_collection_loses_an_object(  # noqa: PLR0913 - each axis of the matrix
    scene: tuple[ProjectLayout, FilesystemObjectStore, Path],
    monkeypatch: pytest.MonkeyPatch,
    publisher: Callable[..., list[Callable[[], object]]],
    scan_before_step: int,
    mode: str,
    existing: bool,
) -> None:
    layout, store, work = scene
    live = put_aged(store, layout, work, OTHER)
    stage_build(layout, "job-1", live, keep_binary=False)
    put_aged(store, layout, work, ORPHAN)
    if existing:  # the publisher's digest is stored already, old and named by nothing
        put_aged(store, layout, work, STL)
    _make_state_database_unavailable(layout)
    if mode == "copy":
        _link_across_file_systems(monkeypatch, layout)
    steps = publisher(layout, store, work)
    scans = []

    for number, step in enumerate([*steps, None]):
        if number == scan_before_step:
            scans.append(collect(layout))
        if step is not None:
            step()
        if number == 1 and mode == "link, aged after the link":
            age(layout, STL_SHA)

    scans.append(collect(layout))
    # Before the put the old, unnamed STL is an orphan like any other. After it, the put renewed it.
    first = (ORPHAN_SHA, STL_SHA) if existing and scan_before_step == 0 else (ORPHAN_SHA,)
    assert [scan.removed for scan in scans] == [first, ()]
    assert [f.code for scan in scans for f in scan.findings] == ["state.unavailable"] * 2
    assert (store.verify(STL_SHA), store.verify(OTHER_SHA), objects_in(layout)) == (
        True,
        True,
        sorted([STL_SHA, OTHER_SHA]),
    )


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches any folder")
def test_a_staged_build_folder_that_cannot_be_searched_stops_the_collection(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    stage_build(layout, "job-1", put_aged(store, layout, work, STL), keep_binary=False)
    folder = layout.staged_build("job-1")
    put_aged(store, layout, work, ORPHAN)
    folder.chmod(0o600)  # no search permission: nothing inside it can be looked up
    try:
        result = collect(layout)
    finally:
        folder.chmod(0o755)

    assert result.removed == ()
    assert [f.code for f in result.findings] == ["objects.manifest_unreadable"]
    assert objects_in(layout) == sorted([ORPHAN_SHA, STL_SHA])


def test_a_directory_named_manifest_json_is_refused_not_skipped(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path
) -> None:
    put_aged(store, layout, work, ORPHAN)
    (layout.root / RENDER_PATH / "manifest.json").mkdir(parents=True)

    result = collect(layout)

    assert result.removed == ()
    assert [(f.code, f.path) for f in result.findings] == [
        ("objects.manifest_unreadable", f"{RENDER_PATH}/manifest.json")
    ]
    assert objects_in(layout) == [ORPHAN_SHA]


def test_a_complete_bundle_assembly_roots_its_objects_until_it_is_published_or_discarded(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put_aged(store, layout, work, STL)
    _link_across_file_systems(
        monkeypatch, layout
    )  # the assembly holds a copy, so no link count keeps the object
    staged = assemble_bundle(
        layout, store, path=RENDER_PATH, kind=BundleKind.renders, files={}, binaries={"arm.stl": STL_SHA}
    )
    assert layout.object_file(STL_SHA).stat().st_nlink == 1

    before = collect(layout)
    publish_bundle(layout, staged)
    published = collect(layout)
    shutil.rmtree(layout.root / RENDER_PATH)
    discarded = collect(layout)

    assert [r.removed for r in (before, published, discarded)] == [(), (), (STL_SHA,)]


def test_an_object_that_a_put_or_a_link_touches_after_the_scan_is_not_removed(
    layout: ProjectLayout, store: FilesystemObjectStore, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put_aged(store, layout, work, ORPHAN)
    put_aged(store, layout, work, STL)
    real = collection._stored_objects

    def scanned_then_touched(scanned: ProjectLayout) -> dict[str, os.stat_result]:
        stored = real(scanned)
        store.put(work / ORPHAN_SHA)  # a publisher's put of the same bytes, after the scan
        os.link(scanned.object_file(STL_SHA), work / "second-name")  # and a link
        return stored

    monkeypatch.setattr(collection, "_stored_objects", scanned_then_touched)

    result = collect(layout)

    assert (result.removed, objects_in(layout)) == ((), sorted([ORPHAN_SHA, STL_SHA]))
