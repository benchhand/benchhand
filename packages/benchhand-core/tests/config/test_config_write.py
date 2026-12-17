# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``config.write``: one key of a ``benchhand.toml`` changes, and every other byte stays (spec 009, FR-075)."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.config import write as config_write
from benchhand_core.config.write import ConfigWriteRefusedError, append_to_list, set_key
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.storage import atomic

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


def test_a_write_that_fails_before_the_rename_is_refused_and_leaves_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)

    def interrupted(source: object, target: object) -> None:
        raise OSError("interrupted before the rename")

    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 5)
    assert (refused.value.finding.code, refused.value.finding.message) == (
        "settings.unreadable",
        "benchhand.toml: can't be written, so nothing is written",
    )
    assert path.read_bytes() == COMMENTED.encode()
    assert [entry.name for entry in tmp_path.iterdir()] == ["benchhand.toml"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores folder permissions")
def test_a_folder_that_cannot_be_made_is_refused(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o500)
    try:
        with pytest.raises(ConfigWriteRefusedError) as refused:
            set_key(locked / "config" / "benchhand.toml", "limits", "first", 5)
    finally:
        locked.chmod(0o700)
    assert refused.value.finding.code == "settings.unreadable"
    assert list(locked.iterdir()) == []


def test_a_failure_of_the_folder_sync_after_the_rename_is_not_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)

    def failing(folder: Path) -> None:
        raise OSError("folder sync failed")

    monkeypatch.setattr(atomic, "sync_folder", failing)
    with pytest.raises(OSError, match="folder sync failed") as raised:
        set_key(path, "limits", "first", 5)
    assert not isinstance(raised.value, ConfigWriteRefusedError)
    assert path.read_bytes() == COMMENTED.replace("first = 1", "first = 5").encode()


def test_a_value_that_is_not_text_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", "\ud800")
    assert refused.value.finding.code == "settings.unreadable"
    assert path.read_bytes() == COMMENTED.encode()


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


def _dumps_after(action: Callable[[], object], monkeypatch: pytest.MonkeyPatch) -> None:
    """Run ``action`` once, between the writer's read of the file and its publication."""
    real = config_write.tomlkit.dumps
    done: list[bool] = []

    def dumps(document: Mapping[str, Any]) -> str:
        text = real(document)
        if not done:
            done.append(True)
            action()
        return text

    monkeypatch.setattr(config_write.tomlkit, "dumps", dumps)


def test_an_edit_made_by_someone_else_after_the_read_is_not_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)
    editor = COMMENTED.replace('other = "x"', 'other = "saved by the editor"')
    _dumps_after(lambda: path.write_bytes(editor.encode()), monkeypatch)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 5)
    assert (refused.value.finding.code, refused.value.finding.message) == (
        "settings.unreadable",
        "benchhand.toml: changed while it was being edited, so nothing is written",
    )
    assert path.read_bytes() == editor.encode()
    assert [entry.name for entry in tmp_path.iterdir()] == ["benchhand.toml"]


def test_a_file_removed_or_replaced_by_a_link_after_the_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)
    other = _write(tmp_path / "other.toml", COMMENTED)

    def replace_by_link() -> None:
        path.unlink()
        path.symlink_to(other)

    _dumps_after(replace_by_link, monkeypatch)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 5)
    assert (
        refused.value.finding.message
        == "benchhand.toml: changed while it was being edited, so nothing is written"
    )
    assert other.read_bytes() == COMMENTED.encode()


def test_two_creators_of_the_same_missing_file_cannot_both_win(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "benchhand.toml"
    _dumps_after(lambda: set_key(path, "limits", "second", 2), monkeypatch)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 1)
    assert (
        refused.value.finding.message
        == "benchhand.toml: changed while it was being edited, so nothing is written"
    )
    assert path.read_bytes() == b"[limits]\nsecond = 2\n"
    assert [entry.name for entry in tmp_path.iterdir()] == ["benchhand.toml"]


def test_set_key_refuses_a_destination_that_is_a_table(tmp_path: Path) -> None:
    source = "[jobs.writer_wait_ms]\nchild = 1\n"
    path = _write(tmp_path / "benchhand.toml", source)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "jobs", "writer_wait_ms", 1000)
    assert (refused.value.finding.code, refused.value.finding.message) == (
        "settings.invalid_value",
        "benchhand.toml: writer_wait_ms is a table, so nothing is written",
    )
    assert path.read_bytes() == source.encode()


def test_set_key_refuses_a_destination_that_is_an_array_of_tables(tmp_path: Path) -> None:
    source = "[[jobs.steps]]\nname = 1\n"
    path = _write(tmp_path / "benchhand.toml", source)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "jobs", "steps", 1)
    assert refused.value.finding.code == "settings.invalid_value"
    assert path.read_bytes() == source.encode()


def test_append_to_list_refuses_an_array_of_tables(tmp_path: Path) -> None:
    source = "[[jobs.steps]]\nname = 1\n"
    path = _write(tmp_path / "benchhand.toml", source)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        append_to_list(path, "jobs", "steps", "x")
    assert refused.value.finding.message == "benchhand.toml: steps isn't a list, so nothing is written"
    assert path.read_bytes() == source.encode()


def test_an_inline_table_is_edited_in_place_and_its_sibling_stays(tmp_path: Path) -> None:
    source = "jobs = { writer_wait_ms = 1000, other = 2 }  # kept\nsibling = { a = 1 }\n"
    path = _write(tmp_path / "benchhand.toml", source)
    set_key(path, "jobs", "writer_wait_ms", 5)
    assert path.read_bytes() == b"jobs = { writer_wait_ms = 5, other = 2 }  # kept\nsibling = { a = 1 }\n"


def test_a_missing_key_and_a_missing_table_are_added_inside_an_inline_table(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", "jobs = { a = 1 }  # kept\nx = 1\n")
    set_key(path, "jobs", "b", "s")
    set_key(path, "jobs.sub", "k", 1)
    assert path.read_bytes() == b'jobs = { a = 1, b = "s", sub = {k = 1}}  # kept\nx = 1\n'


def test_append_to_list_in_an_inline_table_adds_one_item(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", "jobs = { a = [1] }\n")
    append_to_list(path, "jobs", "a", 2)
    assert path.read_bytes() == b"jobs = { a = [1, 2] }\n"


def test_a_result_over_the_read_cap_is_refused_and_the_file_stays(tmp_path: Path) -> None:
    head = b"[limits]\nfirst = 1\n#"
    padding = b"x" * (MAX_TEXT_BYTES - len(head) - 1) + b"\n"
    source = head + padding
    assert len(source) == MAX_TEXT_BYTES
    path = tmp_path / "benchhand.toml"
    path.write_bytes(source)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 10)
    assert (refused.value.finding.code, refused.value.finding.message) == (
        "settings.invalid_value",
        f"benchhand.toml: would be larger than {MAX_TEXT_BYTES} bytes, so nothing is written",
    )
    assert path.read_bytes() == source


ARRAY_OF_TABLES = (
    '[[fruit]]\nname = "a"\n\n[other]\nx = 1\n\n[fruit.physical]\ncolor = "red"\n\n[[fruit]]\nname = "b"\n'
)


LAYOUT_REFUSAL = "benchhand.toml: the edit would change the file's layout elsewhere, so nothing is written"


def test_editing_beside_an_array_of_tables_with_an_out_of_order_subtable_is_refused(tmp_path: Path) -> None:
    # tomlkit would move the table [other] behind the array of tables (spec 009 analyze.md, tomlkit layout).
    path = _write(tmp_path / "benchhand.toml", ARRAY_OF_TABLES)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "other", "x", 2)
    assert (refused.value.finding.code, refused.value.finding.message) == (
        "settings.invalid_value",
        LAYOUT_REFUSAL,
    )
    assert path.read_bytes() == ARRAY_OF_TABLES.encode()


def test_a_new_key_beside_an_array_of_tables_with_an_out_of_order_subtable_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", ARRAY_OF_TABLES)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "other", "y", 2)
    assert refused.value.finding.message == LAYOUT_REFUSAL
    assert path.read_bytes() == ARRAY_OF_TABLES.encode()


def test_a_multi_line_list_is_replaced_within_its_own_lines(tmp_path: Path) -> None:
    source = '# top\n[providers]\nselect = [\n  "a",  # first\n  "b",\n]  # tail\n# between\nother = 1\n'
    path = _write(tmp_path / "benchhand.toml", source)
    set_key(path, "providers", "select", ["z"])
    assert path.read_bytes() == b'# top\n[providers]\nselect = ["z"]  # tail\n# between\nother = 1\n'


def test_an_edit_after_which_another_value_differs_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)
    real = config_write.tomlkit.dumps
    monkeypatch.setattr(
        config_write.tomlkit, "dumps", lambda document: real(document).replace('other = "x"', 'other = "y"')
    )
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 5)
    assert (refused.value.finding.code, refused.value.finding.message) == (
        "settings.invalid_value",
        LAYOUT_REFUSAL,
    )
    assert path.read_bytes() == COMMENTED.encode()


def test_an_edit_saved_while_the_temporary_file_is_synced_is_not_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)
    editor = COMMENTED.replace('other = "x"', 'other = "saved by the editor"')
    real_sync = atomic._sync
    saved: list[bool] = []

    def sync(fd: int) -> None:
        if not saved:
            saved.append(True)
            path.write_bytes(editor.encode())
        real_sync(fd)

    monkeypatch.setattr(atomic, "_sync", sync)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 5)
    assert (
        refused.value.finding.message
        == "benchhand.toml: changed while it was being edited, so nothing is written"
    )
    assert path.read_bytes() == editor.encode()
    assert [entry.name for entry in tmp_path.iterdir()] == ["benchhand.toml"]


def test_a_failed_replace_of_an_unchanged_value_is_still_a_named_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)

    def interrupted(source: object, target: object) -> None:
        raise OSError("interrupted before the rename")

    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 1)
    assert refused.value.finding.message == "benchhand.toml: can't be written, so nothing is written"
    assert path.read_bytes() == COMMENTED.encode()


def _dumps_as(monkeypatch: pytest.MonkeyPatch, written: str) -> None:
    monkeypatch.setattr(config_write.tomlkit, "dumps", lambda document: written)


def test_an_edit_that_also_changes_a_key_on_the_same_line_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = "jobs = { a = 1, b = 2 }\n"
    path = _write(tmp_path / "benchhand.toml", source)
    _dumps_as(monkeypatch, "jobs = { a = 3, b = 4 }\n")
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "jobs", "a", 3)
    assert refused.value.finding.message == LAYOUT_REFUSAL
    assert path.read_bytes() == source.encode()


def test_a_new_table_whose_insertion_also_changes_another_value_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = '[jobs]\nother = ""\n'
    path = _write(tmp_path / "benchhand.toml", source)
    _dumps_as(monkeypatch, '[jobs]\nother = "x"\n\n[extra]\nname = "new"\n')
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "extra", "name", "new")
    assert refused.value.finding.message == LAYOUT_REFUSAL
    assert path.read_bytes() == source.encode()


def test_a_new_key_that_rewrites_an_old_line_without_changing_a_value_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)
    _dumps_as(monkeypatch, COMMENTED.replace("# who may run", "# who may not run") + "\n[extra]\nname = 1\n")
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "extra", "name", 1)
    assert refused.value.finding.message == LAYOUT_REFUSAL
    assert path.read_bytes() == COMMENTED.encode()


def test_a_multi_line_string_with_a_unicode_line_separator_is_replaced_exactly(tmp_path: Path) -> None:
    source = '[jobs]\nx = """\na\u2028#b\n"""\ny = 2\n'
    path = _write(tmp_path / "benchhand.toml", source)
    set_key(path, "jobs", "x", "z")
    assert path.read_bytes() == b'[jobs]\nx = "z"\ny = 2\n'


def test_a_multi_line_array_that_shares_its_last_line_with_the_next_key_is_replaced(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", "jobs = { a = [\n  1,\n  ], b = 2 }\nz = 1\n")
    set_key(path, "jobs", "a", [3])
    assert path.read_bytes() == b"jobs = { a = [3], b = 2 }\nz = 1\n"


def test_a_multi_line_array_is_appended_to_within_its_own_lines(tmp_path: Path) -> None:
    source = '[providers]\nselect = [\n  "a",  # first\n  "b",\n]  # tail\nother = 1\n'
    path = _write(tmp_path / "benchhand.toml", source)
    append_to_list(path, "providers", "select", "c")
    assert path.read_bytes() == (
        b'[providers]\nselect = [\n  "a",  # first\n  "b",\n  "c",\n]  # tail\nother = 1\n'
    )


def test_an_editor_rename_over_the_target_while_the_check_reads_it_is_not_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "benchhand.toml", COMMENTED)
    editor = COMMENTED.replace('other = "x"', 'other = "saved by the editor"')
    real_read = os.read
    reads: list[int] = []

    def read(fd: int, size: int) -> bytes:
        chunk = real_read(fd, size)
        # the writer's first read is its own snapshot; the second is the check before the rename
        reads.append(fd)
        if len(reads) == 3:
            replacement = _write(tmp_path / "editor.tmp", editor)
            replacement.rename(path)
        return chunk

    monkeypatch.setattr(os, "read", read)
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "limits", "first", 5)
    monkeypatch.undo()
    assert (
        refused.value.finding.message
        == "benchhand.toml: changed while it was being edited, so nothing is written"
    )
    assert path.read_bytes() == editor.encode()
    assert [entry.name for entry in tmp_path.iterdir()] == ["benchhand.toml"]


def test_an_integer_that_becomes_a_float_on_a_shared_line_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = "jobs = { a = 1, b = 2 }\n"
    path = _write(tmp_path / "benchhand.toml", source)
    _dumps_as(monkeypatch, "jobs = { a = 3, b = 2.0 }\n")
    with pytest.raises(ConfigWriteRefusedError) as refused:
        set_key(path, "jobs", "a", 3)
    assert refused.value.finding.message == LAYOUT_REFUSAL
    assert path.read_bytes() == source.encode()


def test_an_unrelated_nan_does_not_refuse_an_exact_edit(tmp_path: Path) -> None:
    path = _write(tmp_path / "benchhand.toml", "x = nan\n[limits]\nfirst = 1\n")
    set_key(path, "limits", "first", 2)
    assert path.read_bytes() == b"x = nan\n[limits]\nfirst = 2\n"
