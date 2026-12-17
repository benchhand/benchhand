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
- an edit after which the file doesn't read, with the loader's parser, as the old data with only the edited key set or
  appended, or after which an old line outside the edited key's lines is changed or moved (a ``tomlkit`` rewrite
  moves a table that follows an array of tables whose subtable the file writes out of order);
- a result larger than the cap that the loader reads (``MAX_TEXT_BYTES``), which the next load would refuse;
- a file that another writer changed, replaced or created since it was read here. The check re-reads the target
  after the temporary file is written and synced, immediately before the rename, so an ordinary concurrent save
  survives; it isn't a lock;
- an I/O failure while the folder is made or the temporary file is written and renamed.

A failure of the folder sync after the rename isn't a refusal: the new file is in place, and ``write_atomic`` raises
``PublishedSyncError`` (an ``OSError``), which passes on unchanged. A finding names the file by its name and never copies its text or the OS's
message.
"""

from __future__ import annotations

import copy
import math
import os
import stat
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomlkit
from benchhand_contracts import Finding
from tomlkit.exceptions import ParseError
from tomlkit.items import AoT, Array, InlineTable, Table
from tomlkit.toml_document import TOMLDocument

from benchhand_core.config.lines import KeyPath, Position, key_positions
from benchhand_core.config.load import SETTINGS_INVALID_VALUE, SETTINGS_PARSE_ERROR, SETTINGS_UNREADABLE
from benchhand_core.record.finding import Severity
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.storage.atomic import PublishedSyncError, make_dirs, write_atomic, write_new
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

    def expect(plain: dict[str, Any]) -> None:
        plain[key] = value if isinstance(value, str) or not isinstance(value, Sequence) else list(value)

    _edit(path, table, key, change, expect)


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

    def expect(plain: dict[str, Any]) -> None:
        plain.setdefault(key, []).append(item)

    _edit(path, table, key, change, expect)


def _refused(path: Path, code: str, what: str) -> ConfigWriteRefusedError:
    message = f"{path.name}: {what}"
    return ConfigWriteRefusedError(
        Finding.model_validate(
            {"code": code, "severity": Severity.error, "message": message, "subject": path.name}
        )
    )


def _edit(
    path: Path,
    table: str,
    key: str,
    change: Callable[[_Holder], None],
    expect: Callable[[dict[str, Any]], None],
) -> None:
    """Apply ``change`` to the parsed file and publish the result, if it passes the two checks: its data is the old
    data with ``expect`` applied to the table, and every old line outside the edited key's lines is kept in order."""
    snapshot = _snapshot(path)
    source = _decode(path, snapshot)
    document = _parse(path, source)
    old = _loaded(path, source)
    names = table.split(".")
    holder = _holder(document, path, names)
    inline = isinstance(holder, InlineTable)
    change(holder)
    text = tomlkit.dumps(document)
    _check_values(path, old, text, names, expect)
    entry = _Entry(tuple(names), key, existing=_has(old, (*names, key)), inline=inline)
    _check_lines(path, source, text, entry)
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


def _loaded(path: Path, source: str) -> dict[str, Any]:
    """The data of ``source`` as the loader reads it (``tomllib``)."""
    try:
        return tomllib.loads(source)
    except (ValueError, RecursionError) as error:
        raise _refused(path, SETTINGS_PARSE_ERROR, "isn't valid TOML, so nothing is written") from error


def _has(data: dict[str, Any], key_path: tuple[str, ...]) -> bool:
    current: Any = data
    for name in key_path:
        if not isinstance(current, dict) or name not in current:
            return False
        current = current[name]
    return True


def _check_values(
    path: Path, old: dict[str, Any], text: str, names: list[str], expect: Callable[[dict[str, Any]], None]
) -> None:
    """Refuse a result whose data, read by the loader's parser, isn't ``old`` with only the edited key set or
    appended."""
    expected = copy.deepcopy(old)
    plain = expected
    for name in names:
        plain = plain.setdefault(name, {})
    expect(plain)
    try:
        written = tomllib.loads(text)
        same = _same(written, expected)
    except (ValueError, RecursionError) as error:
        raise _layout_refusal(path) from error
    if not same:
        raise _layout_refusal(path)


def _same(left: Any, right: Any) -> bool:
    """Whether two parsed values are equal and of the same TOML type: ``2`` is not ``2.0``, ``True`` is not ``1``, and
    two NaN floats are equal."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same(left[name], right[name]) for name in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _same(one, other) for one, other in zip(left, right, strict=True)
        )
    if isinstance(left, float) and math.isnan(left):
        return math.isnan(right)
    return bool(left == right)


@dataclass(frozen=True)
class _Entry:
    """What an edit rewrites: ``key`` of the table ``names``, which the file already has (``existing``) or not, in a
    table that is an inline table (``inline``) or a block table."""

    names: tuple[str, ...]
    key: str
    existing: bool
    inline: bool


def _check_lines(path: Path, source: str, text: str, entry: _Entry) -> None:
    """Refuse a result in which an old line outside the edited key's lines isn't in the new text, unchanged and in
    the same order. Lines are split on LF alone, as the loader's positions count them. A new key or table in a block
    table may only insert whole lines, so it has no lines of its own."""
    lines = _edited_lines(path, source, entry)
    kept = [
        line
        for number, line in enumerate(source.split("\n"), 1)
        if lines is None or not lines[0] <= number <= lines[1]
    ]
    written = iter(text.split("\n"))
    if not all(line in written for line in kept):
        raise _layout_refusal(path)


def _edited_lines(path: Path, source: str, entry: _Entry) -> tuple[int, int] | None:
    """The first and the last line, 1-based, of the entry that the edit rewrites: from the line that names it up to,
    but not including, the line of the next position that isn't inside it, or the end of the file. A key in an
    inline table shares its last line with the next key of that table, so that line is included. None for a new key
    or table in a block table; for a new one in an inline table, the entry is the deepest table that the file names."""
    if not entry.existing and not entry.inline:
        return None
    positions = key_positions(source)
    target = _deepest(positions, (*entry.names, entry.key))
    if target is None:
        raise _layout_refusal(path)
    first = positions[target].line
    following = [
        (found.line, other)
        for other, found in positions.items()
        if found.line > first and other[: len(target)] != target
    ]
    if not following:
        return first, source.count("\n") + 1
    line, other = min(following, key=lambda item: item[0])
    shares = entry.existing and entry.inline and other[: len(entry.names)] == entry.names
    return first, line if shares else line - 1


def _deepest(positions: dict[KeyPath, Position], parts: KeyPath) -> KeyPath | None:
    for end in range(len(parts), 0, -1):
        if parts[:end] in positions:
            return parts[:end]
    return None


def _layout_refusal(path: Path) -> ConfigWriteRefusedError:
    return _refused(
        path,
        SETTINGS_INVALID_VALUE,
        "the edit would change the file's layout elsewhere, so nothing is written",
    )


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
    """Whether ``path`` holds ``snapshot`` and named the same file before and after it was read here: an editor that
    renames its own file over the target while it is read leaves the read on the old file, which the two ``lstat``
    calls tell apart."""
    try:
        before = _identity(path)
        current = _snapshot(path)
        return before == _identity(path) and current == snapshot
    except (ConfigWriteRefusedError, OSError):
        return False


def _identity(path: Path) -> tuple[int, int] | None:
    """The device and inode that the name ``path`` has, or None for an absent name."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino


def _changed(path: Path) -> ConfigWriteRefusedError:
    return _refused(path, SETTINGS_UNREADABLE, "changed while it was being edited, so nothing is written")


def _publish(path: Path, snapshot: bytes | None, data: bytes) -> None:
    """Write ``data`` over the file that held ``snapshot`` (an absent file when None), if it still does when the
    temporary file is ready. Every failure before publication is a refusal; ``PublishedSyncError`` passes."""

    def still_unchanged() -> None:
        if not _unchanged(path, snapshot):
            raise _changed(path)

    try:
        if snapshot is None:
            make_dirs(path.parent)
            write_new(path, data)  # exclusive: a creator that came first keeps its file
        else:
            write_atomic(path, data, before_replace=still_unchanged)
    except PublishedSyncError:
        raise
    except FileExistsError as error:
        raise _changed(path) from error
    except OSError as error:
        raise _refused(path, SETTINGS_UNREADABLE, "can't be written, so nothing is written") from error
