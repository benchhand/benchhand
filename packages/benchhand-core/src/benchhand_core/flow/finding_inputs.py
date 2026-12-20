# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The inputs each finding depends on, and the attempts they count over every sealed version (spec 001, FR-070).

`finding_inputs_sha256` derives `FindingObservation.inputs_sha256` of one finding after the phase replay's
`Replay.fingerprint` (`tools/replay/phase_replay/replay.py`, the oracle): the sha256 of the sealed version's view of
the finding's subject and of its run's own inputs. A finding on a part reads that part's `source_sha256` from the
sealed manifest. A finding on an assembly operation reads the operation as the version's sealed record holds it,
with the sealed `source_sha256` of each part it names, `part`, `into` and each entry of `closes`, as the assembly
checker resolves them, each resolved to one occurrence (`Inventory.resolve`): an `@` name an explicit occurrence, a
bare PN its one occurrence. An operation that names a sub-build, or a part that doesn't resolve, has no digest: the
sealed record states no inputs it could be checked against, so its count is absent. Nor has an operation the sealed
record's operation list doesn't hold: the finding names an operation, so the whole design never stands in for it
(review fix8 of PR #782, rule 2). A subject that names both a PN and an operation is judged on the operation, and has
no digest unless the operation names that PN, never on the PN alone (lead ruling 3 on review fix7 of PR #782).

Any other subject, one that names no operation and no PN, depends on the whole design, and nothing sealed states
which of its files the run read: the staged build's `inputs` are every record file,
which the seal requires (`storage.seal`), so workflow state such as the stage, the dispositions, the evidence
ledger or a selection refresh would count as a change. Such a finding's digest is that of its run's explicitly
recorded inputs only, and None when the run records none (lead ruling on review fix6 of PR #782, rule 5).

The run's explicitly recorded inputs are the `dependencies` of its result packet, less the whole-record ones
(`version_manifest`, `assembly_yaml`, `interfaces_yaml`), which only the subject's own inputs replace, and the other
inputs its bundle's verified manifest records (`BundleManifest.inputs`). A digest that can't be derived is None: a
part the sealed manifest holds no source sha256 for, an operation that names such a part or a name the sealed
record doesn't resolve, a version whose parts or sealed record don't read, a sealed record whose operations are
unknown, or a finding on the whole design whose run records no input of its own. An unknown digest makes the
finding's count absent until a run that reads ends its attempts (`routing.count_attempts`), so it never reads as an
unchanged rerun nor as another attempt.

`attempts_by_version` counts, over every version in `history` in order, the runs on changed inputs
(`routing.AttemptCounter`) and gives each version's count by `FindingRef`. A run is its check bundle's folder and the
check id its verified manifest records (`Packet.check`), so two checks never share a streak. A packet whose manifest
records no check id can't be told from another check's, so its folder is unread on its version, and its findings'
counts, and those of every check of that folder, are absent until a run that reads ends them (review fix8 of PR #782,
rule 4). A partial packet, `complete: false`, ends no streak of an obligation it gives no outcome or finding for:
that streak's count is absent instead (rule 5). A stale check bundle drops only its own run: the version's verified
packets still count, a pass among them ending its run's attempts, and a finding whose attempts rest on the stale run
has no count until that run ends them on a version that reads. A stale version's verified packets get their counts
too, so the owner's question about one of their findings never rests on whether the version's findings can all be
given (rule 3). `read_history` gives no history when the project's labels can't all be listed, so no count spans a
version it can't see, and every listed label whose version doesn't read, such as a claim that is truncated or whose
manifest or folder is gone, stays in the history with no run read, so no count spans it either (rule 1).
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

from benchhand_core.flow.activation import SealedVersion, read_sealed_version, sealed_version
from benchhand_core.flow.routing import (
    AttemptCounter,
    FindingKey,
    FindingObservation,
    FindingRef,
    RunId,
    VersionObservation,
)
from benchhand_core.record.evidence.built import BundleKind, Packet
from benchhand_core.record.impact.sides import NoSide, Side, version_side
from benchhand_core.record.model import Record, as_json
from benchhand_core.record.rules.assembly import Occurrence
from benchhand_core.storage.labels import taken_labels
from benchhand_core.storage.layout import ProjectLayout

__all__ = [
    "Assembly",
    "Seal",
    "SealedDesign",
    "attempts_by_version",
    "finding_inputs_sha256",
    "read_history",
    "sealed_designs",
]

WHOLE_RECORD_DEPENDENCIES = ("version_manifest", "assembly_yaml", "interfaces_yaml")
"""The dependencies of a run that stand for the whole record. A finding with a subject reads the subject's own
inputs instead; a finding on the whole design reads none of them."""


@dataclass(frozen=True)
class Assembly:
    """A sealed record's assembly operations by id, as its file states them, and `resolve`, which gives the PN of
    the one occurrence a name of an operation's `part`, `into` or `closes` resolves to, as the assembly checker resolves it
    (`Inventory.resolve`); None for a name that resolves to none, a sub-build's id among them."""

    operations: Mapping[str, Mapping[str, Any]]
    resolve: Callable[[str], str | None]


@dataclass(frozen=True)
class SealedDesign:
    """What the verified record snapshot of one sealed version gives the digests: its assembly (None when the snapshot
    doesn't read or its operations are unknown) and the sha256 of the version manifest the snapshot was checked
    against."""

    assembly: Assembly | None
    manifest_sha256: str | None


UNREAD = SealedDesign(None, None)
"""The design of a version whose record snapshot doesn't read."""

_UNKNOWN: Any = object()
"""The inputs of a subject that can't be derived."""


@dataclass(frozen=True)
class Seal:
    """What one sealed version gives a finding's digest: its parts' `source_sha256` by PN (None when its parts
    didn't read), and its sealed record's assembly (None when it doesn't read or its operations are unknown), read
    only when a finding needs it."""

    parts: Mapping[str, str | None] | None
    assembly: Callable[[], Assembly | None]


def _sha256(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _part_inputs(seal: Seal, pn: str) -> Any:
    sha = None if seal.parts is None else seal.parts.get(pn)
    return _UNKNOWN if sha is None else {"part": sha}


def _operation_names(operation: Mapping[str, Any]) -> list[str] | None:
    """Every part reference `operation` names, as the assembly checker resolves them (`assembly_steps._resolved`):
    `part`, `into` and each entry of `closes`; None when `closes` isn't a list of names."""
    names = [str(operation[key]) for key in ("part", "into") if operation.get(key) is not None]
    closes = operation.get("closes") or []
    if not isinstance(closes, list):
        return None
    return names + [str(name) for name in closes]


def _operation_inputs(seal: Seal, operation: str) -> Any:
    """The operation as the sealed record states it and the sha256 of the parts it names; `_UNKNOWN` when the parts
    or the record don't read, its operations are unknown, its operation list holds no such operation, or a name the
    operation holds, `closes` among them, doesn't resolve to a part with a sealed source sha256."""
    assembly = seal.assembly()
    if assembly is None or seal.parts is None:
        return _UNKNOWN
    found = assembly.operations.get(operation)
    names = None if found is None else _operation_names(found)
    if names is None:
        return _UNKNOWN
    pns = [assembly.resolve(name) for name in names]
    shas = {pn: seal.parts.get(pn) for pn in pns if pn is not None}
    if None in pns or None in shas.values():
        return _UNKNOWN
    return {"operation": found, "parts": shas}


def _subject_inputs(seal: Seal, subject: Mapping[str, Any]) -> Any:
    """What the subject depends on in the seal: its operation's or its part's sealed inputs, None for the whole
    design, of which nothing sealed states what the run read, and `_UNKNOWN` when they can't be read. A subject that
    names an operation and a PN is judged on the operation, and has no digest unless the operation names that PN
    and its inputs read, never on the PN alone."""
    pn = subject.get("PN")
    if subject.get("assembly_operation") is not None:
        inputs = _operation_inputs(seal, str(subject["assembly_operation"]))
        if pn is None or (isinstance(inputs, dict) and str(pn) in inputs["parts"]):
            return inputs
        return _UNKNOWN
    if pn is not None:
        return _part_inputs(seal, str(pn))
    return None


def finding_inputs_sha256(
    seal: Seal,
    dependencies: Mapping[str, str],
    subject: Mapping[str, Any],
    recorded: Mapping[str, str] | None = None,
) -> str | None:
    """The sha256 of what a finding on `subject` depends on in the version `seal` reads, given the `dependencies`
    of its run and the other inputs its bundle's manifest records (`recorded`); None when it can't be derived. A
    finding on the whole design reads its run's explicit inputs only, so a run that records none gives None."""
    inputs = _subject_inputs(seal, subject)
    own = {name: sha for name, sha in dependencies.items() if name not in WHOLE_RECORD_DEPENDENCIES}
    if inputs is _UNKNOWN or (inputs is None and not own and not recorded):
        return None
    found: dict[str, Any] = {"run": own}
    if inputs is not None:
        found["subject"] = inputs
    if recorded:
        found["inputs"] = dict(recorded)
    return _sha256(found)


def _run(packet: Packet) -> str:
    """The bundle a packet's run is of across versions: the check's folder name."""
    return packet.bundle.rsplit("/", 1)[-1]


def _stream(packet: Packet) -> RunId:
    """The run a packet is of across versions: its folder and the check id its verified manifest records."""
    return _run(packet), packet.check


def _subject_text(subject: Mapping[str, Any]) -> str:
    return ",".join(f"{key}={value}" for key, value in sorted(subject.items()))


def _observed(seal: Seal, packet: Packet) -> list[tuple[FindingRef, FindingObservation]]:
    """Each finding of `packet` with its key on the version and what it observes. A packet whose manifest records
    no check id gives no digest: its run can't be told from another check's."""
    dependencies = packet.data.get("dependencies") or {}
    found = []
    for finding in packet.data.get("findings", []):
        subject = finding.get("subject") or {}
        key = FindingKey(_run(packet), finding["code"], _subject_text(subject), packet.check)
        digest = None
        if packet.check is not None:
            digest = finding_inputs_sha256(seal, dependencies, subject, packet.inputs)
        observation = FindingObservation(key, Outcome(finding["outcome"]), digest, finding.get("obligation"))
        found.append(((packet.bundle, packet.manifest_sha256, finding["id"]), observation))
    return found


def _covered(packet: Packet) -> frozenset[str]:
    """The obligations `packet` gives a result for: an outcome or a finding."""
    outcomes = [entry.get("obligation") for entry in packet.data.get("outcomes", [])]
    findings = [entry.get("obligation") for entry in packet.data.get("findings", [])]
    return frozenset(str(name) for name in (*outcomes, *findings) if name is not None)


def _observation(
    sealed: SealedVersion, pairs: list[tuple[FindingRef, FindingObservation]]
) -> VersionObservation:
    """What the counter reads of `sealed`: its packets' runs and findings, its partial runs' covered obligations,
    and its unread runs, a stale bundle's or one whose manifest records no check id among them."""
    unread = _unread(sealed)
    if unread is not None:
        unread |= {_run(packet) for packet in sealed.packets if packet.check is None}
    partial = {
        _stream(packet): _covered(packet) for packet in sealed.packets if packet.data.get("complete") is False
    }
    runs = frozenset(_stream(packet) for packet in sealed.packets)
    return VersionObservation(runs, tuple(obs for _, obs in pairs), unread, partial)


def _seal(sealed: SealedVersion, read: Callable[[], SealedDesign]) -> Seal:
    """The seal of `sealed`, whose record snapshot `read` reads when a finding needs it. A snapshot checked against
    another manifest than the version's doesn't read, so nothing rests on it (fail closed)."""
    if sealed.version.manifest_sha256 is None or sealed.parts is None:
        return Seal(None, lambda: None)
    parts = {part.pn: part.source_sha256 for part in sealed.parts}

    @cache
    def assembly() -> Assembly | None:
        found = read()
        return found.assembly if found.manifest_sha256 == sealed.version.manifest_sha256 else None

    return Seal(parts, assembly)


def _number(label: str) -> int:
    return int(label.removeprefix("v"))


def _unread(sealed: SealedVersion) -> frozenset[str] | None:
    """The runs of `sealed` that don't read: its stale bundles' runs, every run (None) when its manifest didn't read
    or they aren't known."""
    if sealed.version.manifest_sha256 is None:
        return None
    return sealed.stale_runs if sealed.stale else frozenset()


def attempts_by_version(
    history: Mapping[str, SealedVersion] | None, designs: Callable[[str], SealedDesign]
) -> dict[str, dict[FindingRef, int]]:
    """The attempts of each finding on each version of `history` (by label), counted over the versions up to it in
    order (`routing.AttemptCounter`), reading each version once; none when the history isn't known whole (None,
    `read_history`). `designs` reads what the verified record snapshot of a version gives the digests by label
    (`sealed_designs`). A finding that isn't failing or unknown, or whose count rests on a run that didn't read or
    on an unknown digest, has no entry. A version with a stale check bundle gets the entries of its verified
    packets, which still count, and give their own counts."""
    if history is None:
        return {}
    counter = AttemptCounter()
    found: dict[str, dict[FindingRef, int]] = {}
    for label in sorted(history, key=_number):
        sealed = history[label]
        seal = _seal(sealed, partial(designs, label))
        pairs = [pair for packet in sealed.packets for pair in _observed(seal, packet)]
        counts = counter.observe(_observation(sealed, pairs))
        if sealed.version.manifest_sha256 is not None:
            found[label] = {ref: counts[obs.key] for ref, obs in pairs if obs.key in counts}
    return found


def sealed_designs(
    root: Path, record: Record, *, legacy_record: bool = False
) -> Callable[[str], SealedDesign]:
    """A reader of what the verified record snapshot of each sealed version of the project at `root` gives the
    digests (`SealedDesign`), which reads each version once; `UNREAD` for a version that holds no snapshot. Its
    assembly is None when its operations are unknown or not recorded, so an operation it lacks is never taken for one
    it confirms absent."""

    @cache
    def read(label: str) -> SealedDesign:
        side = version_side(root, record, label, legacy_record=legacy_record)
        if isinstance(side, NoSide) or side.since is None:
            return UNREAD
        return SealedDesign(_sealed_assembly(side), side.since.manifest_sha256)

    return read


def _sealed_assembly(side: Side) -> Assembly | None:
    """The assembly of the sealed record `side` holds, its names resolved against the sealed inventory; None when
    its operations are unknown or not recorded."""
    listed = side.record.assembly.operations
    if not isinstance(listed, list):
        return None
    inventory = side.inventory

    def resolve(name: str) -> str | None:
        found = inventory.resolve(name)
        return found.pn if isinstance(found, Occurrence) else None

    return Assembly({op.id: as_json(op) for op in listed}, resolve)


def _unread_version(label: str) -> SealedVersion:
    """What the history holds for `label`, which the project lists but whose version doesn't read as the gates read
    one: a version none of whose runs read, so no count spans it. A claim that doesn't parse, a folder or manifest
    that is gone, or a folder no version was sealed in all leave it so: the label was taken, and nothing tells
    whether a run on it gave or ended a finding (review fix8 of PR #782, rule 1)."""
    return sealed_version(label, None, (), frozenset(BundleKind))


def read_history(
    root: Path, record: Record, sealed: Mapping[str, SealedVersion], *, legacy_record: bool = False
) -> dict[str, SealedVersion] | None:
    """Every sealed version of the project at `root`, by label: `sealed` as given, and each other label the project
    holds read as the gates read one. Each listed label whose version doesn't read, such as one whose claim is
    truncated or whose manifest or folder is gone, stays in with no run read (`_unread_version`), so no count spans
    it. None when the labels can't all be listed, even after some were, so no count spans a version that can't be
    seen."""
    try:
        labels = set(taken_labels(ProjectLayout(root, legacy_record=legacy_record)))
    except OSError:
        return None
    history = dict(sealed)
    for label in sorted(labels - sealed.keys()):
        found = read_sealed_version(root, record, label, legacy_record=legacy_record)
        history[label] = _unread_version(label) if found is None else found
    return history
