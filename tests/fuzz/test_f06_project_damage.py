# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F6 tree damage over the project TOML loaders (bead bhn-yxm1r.4, M1.4, INV-9; ports
``test_f06_tree_damage.py``; spec 017 FR-032, FR-034, FR-036).

The matrix crosses every damage with every project file kind, and the split-out assembly file. A damage truncates a
file inside its first value, empties it, replaces it with a folder or a FIFO, or replaces it with a link out of the
project. Every loader runs on the damaged project: the loader of the damaged kind returns the one named finding that
the damage gives, every other loader still loads its own file to a model, none raises, and none writes to the
project or to what the link leads to. A generated cell then truncates each kind's file at any offset: a prefix may
still be a valid file, so it only has to load to a model or give a named finding. The valid files are the M1.3
fixtures, which stand in for ``lamp-fdm``'s until M1.5 lands it."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from project_fuzz_support import (
    BY_NAME,
    DAMAGEABLE,
    KIND_NAMES,
    KINDS,
    Kind,
    check_loaded,
    plant,
    snapshot,
    write,
)

pytestmark = pytest.mark.fuzz

DAMAGES = ["truncate", "empty", "directory", "link-out", "fifo"]
CODE_OF = {
    "truncate": "save.invalid",
    "empty": "record.empty",
    "directory": "record.path_refused",
    "link-out": "record.path_refused",
    "fifo": "record.path_refused",
}
"""The one finding code each damage gives, literally: a first value cut short is a TOML parse error, a file of no
bytes is empty, and a folder, a FIFO and a link out of the project aren't regular files inside it."""


@pytest.fixture(scope="module")
def seed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A project folder holding a valid file of every kind, planted once and copied for each case."""
    root = tmp_path_factory.mktemp("f06-seed") / "project"
    plant(root)
    return root


def cut_inside_the_first_value(data: bytes) -> int:
    """The offset just after the ``=`` of the first line that isn't a comment or blank, so the file stops where a
    value is due."""
    offset = 0
    for line in data.splitlines(keepends=True):
        if line.strip() and not line.lstrip().startswith(b"#") and b"=" in line:
            return offset + line.index(b"=") + 1
        offset += len(line)
    raise AssertionError("a valid file has a key")


def damage(root: Path, spec: Kind, how: str, outside: Path) -> None:
    target = root / spec.relative
    data = target.read_bytes()
    if how == "truncate":
        target.write_bytes(data[: cut_inside_the_first_value(data)])
        return
    if how == "empty":
        target.write_bytes(b"")
        return
    target.unlink()
    if how == "directory":
        target.mkdir()
    elif how == "link-out":
        target.symlink_to(outside)
    else:
        os.mkfifo(target)


def project_of(seed: Path, tmp_path: Path) -> tuple[Path, Path]:
    """A fresh copy of the seed project, and a file of the same tmp folder outside it that a link may lead to."""
    root = tmp_path / "project"
    shutil.copytree(seed, root)
    outside = tmp_path / "outside.toml"
    outside.write_text('title = "outside the project"\n', encoding="utf-8")
    return root, outside


@pytest.mark.parametrize("how", DAMAGES)
@pytest.mark.parametrize("kind", [spec.name for spec in DAMAGEABLE])
def test_f06_matrix_names_the_damage_in_the_one_damaged_file_and_writes_nothing(
    seed: Path, tmp_path: Path, kind: str, how: str
) -> None:
    spec = BY_NAME.get(kind) or next(each for each in DAMAGEABLE if each.name == kind)
    root, outside = project_of(seed, tmp_path)
    damage(root, spec, how, outside)
    before = snapshot(root, tmp_path)

    loaded = {each.name: each.load(root) for each in KINDS}

    assert snapshot(root, tmp_path) == before
    for name, result in loaded.items():
        check_loaded(result)
        damaged = name == spec.name or (name == "assembly" and spec.name == "assembly-split")
        code = spec.code_for(how, CODE_OF[how])
        if damaged and code is not None:
            assert result.model is None
            assert {finding.code for finding in result.findings} == {code}, (name, result.findings)
            assert {finding.path for finding in result.findings} == {spec.relative}
        else:
            assert result.findings == ()
            assert result.model is not None


@pytest.mark.parametrize("kind", KIND_NAMES)
def test_f06_a_kind_with_its_file_absent_is_record_missing(seed: Path, tmp_path: Path, kind: str) -> None:
    spec = BY_NAME[kind]
    root, _ = project_of(seed, tmp_path)
    (root / spec.relative).unlink()
    (root / "assembly" / "arm.toml").unlink()  # an assembly of split files alone is valid, so none is left

    result = spec.load(root)

    check_loaded(result)
    assert {finding.code for finding in result.findings} == ({spec.missing_code} - {None})


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("kind", KIND_NAMES)
def test_f06_truncation_at_any_offset_loads_or_is_named_and_writes_nothing(
    seed: Path, tmp_path_factory: pytest.TempPathFactory, kind: str
) -> None:
    spec = BY_NAME[kind]
    root = tmp_path_factory.mktemp("f06-cell") / "project"
    shutil.copytree(seed, root)
    size = len((root / spec.relative).read_bytes())

    @given(st.integers(0, size))
    def run(offset: int) -> None:
        write(root, spec, (seed / spec.relative).read_bytes()[:offset])
        before = snapshot(root)
        result = spec.load(root)
        check_loaded(result)
        assert snapshot(root) == before

    run()


def test_the_matrix_lists_every_kind_and_every_damage() -> None:
    assert KIND_NAMES == [
        "part",
        "requirements",
        "materials",
        "interfaces",
        "machines",
        "flow",
        "assembly",
        "decision",
        "config",
    ]
    assert DAMAGES == ["truncate", "empty", "directory", "link-out", "fifo"]
