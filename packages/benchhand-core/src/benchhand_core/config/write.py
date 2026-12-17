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
- an edit that would change any other value of the file, which a ``tomlkit`` rewrite can do to an array of tables
  whose subtable the file writes out of order;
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
    document = _parse(path, snapshot)
    original = document.unwrap()
    names = table.split(".")
    change(_holder(document, path, names))
    text = tomlkit.dumps(document)
    _check_other_values_unchanged(path, original, text, names, key)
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


def _parse(path: Path, snapshot: bytes | None) -> TOMLDocument:
    try:
        return tomlkit.parse((snapshot or b"").decode("utf-8"))
    except UnicodeDecodeError as error:
        raise _refused(path, SETTINGS_UNREADABLE, "can't be read, so nothing is written") from error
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


def _check_other_values_unchanged(
    path: Path, original: dict[str, Any], text: str, names: list[str], key: str
) -> None:
    """Refuse an edit after which any value but the edited key differs: ``tomlkit`` can move the subtable of an
    array of tables that the file writes out of order (spec 009 analyze.md, tomlkit layout)."""
    edited = tomlkit.parse(text).unwrap()
    if _without_key(original, names, key) != _without_key(edited, names, key):
        raise _refused(
            path, SETTINGS_INVALID_VALUE, "another part of the file would change, so nothing is written"
        )


def _without_key(data: dict[str, Any], names: list[str], key: str) -> dict[str, Any]:
    """``data`` without ``key`` of the table ``names``, and without the tables that this leaves empty."""
    chain = [data]
    for name in names:
        child = chain[-1].get(name)
        if not isinstance(child, dict):
            break
        chain.append(child)
    else:
        chain[-1].pop(key, None)
    for depth in range(len(chain) - 1, 0, -1):
        if not chain[depth]:
            del chain[depth - 1][names[depth - 1]]
    return data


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
