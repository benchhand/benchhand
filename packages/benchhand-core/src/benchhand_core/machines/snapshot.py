# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A version's machine snapshots (design-v8.7 §§3, 7; contract ``store/machine-snapshot``; bead bhn-gp6tx.6).

A save writes each resolved machine to ``.benchhand/version/machines/<process>.json`` as RFC 8785 bytes, and the
manifest's ``machines`` table holds the sha256 of each. A snapshot is a recorded input, not derived from source: a
build reads the machine from it, never from the live library, and a library edit shows as a change at the next save.
:func:`snapshot_documents` gives the bytes by their path in the version tree, and :func:`snapshot_hashes` the
manifest's table (``SaveFacts.machines``). Both are keyed by process, and a key that isn't the process of the machine
it holds, a press brake under ``fdm``, is ``ValueError``: it would name the snapshot and its hash for the wrong
process."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from benchhand_contracts import violations
from benchhand_contracts.models.store.machine_snapshot_schema import (
    MachineFormat,
    MachineProcess,
    MachineSnapshot,
    MachineSource,
)
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.machines.resolve import ResolvedMachine
from benchhand_core.middleware.digest import canonical_json

__all__ = [
    "SNAPSHOT_CAP",
    "SNAPSHOT_DIR",
    "parse_snapshot",
    "read_snapshot",
    "read_snapshot_bytes",
    "snapshot",
    "snapshot_bytes",
    "snapshot_documents",
    "snapshot_hashes",
]

SNAPSHOT_DIR = ".benchhand/version/machines"
SNAPSHOT_CAP: Final = 1 << 20
"""The most bytes of one snapshot :func:`read_snapshot_bytes` reads."""
_SCHEMA = contract_id("store/machine-snapshot.schema.json")
FORMATS = {
    "fdm": MachineFormat.benchhand_machine_fdm_1,
    "sheet": MachineFormat.benchhand_machine_sheet_1,
}
"""The format of a snapshot of each process: ``benchhand.machine.<process>/1``."""


def snapshot(machine: ResolvedMachine) -> MachineSnapshot:
    """The snapshot of ``machine``: its values and the source of each field."""
    return MachineSnapshot(
        format=FORMATS[machine.process],
        id=machine.id,
        process=MachineProcess(machine.process),
        machine=machine.model,
        provenance={name: MachineSource(source) for name, source in machine.provenance.items()},
    )


def snapshot_bytes(machine: ResolvedMachine) -> bytes:
    """The RFC 8785 bytes of ``machine``'s snapshot."""
    return canonical_json(snapshot(machine).model_dump(mode="json", exclude_none=True))


def _by_process(machines: Mapping[str, ResolvedMachine]) -> Mapping[str, ResolvedMachine]:
    """``machines``, once each key is the process of the machine it holds; else ``ValueError``."""
    for process, machine in machines.items():
        if machine.process != process:
            raise ValueError(f"the machine under {process} is the {machine.process} machine {machine.id}")
    return machines


def snapshot_documents(machines: Mapping[str, ResolvedMachine]) -> dict[str, bytes]:
    """The snapshot bytes of each resolved machine, by process, at their paths in the version tree. ``ValueError``
    for a key that isn't its machine's process."""
    return {
        f"{SNAPSHOT_DIR}/{process}.json": snapshot_bytes(machine)
        for process, machine in _by_process(machines).items()
    }


def snapshot_hashes(machines: Mapping[str, ResolvedMachine]) -> dict[str, str]:
    """The sha256 of each snapshot's bytes, by process: the manifest's ``machines`` table. ``ValueError`` for a key
    that isn't its machine's process."""
    return {
        process: hashlib.sha256(snapshot_bytes(machine)).hexdigest()
        for process, machine in _by_process(machines).items()
    }


def read_snapshot_bytes(source: Path, process: str) -> bytes | None:
    """The bytes of the machine snapshot of ``process`` in the version tree ``source``,
    ``<SNAPSHOT_DIR>/<process>.json``, read once with no link followed; None when there is none. ``ValueError`` for
    one that isn't a regular file or is past :data:`SNAPSHOT_CAP`."""
    path = source / SNAPSHOT_DIR / f"{process}.json"
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise ValueError(f"{path.name} isn't a regular file")
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError:
        return None
    with os.fdopen(descriptor, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError(f"{path.name} isn't a regular file")
        data = file.read(SNAPSHOT_CAP + 1)
    if len(data) > SNAPSHOT_CAP:
        raise ValueError(f"{path.name} is past {SNAPSHOT_CAP} bytes")
    return data


def parse_snapshot(data: bytes, process: str) -> MachineSnapshot:
    """The snapshot of ``process`` the bytes ``data`` hold, checked against the published schema before the model
    reads them, so a format, process and machine that don't agree, or a boolean where a number goes, is refused, never
    coerced. ``ValueError`` for bytes that aren't such a snapshot, or that hold another process's machine."""
    try:
        document = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as broken:
        raise ValueError(f"the {process} snapshot isn't JSON: {broken}") from None
    broken = violations(_SCHEMA, document)
    if broken:
        first = broken[0]
        raise ValueError(
            f"the {process} snapshot breaks its contract at {first.pointer or '/'}: {first.message[:200]}"
        )
    found = MachineSnapshot.model_validate(document)
    if found.process.value != process:
        raise ValueError(f"the {process} snapshot holds the machine of {found.process.value}")
    return found


def read_snapshot(source: Path, process: str) -> MachineSnapshot | None:
    """The machine snapshot of ``process`` in the version tree ``source``, read once with no link followed
    (:func:`read_snapshot_bytes`) and parsed against its contract (:func:`parse_snapshot`); None when there is
    none. ``ValueError`` for one either refuses."""
    data = read_snapshot_bytes(source, process)
    return None if data is None else parse_snapshot(data, process)
