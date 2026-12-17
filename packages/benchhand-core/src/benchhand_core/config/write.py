# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Edit one key of a ``benchhand.toml`` and keep the rest of the file byte for byte (spec 009, FR-075; ADR-0024,
decision 1).

``set_key`` sets a key and ``append_to_list`` adds an item to a list, each in a named table. The file is parsed with
``tomlkit``, which keeps comments, order and spacing, so nothing outside the changed key moves. A missing file, folder
or table is created, and an inline table is edited in place. The result is written through a temporary file and a
rename in the file's folder, so a crash leaves the old file or the new one.

Every failure before the file is published raises a ``ConfigWriteRefusedError`` that carries a finding, and leaves
the old file as it was. The causes are:

- a target that exists and isn't a regular file, a link included, or a file that isn't UTF-8 or isn't valid TOML;
- a table, key or destination whose existing value has another type than the edit needs (a table or an array of
  tables can't be a destination of ``set_key``, and only an array takes ``append_to_list``);
- an edit that would change a byte outside the edited key's own lines (or, for a new key or table, any old byte),
  which a ``tomlkit`` rewrite does to a table that follows an array of tables whose subtable the file writes out of
  order;
- a result larger than the cap that the loader reads (``MAX_TEXT_BYTES``), which the next load would refuse;
- a file that another writer changed, replaced or created since it was read here. The check re-reads the target just
  before the rename, so an ordinary concurrent save survives; it isn't a lock;
- an I/O failure while the folder is made or the temporary file is written and renamed.

A failure of the folder sync after the rename isn't a refusal: the new file is in place, and the ``OSError`` of
``write_atomic`` passes on unchanged. A finding names the file by its name and never copies its text or the OS's
message.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import tomlkit
from benchhand_contracts import Finding
from tomlkit.exceptions import ParseError
from tomlkit.items import AoT, Array, InlineTable, Table
from tomlkit.toml_document import TOMLDocument

from benchhand_core.config.lines import KeyPath, key_positions
from benchhand_core.config.load import SETTINGS_INVALID_VALUE, SETTINGS_PARSE_ERROR, SETTINGS_UNREADABLE
from benchhand_core.record.finding import Severity
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.storage.atomic import make_dirs, write_atomic, write_new
from benchhand_core.storage.inside import FileOverCapError, NotRegularFileError, read_regular

TomlScalar = str | int | float | bool
TomlValue = TomlScalar | Sequence[TomlScalar]

_Holder = TOMLDocument | Table | InlineTable


class ConfigWriteRefusedError(Exception):
    """A write that was refused before anything was published; ``finding`` says why."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def set_key(path: Path, table: str, key: str, value: TomlValue) -> None:
    """Set ``key`` to ``value`` in ``table`` of the file ``path``. ``table`` is a table name, with a dot between the
    names of a nested table (``providers.select``); an inline table on the way is edited in place. A missing file,
    folder or table is created, and every other byte of the file stays as it was. Refusals are in the module
    docstring; a ``key`` that holds a table or an array of tables is one of them."""

    def change(holder: _Holder) -> None:
        if isinstance(holder.get(key), Table | InlineTable | AoT):
            raise _refused(path, SETTINGS_INVALID_VALUE, f"{key} is a table, so nothing is written")
        holder[key] = value

    _edit(path, table, key, change)


def append_to_list(path: Path, table: str, key: str, item: TomlScalar) -> None:
    """Append ``item`` to the list ``key`` of ``table`` in the file ``path``, creating the list, the table and the
    file when missing; otherwise as ``set_key``. A ``key`` that holds anything but an array is refused."""

    def change(holder: _Holder) -> None:
        if key not in holder:
            holder[key] = [item]
        elif isinstance(holder[key], Array):
            holder[key].append(item)
        else:
            raise _refused(path, SETTINGS_INVALID_VALUE, f"{key} isn't a list, so nothing is written")

    _edit(path, table, key, change)


def _refused(path: Path, code: str, what: str) -> ConfigWriteRefusedError:
    message = f"{path.name}: {what}"
    return ConfigWriteRefusedError(
        Finding.model_validate(
            {"code": code, "severity": Severity.error, "message": message, "subject": path.name}
        )
    )


def _edit(path: Path, table: str, key: str, change: Callable[[_Holder], None]) -> None:
    snapshot = _snapshot(path)
    source = _decode(path, snapshot)
    document = _parse(path, source)
    names = table.split(".")
    change(_holder(document, path, names))
    text = tomlkit.dumps(document)
    _check_layout(path, source, text, names, key)
    _publish(path, snapshot, _encode(path, text))


def _snapshot(path: Path) -> bytes | None:
    """The bytes of the regular file ``path``, or None for an absent one; a refusal for anything else."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise _refused(path, SETTINGS_UNREADABLE, f"can't be read ({type(error).__name__})") from error
    if not stat.S_ISREG(info.st_mode):
        raise _refused(path, SETTINGS_UNREADABLE, "isn't a regular file, so nothing is written")
    try:
        return read_regular(path, MAX_TEXT_BYTES)
    except (NotRegularFileError, FileOverCapError, OSError) as error:
        raise _refused(path, SETTINGS_UNREADABLE, "can't be read, so nothing is written") from error


def _decode(path: Path, snapshot: bytes | None) -> str:
    try:
        return (snapshot or b"").decode("utf-8")
    except UnicodeDecodeError as error:
        raise _refused(path, SETTINGS_UNREADABLE, "can't be read, so nothing is written") from error


def _parse(path: Path, source: str) -> TOMLDocument:
    try:
        return tomlkit.parse(source)
    except ParseError as error:
        raise _refused(
            path, SETTINGS_PARSE_ERROR, f"line {error.line}: isn't valid TOML, so nothing is written"
        ) from error


def _holder(document: TOMLDocument, path: Path, names: list[str]) -> _Holder:
    """The table named by ``names`` in ``document``, each missing table created; a name that holds a value which
    isn't a table is refused. A table made only to hold another one is written as that other table's header alone."""
    current: _Holder = document
    for position, name in enumerate(names):
        if name not in current:
            current[name] = _new_table(current, is_super_table=position < len(names) - 1)
        child = current[name]
        if not isinstance(child, Table | InlineTable):
            raise _refused(path, SETTINGS_INVALID_VALUE, f"{name} isn't a table, so nothing is written")
        current = child
    return current


def _new_table(parent: _Holder, *, is_super_table: bool) -> Table | InlineTable:
    if isinstance(parent, InlineTable):
        return tomlkit.inline_table()
    return tomlkit.table(is_super_table=is_super_table)


def _check_layout(path: Path, source: str, text: str, names: list[str], key: str) -> None:
    """Refuse an edit that changes a byte outside the edited key. ``tomlkit`` can move a table that follows an array
    of tables whose subtable the file writes out of order (spec 009 analyze.md, tomlkit layout), so the old and the new
    text are compared. They share a prefix and a suffix, and the old bytes between them are all that the edit
    replaced: for a key the file already has they must lie inside that key's own lines, and for a new key or table
    there must be none (an insertion)."""
    if source == text:
        return
    begin, end = _replaced_region(source, text)
    if _holds_key(source, names, key):
        span = _entry_span(source, (*names, key))
        allowed = span is not None and span[0] <= begin and end <= span[1]
    else:
        allowed = not source[begin:end].strip()
    if not allowed:
        raise _refused(
            path,
            SETTINGS_INVALID_VALUE,
            "the edit would change the file's layout elsewhere, so nothing is written",
        )


def _replaced_region(source: str, text: str) -> tuple[int, int]:
    """The offsets in ``source`` between the prefix and the suffix that ``source`` and ``text`` share, the two never
    overlapping."""
    shortest = min(len(source), len(text))
    prefix = 0
    while prefix < shortest and source[prefix] == text[prefix]:
        prefix += 1
    suffix = 0
    while suffix < shortest - prefix and source[-1 - suffix] == text[-1 - suffix]:
        suffix += 1
    return prefix, len(source) - suffix


def _holds_key(source: str, names: list[str], key: str) -> bool:
    """Whether the TOML ``source`` already has ``key`` in the table ``names``."""
    current: Any = tomlkit.parse(source).unwrap()
    for name in (*names, key):
        if not isinstance(current, dict) or name not in current:
            return False
        current = current[name]
    return True


def _entry_span(source: str, key_path: KeyPath) -> tuple[int, int] | None:
    """The offsets of the lines of the entry that names ``key_path`` in ``source``: from the line that names it to the
    line before the next entry that isn't inside its value, without the blank and comment lines that end that span;
    None when the reader finds no such entry."""
    positions = key_positions(source)
    start = positions.get(key_path)
    if start is None:
        return None
    line_starts = [0, *(index + 1 for index, char in enumerate(source) if char == "\n")]
    following = [
        found.line
        for other, found in positions.items()
        if found.line > start.line and other[: len(key_path)] != key_path
    ]
    lines = source.splitlines()
    last = min(following, default=len(lines) + 1) - 1
    while last > start.line and _is_blank_or_comment(lines[last - 1]):
        last -= 1
    after = line_starts[last] if last < len(line_starts) else len(source)
    return line_starts[start.line - 1], after


def _is_blank_or_comment(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith("#")


def _encode(path: Path, text: str) -> bytes:
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise _refused(path, SETTINGS_UNREADABLE, "the result isn't text, so nothing is written") from error
    if len(data) > MAX_TEXT_BYTES:
        raise _refused(
            path,
            SETTINGS_INVALID_VALUE,
            f"would be larger than {MAX_TEXT_BYTES} bytes, so nothing is written",
        )
    return data


def _unchanged(path: Path, snapshot: bytes | None) -> bool:
    try:
        return _snapshot(path) == snapshot
    except ConfigWriteRefusedError:
        return False


def _publish(path: Path, snapshot: bytes | None, data: bytes) -> None:
    """Write ``data`` over the file that held ``snapshot`` (an absent file when None), if it still does."""
    changed = _refused(path, SETTINGS_UNREADABLE, "changed while it was being edited, so nothing is written")
    if not _unchanged(path, snapshot):
        raise changed
    try:
        if snapshot is None:
            make_dirs(path.parent)
            write_new(path, data)  # exclusive: a creator that came first keeps its file
        else:
            write_atomic(path, data)
    except FileExistsError as error:  # another creator took the name between the check and the link
        raise changed from error
    except OSError as error:
        if _snapshot_or_none(path) == data:  # the file is in place; only the folder sync failed
            raise
        raise _refused(path, SETTINGS_UNREADABLE, "can't be written, so nothing is written") from error


def _snapshot_or_none(path: Path) -> bytes | None:
    try:
        return _snapshot(path)
    except ConfigWriteRefusedError:
        return None
