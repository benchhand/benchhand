# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The no-replace rename of a one-path write's install and a slot's put-back (bead bhn-gp6tx.3) [FI-1]."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_core.project import noreplace
from benchhand_core.project.noreplace import rename_new


@pytest.mark.parametrize("taken", ["file", "empty-folder"])
def test_a_rename_onto_a_taken_name_keeps_both_and_one_onto_a_free_name_moves(
    tmp_path: Path, taken: str
) -> None:
    source = tmp_path / "goal"
    source.write_bytes(b"goal")
    target = tmp_path / "spec.md"
    if taken == "file":
        target.write_bytes(b"editor")
    else:
        target.mkdir()

    with pytest.raises(FileExistsError):
        rename_new(source, target)
    moved = rename_new(source, tmp_path / "free.md")

    if taken == "file":
        assert target.read_bytes() == b"editor"
    else:
        assert list(target.iterdir()) == []
    assert moved is True
    assert not source.exists()
    assert (tmp_path / "free.md").read_bytes() == b"goal"


def test_a_system_without_the_call_moves_nothing_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "goal"
    source.write_bytes(b"goal")
    monkeypatch.setattr(noreplace, "_load", lambda: None)

    assert rename_new(source, tmp_path / "spec.md") is False
    assert source.read_bytes() == b"goal"
    assert not (tmp_path / "spec.md").exists()
