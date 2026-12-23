# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The user's machine library, ``machines.toml`` in the benchhand config folder (design-v8.7 §7, Library writes;
bead bhn-gp6tx.6).

The folder is ``$XDG_CONFIG_HOME/benchhand`` or ``~/.config/benchhand``, the same on macOS. Its ``machines.lock`` is
the library lock (:func:`~benchhand_core.storage.lock.hold_library_lock`), which every write holds, and the plans and
slots of a write live in its ``.tmp/`` and ``recovered/`` (:data:`~benchhand_core.project.slots.LIBRARY`).

:func:`open_library` reads the file. A ``plan.json`` that a kill left is recovered first, under the lock, so a
rolled-back edit never reads as an absent file. A file that can't be read or breaks its contract is a finding and
no entries: nothing is resolved from it, and no write builds on it. :func:`write_library` edits with ``tomlkit``,
which keeps the user's comments and layout, checks the whole result against the contract, and writes it through the
one-path write, whose start is the sha256 of the bytes the call read, so an editor's save in between is a
``write.conflict`` and its bytes stay."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.config.lines import MAX_DEPTH, depth_over, parse_error_position
from benchhand_core.project.onepath import (
    OnePathResult,
    OnePathWrite,
    pending_paths,
    recover_one_path_writes,
    sha256_of,
    write_one_path,
)
from benchhand_core.project.read import TOML_CAP_BYTES
from benchhand_core.project.slots import LIBRARY
from benchhand_core.record.errors import described
from benchhand_core.storage.inside import read_regular
from benchhand_core.storage.lock import hold_library_lock

__all__ = [
    "LIBRARY_FILE",
    "LIBRARY_INVALID",
    "LIBRARY_SCHEMA",
    "LIBRARY_UNREADABLE",
    "Library",
    "contract_findings",
    "judge_library",
    "library_dir",
    "open_library",
    "read_library",
    "write_library",
]

LIBRARY_FILE = "machines.toml"
LIBRARY_INVALID = "machine.library_invalid"
LIBRARY_UNREADABLE = "machine.library_unreadable"
LIBRARY_SCHEMA = "https://benchhand.dev/contracts/config/machine-library.schema.json"
APP_FOLDER = "benchhand"


@dataclass(frozen=True)
class Library:
    """The library as read. ``raw`` is the file's bytes, or None when there is no file; ``entries`` the machines
    by id, and empty while ``findings`` holds an error. ``directory`` is the library folder."""

    directory: Path
    raw: bytes | None
    entries: Mapping[str, dict[str, Any]]
    findings: tuple[Finding, ...] = ()

    @property
    def usable(self) -> bool:
        """Whether nothing stands in the way of resolving from the library or writing it."""
        return not any(each.severity is Severity.error for each in self.findings)


def library_dir(environ: Mapping[str, str], home: Path | None) -> Path | None:
    """The library folder: ``$XDG_CONFIG_HOME/benchhand`` when that names an absolute folder, else
    ``<home>/.config/benchhand``, or None when there is neither."""
    configured = environ.get("XDG_CONFIG_HOME", "")
    if configured and Path(configured).is_absolute():
        return Path(configured) / APP_FOLDER
    return None if home is None else home / ".config" / APP_FOLDER


def _finding(directory: Path, code: str, message: str, *, severity: Severity = Severity.error) -> Finding:
    return Finding(
        code=code,
        severity=severity,
        host_path=str(directory / LIBRARY_FILE),
        subject="machine library",
        message=message,
    )


def contract_findings(
    directory: Path, document: Mapping[str, Any], *, schema: str = LIBRARY_SCHEMA
) -> tuple[Finding, ...]:
    """Each way ``document`` breaks the library contract, one finding with the JSON pointer in its message."""
    return tuple(
        _finding(directory, LIBRARY_INVALID, f"{each.pointer or '/'}: {described(each)}")
        for each in violations(schema, dict(document))
    )


def read_library(directory: Path) -> Library:
    """The library in ``directory``, read and judged against its contract. It never writes."""
    try:
        raw = read_regular(directory / LIBRARY_FILE, TOML_CAP_BYTES)
    except FileNotFoundError:
        return Library(directory, None, {})
    except OSError as refusal:  # not a regular file, past the cap, or refused by the system
        message = (
            f"the machine library can't be read ({type(refusal).__name__}), so no machine is taken from it"
        )
        return Library(directory, None, {}, (_finding(directory, LIBRARY_UNREADABLE, message),))
    return judge_library(directory, raw)


def judge_library(directory: Path, raw: bytes) -> Library:
    """The library that the bytes ``raw`` are, judged against the contract: what a write checks before it installs."""
    try:
        document = tomllib.loads(raw.decode())
    except (ValueError, RecursionError) as refusal:
        position = parse_error_position(refusal, raw.decode(errors="replace"))
        where = "" if position[0] is None else f" at line {position[0]}"
        message = f"the machine library isn't valid TOML{where}, so no machine is taken from it"
        return Library(directory, raw, {}, (_finding(directory, LIBRARY_INVALID, message),))
    if depth_over(document, MAX_DEPTH) > MAX_DEPTH:
        message = "the machine library nests tables deeper than it allows, so no machine is taken from it"
        return Library(directory, raw, {}, (_finding(directory, LIBRARY_INVALID, message),))
    found = contract_findings(directory, document)
    return Library(directory, raw, {} if found else document, found)


def open_library(directory: Path, *, held: bool = False) -> Library:
    """:func:`read_library`, after recovering a write that a kill left: under the library lock, each ``plan.json``
    is rolled back or finished, and its warnings (``write.recovered``, ``write.conflict``) come with the
    library. Nothing is written, and no lock taken, when no plan is pending. ``held`` says the caller already holds
    the library lock, which a second take would wait on."""
    if not pending_paths(directory, LIBRARY):
        return read_library(directory)
    if held:
        return _recovered(directory)
    with hold_library_lock(directory):
        return _recovered(directory)


def _recovered(directory: Path) -> Library:
    recovered = recover_one_path_writes(directory, LIBRARY)
    library = read_library(directory)
    if isinstance(recovered, Finding):
        return Library(directory, library.raw, {}, (recovered, *library.findings))
    return Library(directory, library.raw, library.entries, (*recovered, *library.findings))


def write_library(library: Library, goal: bytes) -> OnePathResult:
    """Replace the library file with ``goal``, from the bytes ``library`` read, by the one-path write. The caller
    holds the library lock, and ``goal`` has been judged against the contract."""
    start = None if library.raw is None else sha256_of(library.raw)
    return write_one_path(library.directory, OnePathWrite(LIBRARY_FILE, start, goal), LIBRARY)
