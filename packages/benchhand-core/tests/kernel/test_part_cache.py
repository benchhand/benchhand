# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part cache's store, lookup, verification and eviction (design-v8.7 §9 Part cache, §14 M3.9 and M3.10; beads
bhn-ni4ib.39 and bhn-ni4ib.11).

Entries are stored and read in a real repository's common dir, ``<C>/part-cache/<key>/``. A hit is used only when
every byte it gives verifies against the sha256 and size its entry records; any mismatch is a miss, never credit. A
kill stops a forked store with ``SIGKILL`` at a named pause point (WB27, WB28)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
import signal
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from benchhand_core.kernel import reuse
from benchhand_core.kernel.part_cache import (
    ENTRY_DAMAGED,
    CachedOutput,
    Evicted,
    Hit,
    KernelResult,
    Miss,
    PartCache,
    evict,
    lookup,
    store,
)
from benchhand_core.kernel.part_key import part_key
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, pause, signal_file
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage.inside import LinkedFolderError
from pause_support import wait_until_ready

ENTRY = "https://benchhand.dev/contracts/store/part-cache-entry.schema.json"
PROJECT_ID = "01JH0000000000000000000000"
COMMIT = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
JOB = "01JH0000000000000000000001"
STEP = b"ISO-10303-21; the STEP of LMP-0004\n"
GLB = b"glTF the mesh of LMP-0004"
MEASUREMENTS = b'{"volume_mm3": 12.5}'
DOCUMENT: dict[str, Any] = {
    "schema": "benchhand.part-key/1",
    "pn": "LMP-0004",
    "request": {"pn": "LMP-0004", "kernel": "cadquery", "expectedSolids": 1, "parameters": {"cap_wall": 3.0}},
    "files": {"parts/LMP-0004/model.py": "a" * 64},
    "part": {"material": "petg", "process": "fdm", "model": "model.py", "parameters": {"cap_wall": 3.0}},
    "inputs": {},
    "outputs": ["glb", "step"],
    "runtime_key": "c" * 64,
    "processes": {"fdm": "0.1.0"},
    "benchhand_version": "0.9.0",
}


def _document(**changes: Any) -> PartKeyDocument:
    return PartKeyDocument.model_validate({**DOCUMENT, **changes})


def _result(
    document: PartKeyDocument | None = None,
    *,
    valid: bool = True,
    step: bytes = STEP,
    glb: bytes = GLB,
    measurements: bytes = MEASUREMENTS,
) -> KernelResult:
    return KernelResult(
        document=document or _document(),
        outputs=(CachedOutput("step", "part.step", step), CachedOutput("glb", "part.glb", glb)),
        measurements=measurements,
        readback_valid=valid,
        solids_match=True,
        version_commit=COMMIT,
        job=JOB,
    )


@pytest.fixture
def cache(tmp_path: Path) -> PartCache:
    pygit2.init_repository(str(tmp_path / "repo"))
    found = find_store(tmp_path / "repo")
    assert isinstance(found, Store)
    return PartCache.of(found, PROJECT_ID)


def test_a_stored_part_is_found_and_gives_exactly_the_bytes_it_verified(cache: PartCache) -> None:
    stored = store(cache, _result())

    assert stored.outcome == "stored"
    assert stored.key == part_key(_document())
    folder = cache.folder / stored.key
    assert cache.folder == cache.common_dir / "benchhand" / PROJECT_ID / "part-cache"
    assert sorted(each.name for each in folder.iterdir()) == ["entry.json", "measurements.json", "outputs"]
    entry = json.loads((folder / "entry.json").read_bytes())
    assert violations(ENTRY, entry) == []
    assert entry["outputs"] == [
        {
            "role": "step",
            "path": "outputs/part.step",
            "sha256": hashlib.sha256(STEP).hexdigest(),
            "size": len(STEP),
        },
        {
            "role": "glb",
            "path": "outputs/part.glb",
            "sha256": hashlib.sha256(GLB).hexdigest(),
            "size": len(GLB),
        },
    ]
    found = lookup(cache, _document())
    assert isinstance(found, Hit)
    assert [(row.role, data) for row, data in found.outputs] == [("step", STEP), ("glb", GLB)]
    assert found.measurements == MEASUREMENTS
    assert found.entry.made_by.version_commit == COMMIT


def test_a_part_with_no_entry_misses_without_a_finding(cache: PartCache) -> None:
    assert lookup(cache, _document()) == Miss()


def test_a_key_document_with_a_changed_input_misses_the_stored_entry(cache: PartCache) -> None:
    store(cache, _result())

    changed = _document(files={"parts/LMP-0004/model.py": "b" * 64})
    assert lookup(cache, changed) == Miss()


def _overwrite_step(folder: Path) -> None:
    (folder / "outputs/part.step").write_bytes(STEP.replace(b"LMP", b"XYZ"))


def _truncate_glb(folder: Path) -> None:
    (folder / "outputs/part.glb").write_bytes(GLB[:-1])


def _remove_step(folder: Path) -> None:
    (folder / "outputs/part.step").unlink()


def _change_measurements(folder: Path) -> None:
    (folder / "measurements.json").write_bytes(b'{"volume_mm3": 99.0}')


def _link_step(folder: Path) -> None:
    (folder / "same.step").write_bytes(STEP)
    (folder / "outputs/part.step").unlink()
    os.symlink(folder / "same.step", folder / "outputs/part.step")


def _garble_entry(folder: Path) -> None:
    (folder / "entry.json").write_bytes(b"{not json")


def _rewrite_entry(folder: Path, change: Callable[[dict[str, Any]], None]) -> None:
    entry = json.loads((folder / "entry.json").read_bytes())
    change(entry)
    (folder / "entry.json").write_bytes(json.dumps(entry).encode())


def _drop_step(folder: Path) -> None:
    _rewrite_entry(
        folder, lambda entry: entry.update(outputs=[r for r in entry["outputs"] if r["role"] != "step"])
    )
    (folder / "outputs/part.step").unlink()


def _repeat_glb(folder: Path) -> None:
    def change(entry: dict[str, Any]) -> None:
        (glb,) = (row for row in entry["outputs"] if row["role"] == "glb")
        entry["outputs"] = [glb, {**glb, "role": "step"}]

    _rewrite_entry(folder, change)


def _fifo_step(folder: Path) -> None:
    (folder / "outputs/part.step").unlink()
    os.mkfifo(folder / "outputs/part.step")


def _swap_key_document(folder: Path) -> None:
    entry = json.loads((folder / "entry.json").read_bytes())
    entry["key_document"]["request"]["parameters"]["cap_wall"] = 3.2
    (folder / "entry.json").write_bytes(json.dumps(entry).encode())


DAMAGE: dict[str, Callable[[Path], None]] = {
    "an output overwritten with other bytes": _overwrite_step,
    "an output truncated": _truncate_glb,
    "an output removed": _remove_step,
    "measurements.json changed": _change_measurements,
    "an output replaced by a link to the same bytes": _link_step,
    "entry.json unreadable": _garble_entry,
    "entry.json of another key document": _swap_key_document,
    "the STEP row and file removed, the GLB intact": _drop_step,
    "the GLB listed again as the STEP": _repeat_glb,
    "an output replaced by a FIFO": _fifo_step,
}


@pytest.mark.parametrize("damage", DAMAGE.values(), ids=DAMAGE.keys())
def test_an_entry_whose_bytes_dont_verify_is_a_miss_never_credit(
    cache: PartCache, damage: Callable[[Path], None]
) -> None:
    key = store(cache, _result()).key
    damage(cache.folder / key)

    found = lookup(cache, _document())

    assert isinstance(found, Miss)
    assert found.finding is not None
    assert (found.finding.code, found.finding.subject, found.finding.path) == (
        ENTRY_DAMAGED,
        "LMP-0004",
        f"part-cache/{key}",
    )


def test_an_entry_whose_read_back_failed_is_a_miss(cache: PartCache) -> None:
    store(cache, _result(valid=False))

    found = lookup(cache, _document())

    assert isinstance(found, Miss)
    assert found.finding is not None
    assert found.finding.code == ENTRY_DAMAGED


def test_a_store_over_a_damaged_entry_replaces_it_and_over_a_sound_one_keeps_it(cache: PartCache) -> None:
    key = store(cache, _result()).key
    _overwrite_step(cache.folder / key)

    assert store(cache, _result()).outcome == "replaced"
    replaced = lookup(cache, _document())
    assert isinstance(replaced, Hit)
    assert replaced.outputs[0][1] == STEP

    assert store(cache, _result()).outcome == "kept"
    kept = lookup(cache, _document())
    assert isinstance(kept, Hit)
    assert kept.outputs[0][1] == STEP
    assert sorted(each.name for each in cache.folder.iterdir()) == [key]


def test_a_result_with_an_empty_output_is_refused_and_stores_nothing(cache: PartCache) -> None:
    with pytest.raises(ValueError, match="no part-cache entry holds this result"):
        store(cache, _result(step=b""))
    assert not cache.folder.exists() or list(cache.folder.iterdir()) == []


def test_a_linked_cache_root_is_refused_without_touching_its_target(cache: PartCache, tmp_path: Path) -> None:
    key = part_key(_document())
    target = tmp_path / "elsewhere"
    (target / key).mkdir(parents=True)
    (target / key / "keep.txt").write_bytes(b"not the cache's\n")
    cache.folder.parent.mkdir(parents=True)
    os.symlink(target, cache.folder)

    found = lookup(cache, _document())
    with pytest.raises(LinkedFolderError):
        store(cache, _result())

    assert isinstance(found, Miss)
    assert found.finding is not None
    assert found.finding.code == ENTRY_DAMAGED
    assert sorted(str(each.relative_to(target)) for each in target.rglob("*")) == [key, f"{key}/keep.txt"]
    assert (target / key / "keep.txt").read_bytes() == b"not the cache's\n"


def test_signed_zero_parameter_change_misses_the_cache(cache: PartCache) -> None:
    def offset(value: float) -> PartKeyDocument:
        request = {**DOCUMENT["request"], "parameters": {"cap_wall": 3.0, "offset": value}}
        return _document(request=request)

    store(cache, _result(offset(-0.0)))

    assert isinstance(lookup(cache, offset(-0.0)), Hit)
    assert lookup(cache, offset(0.0)) == Miss()


def test_an_integer_and_a_float_of_one_value_are_different_keys(cache: PartCache) -> None:
    store(cache, _result(_document(part={**DOCUMENT["part"], "parameters": {"cap_wall": 3}})))

    assert isinstance(lookup(cache, _document(part={**DOCUMENT["part"], "parameters": {"cap_wall": 3}})), Hit)
    assert lookup(cache, _document()) == Miss()


def _set(path: str, value: object) -> Callable[[dict[str, Any]], None]:
    def change(entry: dict[str, Any]) -> None:
        *parents, name = path.split(".")
        at: Any = entry
        for each in parents:
            at = at[int(each)] if isinstance(at, list) else at[each]
        at[name] = value

    return change


INVALID: dict[str, Callable[[dict[str, Any]], None]] = {
    "readback.valid = 1": _set("readback.valid", 1),
    'reusable = "true"': _set("reusable", "true"),
    "size = true on a one-byte output": _set("outputs.1.size", True),
    "key_document.material = null": _set("key_document.material", None),
}


@pytest.mark.parametrize("change", INVALID.values(), ids=INVALID.keys())
def test_schema_invalid_cache_metadata_is_a_damaged_miss(
    cache: PartCache, change: Callable[[dict[str, Any]], None]
) -> None:
    key = store(cache, _result(glb=b"g")).key
    assert isinstance(lookup(cache, _document()), Hit)
    _rewrite_entry(cache.folder / key, change)

    found = lookup(cache, _document())

    assert isinstance(found, Miss)
    assert found.finding is not None
    assert found.finding.code == ENTRY_DAMAGED


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_a_number_that_isnt_finite_has_no_key_and_misses(cache: PartCache, value: float) -> None:
    unkeyed = _document(request={**DOCUMENT["request"], "parameters": {"cap_wall": value}})

    with pytest.raises(ValueError, match="isn't finite"):
        part_key(unkeyed)
    assert lookup(cache, unkeyed) == Miss()


def test_a_result_whose_outputs_arent_the_planned_roles_is_refused(cache: PartCache) -> None:
    result = _result()
    missing_glb = dataclasses.replace(result, outputs=result.outputs[:1])

    with pytest.raises(ValueError, match="holds the roles glb, step"):
        store(cache, missing_glb)


OTHER: dict[str, Callable[[], KernelResult]] = {
    "equal outputs and other measurements": lambda: _result(measurements=b'{"volume_mm3": 13.0}'),
    "another STEP and equal measurements": lambda: _result(step=STEP + b"another build\n"),
}


@pytest.mark.parametrize("other", OTHER.values(), ids=OTHER.keys())
def test_a_second_store_of_a_key_with_other_results_keeps_the_first_entry_and_marks_it_not_reusable(
    cache: PartCache, other: Callable[[], KernelResult]
) -> None:
    key = store(cache, _result()).key

    second = store(cache, other())

    assert (second.key, second.outcome) == (key, "conflict")
    entry = json.loads((cache.folder / key / "entry.json").read_bytes())
    assert violations(ENTRY, entry) == []
    assert entry["reusable"] is False
    assert (cache.folder / key / "outputs/part.step").read_bytes() == STEP
    assert (cache.folder / key / "measurements.json").read_bytes() == MEASUREMENTS
    assert lookup(cache, _document()) == Miss()
    assert store(cache, _result()).outcome == "kept"
    assert lookup(cache, _document()) == Miss()
    assert sorted(os.listdir(cache.folder)) == [key]


def test_a_second_store_of_a_key_with_equal_results_keeps_the_first_entry_reusable(cache: PartCache) -> None:
    key = store(cache, _result()).key
    before = (cache.folder / key / "entry.json").read_bytes()

    assert store(cache, _result()).outcome == "kept"

    assert (cache.folder / key / "entry.json").read_bytes() == before
    assert isinstance(lookup(cache, _document()), Hit)


def _keyed(n: int, pn: str = "LMP-0004") -> PartKeyDocument:
    """The key document of the ``n``-th version of ``pn``'s model."""
    return _document(
        pn=pn, request={**DOCUMENT["request"], "pn": pn}, files={f"parts/{pn}/model.py": f"{n:064x}"}
    )


def _aged(folder: Path, day: int) -> None:
    """Record the entry of ``folder`` stored on day ``day`` of December 2026."""
    _rewrite_entry(folder, _set("at", f"2026-12-{day:02d}T08:00:00.000Z"))


def test_eviction_keeps_the_five_newest_entries_of_each_part_number(cache: PartCache) -> None:
    keys = [store(cache, _result(_keyed(n))).key for n in range(7)]
    for n, key in enumerate(keys):
        _aged(cache.folder / key, 20 - n)  # the first stored is the newest: the order is by at
    lone = store(cache, _result(_keyed(0, "LMP-0001"))).key
    _aged(cache.folder / lone, 1)

    assert evict(cache, ["LMP-0001"]) == Evicted()
    evicted = evict(cache)

    assert (evicted.count, evicted.entries) == (2, tuple(sorted(keys[5:])))
    assert sorted(os.listdir(cache.folder)) == sorted([*keys[:5], lone])
    assert all(isinstance(lookup(cache, _keyed(n)), Hit) for n in range(5))
    assert evict(cache).count == 0


def test_a_damaged_entry_is_evicted_whatever_its_age(cache: PartCache) -> None:
    keys = [store(cache, _result(_keyed(n))).key for n in range(3)]
    for n, key in enumerate(keys):
        _aged(cache.folder / key, 10 + n)
    _overwrite_step(cache.folder / keys[2])  # the newest
    garbled = store(cache, _result(_keyed(0, "LMP-0001"))).key
    _garble_entry(cache.folder / garbled)  # whose part number no longer reads

    evicted = evict(cache, ["LMP-0004"])

    assert (evicted.count, evicted.entries) == (2, tuple(sorted([keys[2], garbled])))
    assert sorted(os.listdir(cache.folder)) == sorted(keys[:2])


def _killed_store(
    cache: PartCache, tmp_path: Path, point: str, run: Callable[[], object] | None = None
) -> None:
    """Run ``run``, by default a store of :func:`_result`, in a forked child and kill it with ``SIGKILL`` at the
    pause point ``point``."""
    pauses = tmp_path / f"pauses-{new_ulid()}"
    pauses.mkdir()
    pid = os.fork()
    if pid == 0:  # the child: store, and leave without any of pytest's cleanup
        try:
            os.environ[PAUSE_DIR] = str(pauses)
            os.environ[PAUSE_AT] = point
            if run is None:
                store(cache, _result())
            else:
                run()
        finally:
            os._exit(0)
    ready = signal_file(pauses, point, "ready")
    wait_until_ready(
        ready, lambda: bool(os.waitpid(pid, os.WNOHANG)[0]), lambda: f"the store left before {point}"
    )
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)


def test_wb27_a_store_killed_before_its_rename_leaves_no_entry_and_gc_sweeps_its_folder(
    cache: PartCache, tmp_path: Path
) -> None:
    _killed_store(cache, tmp_path, "cache.entry_written(LMP-0004)")
    (left,) = os.listdir(cache.folder)
    assert left.startswith(".store-")

    assert lookup(cache, _document()) == Miss()
    assert evict(cache, ["LMP-0004"]) == Evicted()  # a build's eviction sweeps nothing
    key = store(cache, _result()).key
    swept = evict(cache)

    assert (swept.swept, swept.count) == ((left,), 0)
    assert os.listdir(cache.folder) == [key]
    assert isinstance(lookup(cache, _document()), Hit)


def test_a_left_folder_removed_by_another_after_eviction_chose_it_is_no_sweep_of_its_own(
    cache: PartCache, tmp_path: Path
) -> None:
    """GR r1 P2 #4: eviction chose a crashed store's folder to sweep when something else removed it first. Eviction
    credits itself only with what it removed, so the folder is in neither ``swept`` nor ``failed``."""
    _killed_store(cache, tmp_path, "cache.entry_written(LMP-0004)")
    (left,) = os.listdir(cache.folder)

    def removed_by_another(point: str) -> None:
        if point == "cache.evict_selected":
            shutil.rmtree(cache.folder / left)

    with fault_hook(removed_by_another):
        found = evict(cache)

    assert found == Evicted()
    assert os.listdir(cache.folder) == []


def test_wb28_a_store_killed_after_its_rename_leaves_a_complete_entry(
    cache: PartCache, tmp_path: Path
) -> None:
    _killed_store(cache, tmp_path, "cache.renamed(LMP-0004)")

    found = lookup(cache, _document())

    assert isinstance(found, Hit)
    assert [data for _, data in found.outputs] == [STEP, GLB]
    assert os.listdir(cache.folder) == [part_key(_document())]
    assert evict(cache) == Evicted()


def test_gc_leaves_the_temporary_folder_of_a_store_that_runs(cache: PartCache) -> None:
    seen: list[Evicted] = []

    def during(point: str) -> None:
        if point == "cache.entry_written(LMP-0004)":
            seen.append(evict(cache))

    with fault_hook(during):
        stored = store(cache, _result())

    assert seen == [Evicted()]
    assert stored.outcome == "stored"
    assert isinstance(lookup(cache, _document()), Hit)


def test_wb30_an_entry_evicted_while_a_lookup_reads_it_is_a_miss(cache: PartCache) -> None:
    key = store(cache, _result()).key
    seen: list[Evicted] = []

    def during(point: str) -> None:
        if point == "cache.reading(LMP-0004)":
            seen.append(evict(cache, keep=0))

    with fault_hook(during):
        found = lookup(cache, _document())

    assert seen == [Evicted((key,))]
    assert isinstance(found, Miss)
    assert found.finding is not None
    assert found.finding.code == ENTRY_DAMAGED
    assert os.listdir(cache.folder) == []


OTHER_MEASUREMENTS = b'{"volume_mm3": 13.0}'


def test_an_entry_marked_not_reusable_while_a_lookup_verifies_it_is_a_miss(cache: PartCache) -> None:
    store(cache, _result())
    seen: list[str] = []

    def during(point: str) -> None:
        if point == "cache.verifying(LMP-0004)":  # entry.json read reusable, its files not yet hashed
            seen.append(store(cache, _result(measurements=OTHER_MEASUREMENTS)).outcome)

    with fault_hook(during):
        found = lookup(cache, _document())

    assert seen == ["conflict"]
    assert found == Miss()
    assert lookup(cache, _document()) == Miss()


def test_a_conflict_record_synced_before_a_lookups_final_reread_is_a_miss(
    cache: PartCache, tmp_path: Path
) -> None:
    store(cache, _result())
    other = _result(measurements=OTHER_MEASUREMENTS)
    seen: list[str] = []

    def during(point: str) -> None:
        if point == "cache.rechecking(LMP-0004)":  # files verified, entry.json not yet read again
            _killed_store(cache, tmp_path, "cache.conflict_pending(LMP-0004)", lambda: store(cache, other))
            seen.append(point)

    with fault_hook(during):
        found = lookup(cache, _document())

    assert seen == ["cache.rechecking(LMP-0004)"]
    assert found == Miss()


def test_a_conflict_marked_whole_while_a_lookup_reads_its_entry_again_is_a_miss(cache: PartCache) -> None:
    store(cache, _result())
    seen: list[str] = []

    def during(point: str) -> None:
        if point == "cache.rechecked(LMP-0004)":  # entry.json read again, the record not yet checked again
            seen.append(store(cache, _result(measurements=OTHER_MEASUREMENTS)).outcome)

    with fault_hook(during):
        found = lookup(cache, _document())

    assert seen == ["conflict"]
    assert found == Miss()


def test_a_store_killed_while_it_marks_a_conflict_leaves_a_miss_through_a_sweep_and_a_later_store(
    cache: PartCache, tmp_path: Path
) -> None:
    key = store(cache, _result()).key
    other = _result(measurements=OTHER_MEASUREMENTS)
    _killed_store(cache, tmp_path, "cache.conflict_pending(LMP-0004)", lambda: store(cache, other))

    assert lookup(cache, _document()) == Miss()
    swept = evict(cache)  # the killed store's folder, which held its results
    assert (swept.count, len(swept.swept), swept.failed) == (0, 1, ())
    assert lookup(cache, _document()) == Miss()
    assert store(cache, _result()).outcome == "kept"
    assert lookup(cache, _document()) == Miss()

    folder = cache.folder / key
    assert json.loads((folder / "entry.json").read_bytes())["reusable"] is False
    assert (folder / "outputs/part.step").read_bytes() == STEP
    assert (folder / "measurements.json").read_bytes() == MEASUREMENTS
    assert not (folder / ".conflict.json").exists()
    assert os.listdir(cache.folder) == [key]


def test_an_eviction_killed_after_its_first_unlink_leaves_a_plain_miss_and_a_folder_gc_sweeps(
    cache: PartCache, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = store(cache, _result()).key
    unlink = os.unlink

    def run() -> None:  # in the child: pause once eviction removed its first file
        def unlinked(*args: Any, **kwargs: Any) -> None:
            unlink(*args, **kwargs)
            pause("unlinked")

        monkeypatch.setattr(os, "unlink", unlinked)
        evict(cache, keep=0)

    _killed_store(cache, tmp_path, "unlinked", run)

    (left,) = os.listdir(cache.folder)
    assert left.startswith(".evict-")
    assert not (cache.folder / key).exists()
    assert lookup(cache, _document()) == Miss()
    assert evict(cache, ["LMP-0004"]) == Evicted(swept=(left,))
    assert os.listdir(cache.folder) == []


def test_a_damaged_entry_marked_not_reusable_is_evicted_and_spares_a_sound_older_one(
    cache: PartCache,
) -> None:
    keys = [store(cache, _result(_keyed(n))).key for n in range(6)]
    for n, key in enumerate(keys):
        _aged(cache.folder / key, 10 + n)
    assert store(cache, _result(_keyed(5), measurements=OTHER_MEASUREMENTS)).outcome == "conflict"
    _remove_step(cache.folder / keys[5])  # the newest

    evicted = evict(cache, ["LMP-0004"])

    assert evicted.entries == (keys[5],)
    assert sorted(os.listdir(cache.folder)) == sorted(keys[:5])


@pytest.mark.parametrize(
    "at", ["2026-12-31T23:59:60.000Z", "2026-02-30T08:00:00.000Z"], ids=["a leap second", "30 February"]
)
def test_an_entry_whose_at_names_no_instant_is_evicted_as_damaged_and_never_stops_a_build(
    cache: PartCache, at: str
) -> None:
    keys = [store(cache, _result(_keyed(n))).key for n in range(2)]
    _rewrite_entry(cache.folder / keys[0], _set("at", at))
    assert violations(ENTRY, json.loads((cache.folder / keys[0] / "entry.json").read_bytes())) == []

    assert reuse.evicted(cache, ["LMP-0004"]) is None  # the build's eviction

    assert os.listdir(cache.folder) == [keys[1]]


@pytest.mark.skipif(os.geteuid() == 0, reason="root removes a file from a folder it may not write")
def test_an_eviction_that_cant_remove_a_folder_whole_counts_what_left_the_key_and_reports_the_rest(
    cache: PartCache,
) -> None:
    key = store(cache, _result()).key
    (cache.folder / key / "outputs").chmod(0o500)
    try:
        evicted = evict(cache, keep=0)
        (hidden,) = os.listdir(cache.folder)
        failed = reuse.evicted(cache, ["LMP-0004"])
    finally:
        for each in cache.folder.glob("*/outputs"):
            each.chmod(0o700)

    assert hidden.startswith(".evict-")
    assert evicted == Evicted(entries=(key,), failed=(hidden,))
    assert lookup(cache, _document()) == Miss()
    assert failed is not None
    assert (failed.code, failed.severity.value) == ("cache.evict_failed", "warning")
    assert evict(cache, ["LMP-0004"]) == Evicted(swept=(hidden,))
    assert os.listdir(cache.folder) == []
