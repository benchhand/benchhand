# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A contract's ``x-history``: its versioned notes, newest first, ending at its ``x-version`` (bhn-nmbtp).

``normalise.Source`` parses it from the TypeSpec source, ``emit`` checks it against the published schemas, and
``versions`` writes the pages; it imports nothing of the generator, so each of them can import it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

HISTORY_KEY = "x-history"
_SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
_ENTRY_KEYS = {"version", "note"}


class HistoryError(Exception):
    """An ``x-history`` that isn't a list of versioned notes, newest first, ending at the contract's version."""


@dataclass(frozen=True)
class HistoryEntry:
    version: str
    note: str


def _version_key(version: str, where: str) -> tuple[int, int, int]:
    match = _SEMVER.fullmatch(version)
    if match is None:
        raise HistoryError(f"{where}: version {version!r} is not MAJOR.MINOR.PATCH")
    return int(match[1]), int(match[2]), int(match[3])


def _entry(value: Any, where: str) -> HistoryEntry:
    if not isinstance(value, dict) or set(value) != _ENTRY_KEYS:
        raise HistoryError(f"{where}: an entry is #{{ version, note }}, not {value!r}")
    version, note = value["version"], value["note"]
    if not isinstance(version, str) or not isinstance(note, str) or not note.strip():
        raise HistoryError(f"{where}: an entry needs a version string and a nonempty note, not {value!r}")
    return HistoryEntry(version, note)


def parse_history(value: Any, where: str) -> tuple[HistoryEntry, ...]:
    """The entries of an ``x-history`` value, which must be newest first with no version twice."""
    if not isinstance(value, list) or not value:
        raise HistoryError(f"{where}: {HISTORY_KEY} must list at least one entry, not {value!r}")
    entries = tuple(_entry(item, where) for item in value)
    keys = [_version_key(entry.version, where) for entry in entries]
    for newer, older, entry in zip(keys, keys[1:], entries[1:], strict=False):
        if older >= newer:
            raise HistoryError(
                f"{where}: {entry.version} follows a version it isn't older than; newest first"
            )
    return entries


def check_history(
    published: Mapping[str, Mapping[str, Any]], history: Mapping[str, Sequence[HistoryEntry]]
) -> None:
    """Every published contract has a history whose newest entry is its ``x-version``, and no history names a
    contract that isn't published."""
    for rel_path in sorted(history.keys() - published.keys()):
        raise HistoryError(f"{rel_path}: {HISTORY_KEY} on a namespace that publishes no contract")
    for rel_path, schema in sorted(published.items()):
        entries = history.get(rel_path)
        version = schema.get("x-version")
        if not entries:
            raise HistoryError(f"{rel_path}: no {HISTORY_KEY} on its namespace; add an entry for {version}")
        if entries[0].version != version:
            raise HistoryError(
                f"{rel_path}: the newest {HISTORY_KEY} entry is {entries[0].version}, but x-version is {version}; "
                "add an entry for it, newest first"
            )
