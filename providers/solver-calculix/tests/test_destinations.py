# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a ``solver/mesh`` destination names on disk (``destinations``; design-v8.7 §6 Static analysis; M3.15).

``test_mesh.py`` drives the provider on this host's volume, where Linux's tell names apart by case and skip its case
tests. These run the same comparison with the fold a volume that ignores case gives, on any host, and probe this
host's own volume."""

from __future__ import annotations

import os
from pathlib import Path

from benchhand_solver_calculix.destinations import Fold, Folders, place, probe


def _caseless(folder: str) -> Fold:
    """What :func:`probe` gives for a volume that ignores case, without asking one."""
    return str.casefold


def _cased(folder: str) -> Fold:
    """What :func:`probe` gives for a volume that tells names apart by case, as Linux's do."""
    return lambda name: name


def test_two_new_names_in_other_capitals_are_one_file_on_a_volume_that_ignores_case(tmp_path: Path) -> None:
    folders = Folders(_caseless)
    first, second = (place(str(tmp_path), name, folders) for name in ("Result", "result"))
    assert first.entry == second.entry
    nested = [place(str(tmp_path), name, folders) for name in ("Sub/beam.msh", "sub/beam.msh", "sub")]
    assert nested[0].entry == nested[1].entry
    assert nested[2].entry <= nested[0].within


def test_two_new_names_in_other_capitals_are_two_files_on_a_volume_that_tells_them_apart(
    tmp_path: Path,
) -> None:
    folders = Folders(_cased)
    first, second = (place(str(tmp_path), name, folders) for name in ("Result", "result"))
    assert first.entry.isdisjoint(second.entry)


def test_an_existing_entry_is_named_by_its_inode_through_a_link_of_its_folder_and_as_a_hard_link(
    tmp_path: Path,
) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "result").write_bytes(b"kept")
    os.symlink("real", tmp_path / "alias")
    os.link(tmp_path / "real" / "result", tmp_path / "other")
    folders = Folders()
    places = [place(str(tmp_path), name, folders) for name in ("real/result", "alias/result", "other")]
    assert places[0].entry == places[1].entry == places[2].entry


def test_the_probe_asks_each_folder_once_and_leaves_nothing_behind(tmp_path: Path) -> None:
    asked: list[str] = []

    def counting(folder: str) -> Fold:
        asked.append(folder)
        return probe(folder)

    folders = Folders(counting)
    for name in ("a", "b", "c/d"):
        place(str(tmp_path), name, folders)
    assert asked == [str(tmp_path)]
    assert list(tmp_path.iterdir()) == []
