# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Edit one key of a ``benchhand.toml`` and keep the rest of the file byte for byte (spec 009, FR-075; ADR-0024,
decision 1).

``set_key`` sets a key and ``append_to_list`` adds an item to a list, each in a named table. The file is parsed with
``tomlkit``, which keeps comments, order and spacing, so nothing outside the changed key moves. A missing file, folder
or table is created. The result is written through a temporary file and a rename in the file's folder, so a crash
leaves the old file or the new one.

A target that exists and isn't a regular file, a link included, is refused with a ``ConfigWriteRefusedError`` that
carries a finding, and nothing is written. So is a file that isn't UTF-8 or isn't valid TOML, and a table or key
whose existing value has another type than the edit needs. A finding names the file by its name and never copies
its text or the OS's message.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Sequence
from pathlib import Path

import tomlkit
from benchhand_contracts import Finding
from tomlkit.exceptions import ParseError
from tomlkit.items import Table
from tomlkit.toml_document import TOMLDocument

from benchhand_core.config.load import SETTINGS_INVALID_VALUE, SETTINGS_PARSE_ERROR, SETTINGS_UNREADABLE
from benchhand_core.record.finding import Severity
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.storage.atomic import make_dirs, write_atomic
from benchhand_core.storage.inside import FileOverCapError, NotRegularFileError, read_regular

TomlScalar = str | int | float | bool
TomlValue = TomlScalar | Sequence[TomlScalar]


class ConfigWriteRefusedError(Exception):
    """A write that was refused before anything was written; ``finding`` says why."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def set_key(path: Path, table: str, key: str, value: TomlValue) -> None:
    """Set ``key`` to ``value`` in ``table`` of the file ``path``. ``table`` is a table name, with a dot between the
    names of a nested table (``providers.select``). A missing file, folder or table is created, and every other byte
    of the file stays as it was. A target that isn't a regular file, or an existing table or key of another type
    than the edit needs, raises ``ConfigWriteRefusedError`` and writes nothing."""
    document = _read_document(path)
    _table_of(document, path, table)[key] = value
    _write(path, document)


def append_to_list(path: Path, table: str, key: str, item: TomlScalar) -> None:
    """Append ``item`` to the list ``key`` of ``table`` in the file ``path``, creating the list, the table and the
    file when missing; otherwise as ``set_key``. A ``key`` that holds something other than a list is refused."""
    document = _read_document(path)
    holder = _table_of(document, path, table)
    if key not in holder:
        holder[key] = [item]
    elif isinstance(holder[key], list):
        holder[key].append(item)
    else:
        raise _refused(path, SETTINGS_INVALID_VALUE, f"{key} isn't a list, so nothing is written")
    _write(path, document)


def _refused(path: Path, code: str, what: str) -> ConfigWriteRefusedError:
    message = f"{path.name}: {what}"
    return ConfigWriteRefusedError(
        Finding.model_validate(
            {"code": code, "severity": Severity.error, "message": message, "subject": path.name}
        )
    )


def _read_document(path: Path) -> TOMLDocument:
    """The parsed file, or an empty document for an absent one; a refusal for anything that isn't a regular file."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return tomlkit.document()
    except OSError as error:
        raise _refused(path, SETTINGS_UNREADABLE, f"can't be read ({type(error).__name__})") from error
    if not stat.S_ISREG(info.st_mode):
        raise _refused(path, SETTINGS_UNREADABLE, "isn't a regular file, so nothing is written")
    try:
        text = read_regular(path, MAX_TEXT_BYTES).decode("utf-8")
        return tomlkit.parse(text)
    except (NotRegularFileError, FileOverCapError, OSError, UnicodeDecodeError) as error:
        raise _refused(path, SETTINGS_UNREADABLE, "can't be read, so nothing is written") from error
    except ParseError as error:
        raise _refused(
            path, SETTINGS_PARSE_ERROR, f"line {error.line}: isn't valid TOML, so nothing is written"
        ) from error


def _table_of(document: TOMLDocument, path: Path, table: str) -> Table | TOMLDocument:
    """The table named ``table`` in ``document``, each missing table created; a name that holds a value which isn't
    a table is refused. A table made only to hold another one is written as that other table's header alone."""
    current: Table | TOMLDocument = document
    names = table.split(".")
    for position, name in enumerate(names):
        if name not in current:
            current[name] = tomlkit.table(is_super_table=position < len(names) - 1)
        child = current[name]
        if not isinstance(child, Table):
            raise _refused(path, SETTINGS_INVALID_VALUE, f"{name} isn't a table, so nothing is written")
        current = child
    return current


def _write(path: Path, document: TOMLDocument) -> None:
    make_dirs(path.parent)
    write_atomic(path, tomlkit.dumps(document).encode("utf-8"))
