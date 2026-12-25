# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet part's key in the part cache (design-v8.7 §9 Part cache, §14 M3.25; bead bhn-ni4ib.26).

A sheet part's key holds ``sheet-flatmat``'s environment key and the sheet plugin's roles, ``cut/<PN>.dxf`` and
``cut/<PN>.bends.json``. The ``sheet-bracket`` fixture is staged as a job stages it, its request comes from
``part_stages``, and the entry the cache stores holds the unfold's files: a second build after a ``spec.md`` change
finds the entry, and a ``sheet-flatmat`` environment that changed, or a plugin that did, doesn't."""

from __future__ import annotations

import dataclasses
import shutil
from collections.abc import Sequence
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts.models.provider.protocol_schema import KernelPartRequest
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from benchhand_core.kernel.keys import Runtime
from benchhand_core.kernel.part_cache import CachedOutput, Hit, KernelResult, Miss, PartCache, lookup, store
from benchhand_core.kernel.part_key import KeyInputs, key_document, part_key
from benchhand_core.kernel.part_plan import part_stages
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.process.run import planned_outputs
from benchhand_core.process.sheet import SheetPlugin
from benchhand_core.project.store import Store, find_store
from process.sheet_support import FIXTURES, part_of

PN = "BRK-0001"
ROLES = ["cut/BRK-0001.bends.json", "cut/BRK-0001.dxf", "features", "glb", "step"]
FLATMAT = "a" * 64
GIVEN = KeyInputs(
    runtime=Runtime("kernel-cadquery", "c" * 64),
    benchhand_version="0.9.0",
    plugin=SheetPlugin(),
    planned=planned_outputs(ProcessRegistry.of(SheetPlugin()), {PN: part_of("sheet-bracket").file}),
    solver=None,
    sheet=FLATMAT,
    exporter=None,
)


@pytest.fixture
def source(tmp_path: Path) -> Path:
    staged = tmp_path / "source"
    shutil.copytree(FIXTURES / "sheet-bracket", staged)
    return staged


def _request(source: Path) -> KernelPartRequest:
    found = part_stages(source, {}, source.parent / "out", parts=[PN], make_folders=False)
    assert not found.findings, found.findings
    (stage,) = found.stages.values()
    (request,) = stage.parts
    return request


def _document(source: Path, given: KeyInputs = GIVEN) -> PartKeyDocument:
    found = key_document(source, _request(source), given)
    assert found is not None
    return found


def _cache(into: Path) -> PartCache:
    pygit2.init_repository(str(into))
    found = find_store(into)
    assert isinstance(found, Store)
    return PartCache.of(found, "01JH0000000000000000000000")


def _result(document: PartKeyDocument, roles: Sequence[str]) -> KernelResult:
    outputs = tuple(CachedOutput(role, role.replace("/", "-"), f"the {role}".encode()) for role in roles)
    return KernelResult(
        document,
        outputs,
        b"{}",
        True,
        True,
        "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
        "01JH0000000000000000000001",
    )


def test_a_sheet_parts_key_holds_the_flatmat_environment_and_the_plugins_files(source: Path) -> None:
    document = _document(source)
    assert document.sheet == FLATMAT
    assert document.outputs == ROLES
    assert document.processes == {"sheet": "0.1.0"}
    assert document.part["hints"] == {"punch": "straight-88", "die": "v12"}


def test_a_second_build_after_a_spec_change_reuses_the_unfold_from_the_part_cache(
    source: Path, tmp_path: Path
) -> None:
    cache = _cache(tmp_path / "repo")
    first = _document(source)
    store(cache, _result(first, first.outputs))

    (source / "spec.md").write_text("The bracket carries the lamp's arm, now 2 kg.\n")
    second = _document(source)

    assert part_key(second) == part_key(first)
    found = lookup(cache, second)
    assert isinstance(found, Hit)
    assert sorted(row.role for row, _ in found.outputs) == ROLES


def test_a_sheet_flatmat_version_bump_misses_the_cache(source: Path, tmp_path: Path) -> None:
    cache = _cache(tmp_path / "repo")
    first = _document(source)
    store(cache, _result(first, first.outputs))

    bumped = _document(source, dataclasses.replace(GIVEN, sheet="b" * 64))

    assert part_key(bumped) != part_key(first)
    assert lookup(cache, bumped) == Miss()


def test_a_plugin_version_bump_or_a_thinner_sheet_misses_the_cache(source: Path, tmp_path: Path) -> None:
    cache = _cache(tmp_path / "repo")
    first = _document(source)
    store(cache, _result(first, first.outputs))

    plugin = dataclasses.replace(SheetPlugin(), version="0.1.1")
    assert lookup(cache, _document(source, dataclasses.replace(GIVEN, plugin=plugin))) == Miss()

    path = source / "parts/BRK-0001/part.toml"
    path.write_text(path.read_text().replace("thickness = 2.0", "thickness = 1.5"))
    assert lookup(cache, _document(source)) == Miss()


def test_a_sheet_part_without_the_flatmat_environment_key_has_no_key(source: Path) -> None:
    assert key_document(source, _request(source), dataclasses.replace(GIVEN, sheet=None)) is None
