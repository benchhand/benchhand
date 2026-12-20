# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The inputs each finding depends on, and the attempts they count over every sealed version (spec 001, FR-070).

`finding_inputs_sha256` derives `FindingObservation.inputs_sha256` of one finding after the phase replay's
`Replay.fingerprint` (`tools/replay/phase_replay/replay.py`, the oracle): the sha256 of the sealed version's view of
the finding's subject and of its run's own inputs. A finding on a part reads that part's `source_sha256` from the
sealed manifest. A finding on an assembly operation reads the operation as the version's sealed record holds it,
with the sealed `source_sha256` of each part it names. Any other subject, or an operation the sealed record's
operation list doesn't hold, depends on the whole sealed design: its record snapshot's files and its parts'
`source_sha256`, as the version's verified manifest lists them. Unlike the replay, which hashes the version
manifest's raw bytes there, the seal's own identity, such as the version label, is left out, so an unchanged
rerun on another seal is no attempt; the manifest digest stays the finding's evidence identity (`FindingRef`).

The run's inputs are the `dependencies` of its result packet, less the whole-record ones (`version_manifest`,
`assembly_yaml`, `interfaces_yaml`), which the subject's own inputs replace, and the other inputs its bundle's
verified manifest records (`BundleManifest.inputs`). A digest that can't be derived is None: a part the sealed
manifest holds no source sha256 for, an operation that names such a part or an occurrence the sealed record
doesn't place, a version whose parts or sealed record don't read, a sealed record whose operations are unknown
or a sealed design whose manifest lists no record file. An unknown digest counts as changed, so it never reads as
an unchanged rerun.

`attempts_by_version` counts, over every version in `history` in order, the runs on changed inputs
(`routing.AttemptCounter`) and gives each version's count by `FindingRef`. A stale check bundle drops only its own
run: the version's verified packets still count, a pass among them ending its run's attempts, and a finding whose
attempts rest on the stale run has no count until that run ends them on a version that reads. A stale version gets
no counts of its own, as `version_findings` gives it no findings.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache, partial
from pathlib import Path
from typing import Any

from benchhand_contracts.models.record.common_schema import Outcome

from benchhand_core.flow.activation import SealedVersion, read_sealed_version
from benchhand_core.flow.routing import (
    AttemptCounter,
    FindingKey,
    FindingObservation,
    FindingRef,
    VersionObservation,
)
from benchhand_core.flow.snapshot import sealed_record
from benchhand_core.record.evidence.built import Packet
from benchhand_core.record.model import Record, as_json
from benchhand_core.storage.labels import taken_labels
from benchhand_core.storage.layout import ProjectLayout

__all__ = [
    "Assembly",
    "Seal",
    "attempts_by_version",
    "finding_inputs_sha256",
    "read_history",
    "sealed_assembly",
]

WHOLE_RECORD_DEPENDENCIES = ("version_manifest", "assembly_yaml", "interfaces_yaml")
"""The dependencies of a run that stand for the whole record. A finding with a subject reads the subject's own
inputs instead."""

Assembly = tuple[Mapping[str, Mapping[str, Any]], Mapping[str, str]]
"""A sealed record's assembly operations by id, as its file states them, and the PN of each occurrence id."""

_UNKNOWN: Any = object()
"""The inputs of a subject that can't be derived."""


@dataclass(frozen=True)
class Seal:
    """What one sealed version gives a finding's digest: the sha256 of its sealed design (`design_sha256`, see the
    module; None when it can't be derived), its parts' `source_sha256` by PN (None when its parts didn't read), and
    its sealed record's assembly, read only when a finding names an operation (None when it doesn't read or its
    operations are unknown)."""

    design_sha256: str | None
    parts: Mapping[str, str | None] | None
    assembly: Callable[[], Assembly | None]


def _sha256(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _part_inputs(seal: Seal, pn: str) -> Any:
    sha = None if seal.parts is None else seal.parts.get(pn)
    return _UNKNOWN if sha is None else {"part": sha}


def _named_parts(operation: Mapping[str, Any], occurrences: Mapping[str, str]) -> list[str | None]:
    """The PN of each part `operation` names, `part` and `into`, through the occurrence an `@` name places; None
    for an occurrence the sealed record doesn't place."""
    names = [str(operation[key]) for key in ("part", "into") if operation.get(key) is not None]
    return [
        occurrences.get(name[1:]) if name.startswith("@") else occurrences.get(name, name) for name in names
    ]


def _operation_inputs(seal: Seal, operation: str) -> Any:
    """The operation as the sealed record states it and the sha256 of the parts it names, None when the sealed
    record's operation list holds no such operation, and `_UNKNOWN` when the parts or the record don't read, its
    operations are unknown, or a part it names has no sealed source sha256."""
    assembly = seal.assembly()
    if assembly is None or seal.parts is None:
        return _UNKNOWN
    operations, occurrences = assembly
    found = operations.get(operation)
    if found is None:
        return None
    pns = _named_parts(found, occurrences)
    shas = {pn: seal.parts.get(pn) for pn in pns if pn is not None}
    if None in pns or None in shas.values():
        return _UNKNOWN
    return {"operation": found, "parts": shas}


def _subject_inputs(seal: Seal, subject: Mapping[str, Any]) -> Any:
    """What the subject depends on: its part's or its operation's sealed inputs, or the whole sealed design;
    `_UNKNOWN` when they can't be read."""
    inputs = None
    if subject.get("PN") is not None:
        inputs = _part_inputs(seal, str(subject["PN"]))
    elif subject.get("assembly_operation") is not None:
        inputs = _operation_inputs(seal, str(subject["assembly_operation"]))
    if inputs is not None:
        return inputs
    return _UNKNOWN if seal.design_sha256 is None else {"version": seal.design_sha256}


def finding_inputs_sha256(
    seal: Seal,
    dependencies: Mapping[str, str],
    subject: Mapping[str, Any],
    recorded: Mapping[str, str] | None = None,
) -> str | None:
    """The sha256 of what a finding on `subject` depends on in the version `seal` reads, given the `dependencies`
    of its run and the other inputs its bundle's manifest records (`recorded`); None when it can't be derived."""
    inputs = _subject_inputs(seal, subject)
    if inputs is _UNKNOWN:
        return None
    own = {name: sha for name, sha in dependencies.items() if name not in WHOLE_RECORD_DEPENDENCIES}
    found = {"subject": inputs, "run": own}
    if recorded:
        found["inputs"] = dict(recorded)
    return _sha256(found)


def _run(packet: Packet) -> str:
    """The run a packet is of across versions: the check's folder name."""
    return packet.bundle.rsplit("/", 1)[-1]


def _subject_text(subject: Mapping[str, Any]) -> str:
    return ",".join(f"{key}={value}" for key, value in sorted(subject.items()))


def _observed(seal: Seal, packet: Packet) -> list[tuple[FindingRef, FindingObservation]]:
    """Each finding of `packet` with its key on the version and what it observes."""
    dependencies = packet.data.get("dependencies") or {}
    found = []
    for finding in packet.data.get("findings", []):
        subject = finding.get("subject") or {}
        key = FindingKey(_run(packet), finding["code"], _subject_text(subject))
        digest = finding_inputs_sha256(seal, dependencies, subject, packet.inputs)
        observation = FindingObservation(key, Outcome(finding["outcome"]), digest)
        found.append(((packet.bundle, packet.manifest_sha256, finding["id"]), observation))
    return found


def _design_sha256(sealed: SealedVersion, parts: Mapping[str, str | None]) -> str | None:
    """The sha256 of the sealed design of `sealed`: its record snapshot's files and its parts' source sha256, as
    its verified manifest lists them; None when it lists no record file or a part has no source sha256."""
    if not sealed.record or None in parts.values():
        return None
    return _sha256({"record": dict(sealed.record), "parts": dict(parts)})


def _seal(sealed: SealedVersion, assembly: Callable[[], Assembly | None]) -> Seal:
    if sealed.version.manifest_sha256 is None or sealed.parts is None:
        return Seal(None, None, assembly)
    parts = {part.pn: part.source_sha256 for part in sealed.parts}
    return Seal(_design_sha256(sealed, parts), parts, assembly)


def _number(label: str) -> int:
    return int(label.removeprefix("v"))


def _unread(sealed: SealedVersion) -> frozenset[str] | None:
    """The runs of `sealed` that don't read: its stale bundles' runs, every run (None) when its manifest didn't read
    or they aren't known."""
    if sealed.version.manifest_sha256 is None:
        return None
    return sealed.stale_runs if sealed.stale else frozenset()


def attempts_by_version(
    history: Mapping[str, SealedVersion], assembly: Callable[[str], Assembly | None]
) -> dict[str, dict[FindingRef, int]]:
    """The attempts of each finding on each version of `history` (by label), counted over the versions up to it in
    order (`routing.AttemptCounter`), reading each version once. `assembly` reads the assembly of a version's
    sealed record by label. A finding that isn't failing or unknown, or whose count rests on a run that didn't
    read, has no entry. A version with a stale check bundle gets no entry, but its verified packets still count."""
    counter = AttemptCounter()
    found: dict[str, dict[FindingRef, int]] = {}
    for label in sorted(history, key=_number):
        sealed = history[label]
        seal = _seal(sealed, partial(assembly, label))
        pairs = [pair for packet in sealed.packets for pair in _observed(seal, packet)]
        runs = frozenset(_run(packet) for packet in sealed.packets)
        observed = VersionObservation(runs, tuple(obs for _, obs in pairs), _unread(sealed))
        counts = counter.observe(observed)
        if not sealed.stale and sealed.version.manifest_sha256 is not None:
            found[label] = {ref: counts[obs.key] for ref, obs in pairs if obs.key in counts}
    return found


def sealed_assembly(
    root: Path, record: Record, *, legacy_record: bool = False
) -> Callable[[str], Assembly | None]:
    """A reader of the assembly of each sealed version's record of the project at `root`, which reads each version
    once; None for a version that holds no snapshot, or whose operations are unknown or not recorded, so an
    operation it lacks is never taken for one it confirms absent."""

    @cache
    def read(label: str) -> Assembly | None:
        snapshot = sealed_record(root, record, label, legacy_record=legacy_record)
        if snapshot is None:
            return None
        listed = snapshot.assembly.operations
        if not isinstance(listed, list):
            return None
        return {op.id: as_json(op) for op in listed}, {
            occurrence.id: occurrence.pn for occurrence in snapshot.assembly.occurrences or ()
        }

    return read


def read_history(
    root: Path, record: Record, sealed: Mapping[str, SealedVersion], *, legacy_record: bool = False
) -> dict[str, SealedVersion]:
    """Every sealed version of the project at `root`, by label: `sealed` as given, and each other label the project
    holds read as the gates read one. A label that holds no sealed version is left out. When the labels can't be
    listed, only `sealed` is known."""
    try:
        labels = set(taken_labels(ProjectLayout(root, legacy_record=legacy_record)))
    except OSError:
        return dict(sealed)
    history = dict(sealed)
    for label in sorted(labels - sealed.keys()):
        found = read_sealed_version(root, record, label, legacy_record=legacy_record)
        if found is not None:
            history[label] = found
    return history
