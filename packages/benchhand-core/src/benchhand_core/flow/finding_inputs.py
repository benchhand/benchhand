# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The inputs each finding depends on, and the attempts they count over every sealed version (spec 001, FR-070).

`finding_inputs_sha256` derives `FindingObservation.inputs_sha256` of one finding after the phase replay's
`Replay.fingerprint` (`tools/replay/phase_replay/replay.py`, the oracle): the sha256 of the sealed version's view of
the finding's subject and of its run's own inputs. A finding on a part reads that part's `source_sha256` from the
sealed manifest. A finding on an assembly operation reads the operation as the version's sealed record holds it,
with the sealed `source_sha256` of each part it names, each member of a sub-build it installs as one unit among
them. Any other subject, or an operation the sealed record's operation list doesn't hold, depends on the whole
sealed design: its record snapshot's files but the workflow-only ones (`WORKFLOW_ONLY`: the dispositions, the
evidence ledger and the decision records) and product.yaml, whose projection without its workflow state stands for
it (`WORKFLOW_STATE`), read from the verified snapshot, and its parts' `source_sha256`, as the version's verified
manifest lists them. An operation that installs a sub-build as one unit also reads the step's access fingerprints,
where the assembly checker resolves each member of the unit with its composed placement; a step the checker doesn't
resolve, or one that places an occurrence with no sealed source sha256, a member its steps claim among them, has no
digest. Unlike the replay, which
hashes the version manifest's raw bytes there, the seal's own identity, such as the version label, and its workflow
state are left out, so an unchanged rerun on another seal, or after a stage advance, is no attempt; the manifest
digest stays the finding's evidence identity (`FindingRef`).

The run's inputs are the `dependencies` of its result packet, less the whole-record ones (`version_manifest`,
`assembly_yaml`, `interfaces_yaml`), which the subject's own inputs replace, and the other inputs its bundle's
verified manifest records (`BundleManifest.inputs`). A digest that can't be derived is None: a part the sealed
manifest holds no source sha256 for, an operation that names such a part or an occurrence the sealed record
doesn't place, a version whose parts or sealed record don't read, a sealed record whose operations are unknown
or a sealed design whose manifest lists no product.yaml or whose snapshot doesn't read against the same manifest.
An unknown digest makes the finding's count absent until a run that reads ends its attempts
(`routing.count_attempts`), so it never reads as an unchanged rerun nor as another attempt.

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
from dataclasses import dataclass, field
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
from benchhand_core.record import documents
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.built import Packet
from benchhand_core.record.impact.sides import NoSide, Side, version_side
from benchhand_core.record.model import Assembly as RecordAssembly
from benchhand_core.record.model import Record, as_json
from benchhand_core.record.rules.assembly import AssemblyTooLargeError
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
inputs instead."""


def _snapshot_key(path: str) -> str:
    """The key of a design file `path` in a version manifest's record snapshot."""
    return f"record/{path.removeprefix(f'{documents.DESIGN}/')}"


WORKFLOW_ONLY = tuple(
    _snapshot_key(path)
    for path in (
        f"{documents.MANUFACTURING_DIR}/findings.yaml",
        f"{documents.MANUFACTURING_DIR}/evidence.yaml",
        f"{documents.DECISIONS_DIR}/",
    )
)
"""The keys of the record snapshot files that hold workflow metadata only, as prefixes: the findings' dispositions,
the evidence ledger and the decision records. The sealed design leaves them out, so recording a disposition, a
ledger entry or a decision is no change of design; a run that reads one records it among its own inputs
(`BundleManifest.inputs`)."""

PRODUCT_KEY = _snapshot_key(documents.PRODUCT.path)
"""The key of product.yaml in a record snapshot. The sealed design holds its projection (`WORKFLOW_STATE`) instead of
its bytes."""

WORKFLOW_STATE = ("stage", "recheck_from", "frozen", "change", "commitments", "release_purpose")
"""The keys of product.yaml's `flow` that hold workflow state, which the flow engine's steps and the owner's
commitments write: the sealed design's projection of product.yaml leaves them out and keeps every other value, the
technical settings such as `flow.profile` among them (spec 001, FR-070, amended 2026-12-20)."""


def _no_access(_operation: str) -> Mapping[str, str] | None:
    return None


@dataclass(frozen=True)
class Assembly:
    """A sealed record's assembly operations by id, as its file states them, the PN of each explicit occurrence id,
    and the PN of each member of each sub-build by its subassembly id: the subassembly's own members and those of the
    subassemblies nested below it, None for an occurrence it names that the record doesn't list. A subassembly id
    defined more than once has the one unknown member None. `access` gives the access fingerprints of an operation by
    id, as the assembly checker resolves the unit it installs (`fingerprints.access_fingerprints`): each member it
    holds, the steps' own claims among them, with its composed placement; None when they can't be formed: the checker
    doesn't resolve the step, or an occurrence it places has no sealed source sha256."""

    operations: Mapping[str, Mapping[str, Any]]
    occurrences: Mapping[str, str]
    units: Mapping[str, tuple[str | None, ...]] = field(default_factory=dict)
    access: Callable[[str], Mapping[str, str] | None] = _no_access


@dataclass(frozen=True)
class SealedDesign:
    """What the verified record snapshot of one sealed version gives the digests: its assembly (None when the snapshot
    doesn't read or its operations are unknown), the sha256 of its product.yaml projection (`WORKFLOW_STATE`; None
    when the snapshot doesn't read) and the sha256 of the version manifest the snapshot was checked against."""

    assembly: Assembly | None
    product_sha256: str | None
    manifest_sha256: str | None


UNREAD = SealedDesign(None, None, None)
"""The design of a version whose record snapshot doesn't read."""

_UNKNOWN: Any = object()
"""The inputs of a subject that can't be derived."""


@dataclass(frozen=True)
class Seal:
    """What one sealed version gives a finding's digest: the sha256 of its sealed design (`design`, see the module;
    None when it can't be derived), its parts' `source_sha256` by PN (None when its parts didn't read), and its
    sealed record's assembly (None when it doesn't read or its operations are unknown). The design and the assembly
    are read only when a finding needs them."""

    design: Callable[[], str | None]
    parts: Mapping[str, str | None] | None
    assembly: Callable[[], Assembly | None]


def _sha256(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _part_inputs(seal: Seal, pn: str) -> Any:
    sha = None if seal.parts is None else seal.parts.get(pn)
    return _UNKNOWN if sha is None else {"part": sha}


def _named_parts(assembly: Assembly, operation: Mapping[str, Any]) -> list[str | None]:
    """The PN of each part `operation` names, `part` and `into`: through the occurrence an `@` name places, and each
    member of the sub-build a subassembly id names (`assembly.tsp` `assembly_operation.part`); None for an occurrence
    the sealed record doesn't place."""
    names = [str(operation[key]) for key in ("part", "into") if operation.get(key) is not None]
    found: list[str | None] = []
    for name in names:
        if name.startswith("@"):
            found.append(assembly.occurrences.get(name[1:]))
        elif name in assembly.units:
            found.extend(assembly.units[name])
        else:
            found.append(assembly.occurrences.get(name, name))
    return found


def _operation_inputs(seal: Seal, operation: str) -> Any:
    """The operation as the sealed record states it and the sha256 of the parts it names, None when the sealed
    record's operation list holds no such operation, and `_UNKNOWN` when the parts or the record don't read, its
    operations are unknown, or a part it names has no sealed source sha256."""
    assembly = seal.assembly()
    if assembly is None or seal.parts is None:
        return _UNKNOWN
    found = assembly.operations.get(operation)
    if found is None:
        return None
    pns = _named_parts(assembly, found)
    shas = {pn: seal.parts.get(pn) for pn in pns if pn is not None}
    if None in pns or None in shas.values():
        return _UNKNOWN
    if not _installs_unit(assembly, found):
        return {"operation": found, "parts": shas}
    access = assembly.access(operation)
    return _UNKNOWN if access is None else {"operation": found, "parts": shas, "access": dict(access)}


def _installs_unit(assembly: Assembly, operation: Mapping[str, Any]) -> bool:
    """Whether `operation` names a sub-build as one unit, as its `part` or `into`."""
    return any(operation.get(key) in assembly.units for key in ("part", "into"))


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
    design = seal.design()
    return _UNKNOWN if design is None else {"version": design}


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


def _design_sha256(
    sealed: SealedVersion, parts: Mapping[str, str | None], product_sha256: str | None
) -> str | None:
    """The sha256 of the sealed design of `sealed`: its record snapshot's files but the workflow-only ones
    (`WORKFLOW_ONLY`) and product.yaml, whose projection `product_sha256` stands for it (`WORKFLOW_STATE`), and its
    parts' source sha256, as its verified manifest lists them; None when it lists no product.yaml, the projection
    wasn't derived or a part has no source sha256."""
    design = {
        path: sha
        for path, sha in sealed.record.items()
        if not path.startswith(WORKFLOW_ONLY) and path != PRODUCT_KEY
    }
    if PRODUCT_KEY not in sealed.record or product_sha256 is None or None in parts.values():
        return None
    return _sha256({"record": design, "product": product_sha256, "parts": dict(parts)})


def _seal(sealed: SealedVersion, read: Callable[[], SealedDesign]) -> Seal:
    """The seal of `sealed`, whose record snapshot `read` reads when a finding needs it. A snapshot checked against
    another manifest than the version's doesn't read, so nothing rests on it (fail closed)."""
    if sealed.version.manifest_sha256 is None or sealed.parts is None:
        return Seal(lambda: None, None, lambda: None)
    parts = {part.pn: part.source_sha256 for part in sealed.parts}

    @cache
    def design() -> SealedDesign:
        found = read()
        return found if found.manifest_sha256 == sealed.version.manifest_sha256 else UNREAD

    return Seal(
        cache(lambda: _design_sha256(sealed, parts, design().product_sha256)),
        parts,
        lambda: design().assembly,
    )


def _number(label: str) -> int:
    return int(label.removeprefix("v"))


def _unread(sealed: SealedVersion) -> frozenset[str] | None:
    """The runs of `sealed` that don't read: its stale bundles' runs, every run (None) when its manifest didn't read
    or they aren't known."""
    if sealed.version.manifest_sha256 is None:
        return None
    return sealed.stale_runs if sealed.stale else frozenset()


def attempts_by_version(
    history: Mapping[str, SealedVersion], designs: Callable[[str], SealedDesign]
) -> dict[str, dict[FindingRef, int]]:
    """The attempts of each finding on each version of `history` (by label), counted over the versions up to it in
    order (`routing.AttemptCounter`), reading each version once. `designs` reads what the verified record snapshot of
    a version gives the digests by label (`sealed_designs`). A finding that isn't failing or unknown, or whose count
    rests on a run that didn't read or on an unknown digest, has no entry. A version with a stale check bundle gets
    no entry, but its verified packets still count."""
    counter = AttemptCounter()
    found: dict[str, dict[FindingRef, int]] = {}
    for label in sorted(history, key=_number):
        sealed = history[label]
        seal = _seal(sealed, partial(designs, label))
        pairs = [pair for packet in sealed.packets for pair in _observed(seal, packet)]
        runs = frozenset(_run(packet) for packet in sealed.packets)
        observed = VersionObservation(runs, tuple(obs for _, obs in pairs), _unread(sealed))
        counts = counter.observe(observed)
        if not sealed.stale and sealed.version.manifest_sha256 is not None:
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
        return SealedDesign(_sealed_assembly(side), _product_sha256(side.record), side.since.manifest_sha256)

    return read


def _product_sha256(record: Record) -> str:
    """The sha256 of `record`'s product.yaml without its workflow state (`WORKFLOW_STATE`)."""
    product = as_json(record.product)
    flow = product.get("flow")
    if isinstance(flow, Mapping):
        product["flow"] = {key: value for key, value in flow.items() if key not in WORKFLOW_STATE}
    return _sha256(product)


def _sealed_assembly(side: Side) -> Assembly | None:
    """The assembly of the sealed record `side` holds; None when its operations are unknown or not recorded."""
    snapshot = side.record
    listed = snapshot.assembly.operations
    if not isinstance(listed, list):
        return None
    occurrences = {occurrence.id: occurrence.pn for occurrence in snapshot.assembly.occurrences or ()}
    operations = {op.id: as_json(op) for op in listed}
    return Assembly(operations, occurrences, _units(snapshot.assembly, occurrences), partial(_access, side))


def _access(side: Side, operation: str) -> Mapping[str, str] | None:
    """The access fingerprints of `operation` on the sealed record `side` holds, as the assembly checker resolves the
    step and the unit it installs (`fingerprints.resolved_access_fingerprints`); None when the checker doesn't
    resolve the step, an occurrence it places, a member of the unit among them, has no sealed source sha256, or the
    record is past the size budget."""
    try:
        return fp.resolved_access_fingerprints(side.record_view(), side.inventory, operation, side.geometry)
    except AssemblyTooLargeError:
        return None


def _units(assembly: RecordAssembly, occurrences: Mapping[str, str]) -> dict[str, tuple[str | None, ...]]:
    """The PN of each member of each sub-build by its subassembly id (`Assembly.units`)."""
    own: dict[str, tuple[str | None, ...]] = {}
    children: dict[str, list[str]] = {}
    for sub in assembly.subassemblies:
        if sub.id in own:
            own[sub.id] = (None,)
            continue
        refs = (occurrences.get(ref[1:]) if ref.startswith("@") else None for ref in sub.occurrences or ())
        own[sub.id] = (*(sub.parts or ()), *refs)
        if sub.parent is not None:
            children.setdefault(sub.parent, []).append(sub.id)
    return {ident: _below(ident, own, children) for ident in own}


def _below(
    ident: str, own: Mapping[str, tuple[str | None, ...]], children: Mapping[str, list[str]]
) -> tuple[str | None, ...]:
    """The members of subassembly `ident` and of every subassembly nested below it, each visited once."""
    seen: set[str] = set()
    stack, found = [ident], []
    while stack:
        current = stack.pop()
        if current not in seen:
            seen.add(current)
            found.extend(own[current])
            stack.extend(children.get(current, ()))
    return tuple(found)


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
