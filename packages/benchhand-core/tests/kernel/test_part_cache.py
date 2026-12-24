# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part cache's store, lookup and verification (design-v8.7 §9 Part cache, §14 M3.9; bead bhn-ni4ib.39).

Entries are stored and read in a real repository's common dir, ``<C>/part-cache/<key>/``. A hit is used only when
every byte it gives verifies against the sha256 and size its entry records; any mismatch is a miss, never credit."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from benchhand_core.kernel.part_cache import (
    ENTRY_DAMAGED,
    CachedOutput,
    Hit,
    KernelResult,
    Miss,
    PartCache,
    lookup,
    store,
)
from benchhand_core.kernel.part_key import part_key
from benchhand_core.project.store import Store, find_store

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
    "runtime": "c" * 64,
    "processes": {"fdm": "0.1.0"},
    "benchhand_version": "0.9.0",
}


def _document(**changes: Any) -> PartKeyDocument:
    return PartKeyDocument.model_validate({**DOCUMENT, **changes})


def _result(
    document: PartKeyDocument | None = None, *, valid: bool = True, step: bytes = STEP
) -> KernelResult:
    return KernelResult(
        document=document or _document(),
        outputs=(CachedOutput("step", "part.step", step), CachedOutput("glb", "part.glb", GLB)),
        measurements=MEASUREMENTS,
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

    assert store(cache, _result(step=STEP + b"another build\n")).outcome == "kept"
    kept = lookup(cache, _document())
    assert isinstance(kept, Hit)
    assert kept.outputs[0][1] == STEP
    assert sorted(each.name for each in cache.folder.iterdir()) == [key]


def test_a_result_with_an_empty_output_is_refused_and_stores_nothing(cache: PartCache) -> None:
    with pytest.raises(ValueError, match="no part-cache entry holds this result"):
        store(cache, _result(step=b""))
    assert not cache.folder.exists() or list(cache.folder.iterdir()) == []
