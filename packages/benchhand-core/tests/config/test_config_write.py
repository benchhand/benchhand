# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``config.write``: one key of a ``benchhand.toml`` changes, and every other byte stays (spec 009, FR-075)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from benchhand_core.config.write import ConfigWriteRefusedError, append_to_list, set_key

COMMENTED = (
    "# benchhand settings\n"
    "# kept by hand\n"
    "\n"
    "[limits]  # the limits\n"
    "# the first limit\n"
    "first = 1  # inline one\n"
    "second = 2   # inline two\n"
    "\n"
    "[providers]\n"
    "# who may run\n"
    'select = ["alpha"]  # chosen\n'
    'other = "x"\n'
)


def _write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode())
    return path


def test_set_key_changes_one_value_and_keeps_every_other_byte(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)
    set_key(path, "limits", "first", 5)
    assert path.read_bytes() == COMMENTED.replace("first = 1", "first = 5").encode()


def test_set_key_adds_a_new_key_at_the_end_of_its_table(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)
    set_key(path, "limits", "third", 3)
    assert (
        path.read_bytes()
        == COMMENTED.replace("second = 2   # inline two\n", "second = 2   # inline two\nthird = 3\n").encode()
    )


def test_append_to_list_adds_one_item_and_keeps_every_other_byte(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)
    append_to_list(path, "providers", "select", "beta")
    assert path.read_bytes() == COMMENTED.replace('["alpha"]', '["alpha", "beta"]').encode()


def test_a_crlf_file_keeps_its_line_ends(tmp_path: Path) -> None:
    text = "# header\r\n[limits]\r\nfirst = 1 # one\r\n"
    path = _write(tmp_path / "benchhand.toml", text)
    set_key(path, "limits", "first", 2)
    assert path.read_bytes() == b"# header\r\n[limits]\r\nfirst = 2 # one\r\n"


def test_a_missing_file_and_folder_are_created(tmp_path: Path) -> None:
    path = tmp_path / "config" / "benchhand.toml"
    set_key(path, "limits", "first", 7)
    assert path.read_bytes() == b"[limits]\nfirst = 7\n"


def test_a_missing_list_in_a_missing_file_is_created(tmp_path: Path) -> None:
    path = tmp_path / "benchhand.toml"
    append_to_list(path, "providers", "select", "alpha")
    assert path.read_bytes() == b'[providers]\nselect = ["alpha"]\n'


def test_a_missing_table_is_added_after_the_existing_ones(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)
    set_key(path, "extra", "name", "v")
    assert path.read_bytes() == (COMMENTED + '\n[extra]\nname = "v"\n').encode()


def test_a_missing_nested_table_is_written_as_one_header(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", "a = 1\n")
    set_key(path, "outer.inner", "k", True)
    assert path.read_bytes() == b"a = 1\n\n[outer.inner]\nk = true\n"


@pytest.mark.parametrize("make", ["link", "dangling-link", "folder"])
def test_a_target_that_is_not_a_regular_file_is_refused_and_nothing_is_written(
    tmp_path: Path, make: str
) -> None:
    real = _write(tmp_path / "real.toml", COMMENTED)
    path = tmp_path / "benchhand.toml"
    if make == "link":
        path.symlink_to(real)
    elif make == "dangling-link":
        path.symlink_to(tmp_path / "nowhere.toml")
    else:
        path.mkdir()
    before = sorted(entry.name for entry in tmp_path.iterdir())
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 5)
    assert (refused.value.finding.code, refused.value.finding.message) == (
        "settings.unreadable",
        "benchhand.toml: isn't a regular file, so nothing is written",
    )
    assert real.read_bytes() == COMMENTED.encode()
    assert sorted(entry.name for entry in tmp_path.iterdir()) == before
    assert path.is_symlink() == (make != "folder")


def test_a_write_that_fails_before_the_rename_leaves_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)

    def interrupted(source: object, target: object) -> None:
        raise OSError("interrupted before the rename")

    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(OSError, match="interrupted before the rename"):
        set_key(path, "limits", "first", 5)
    assert path.read_bytes() == COMMENTED.encode()
    assert [entry.name for entry in tmp_path.iterdir()] == ["benchhand.toml"]


def test_a_file_that_is_not_valid_toml_is_refused_and_left_as_it_was(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", "[limits\nfirst = 1\n")
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 5)
    assert refused.value.finding.code == "settings.parse_error"
    assert path.read_bytes() == b"[limits\nfirst = 1\n"


def test_a_file_that_is_not_utf8_is_refused_and_left_as_it_was(tmp_path: Path) -> None:
    path = tmp_path / "benchhand.toml"
    path.write_bytes(b'name = "\xff"\n')
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 5)
    assert refused.value.finding.code == "settings.unreadable"
    assert path.read_bytes() == b'name = "\xff"\n'


def test_a_table_name_that_holds_a_value_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", "limits = 3\n")
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 5)
    assert (refused.value.finding.code, refused.value.finding.message) == (
        "settings.invalid_value",
        "benchhand.toml: limits isn't a table, so nothing is written",
    )
    assert path.read_bytes() == b"limits = 3\n"


def test_append_to_a_key_that_is_not_a_list_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        append_to_list(path, "providers", "other", "beta")
    assert refused.value.finding.message == "benchhand.toml: other isn't a list, so nothing is written"
    assert path.read_bytes() == COMMENTED.encode()
