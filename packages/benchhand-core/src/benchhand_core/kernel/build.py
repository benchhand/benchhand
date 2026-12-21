# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The checks of ``model.build`` before anything is dispatched (spec 016, FR-015, FR-017, FR-020, FR-072; research
R4).

``prepare`` reads the record once, with no kernel and no provider, and gives either a ``Plan``, the parts to
dispatch grouped by the kernel each header names, or the ``Refused`` findings that the build's envelope carries. A
refused record starts no job and sends no provider request. ``build`` is the one place that dispatches: it calls
``dispatch`` with a plan, and only with a plan.

The checks run in this order, and each stops the build with its findings:

1. **The record budget** (spec 006, FR-055): an ``assembly.yaml`` past its size bound gives its
   ``assembly.too_large`` alone, since nothing past it can be read. So does any document the build reads that the
   reader refused as past a work bound.
2. **Completeness** (spec 007, FR-018, ``record/rules/completeness.py``): a part folder no occurrence places and a
   placed part number with no BOM row, with the findings of every rule the gate depends on: the inventory's (an
   explicit occurrence's ``assembly.unknown_part`` is what covers its missing BOM row) and the nesting check's (a
   cycle of parent links refuses the inventory). A check that couldn't run, for an ``assembly.yaml`` or an
   inventory that didn't read, is never a pass: a refused inventory refuses the build, with
   ``kernel.inventory_refused`` when no rule names why.
3. **The headers** (FR-008, FR-072): each made part's ``model.py`` header is read once through the host's parser,
   a kernel the call names must match every part, and each header must be satisfied by the environment the chosen
   manifest's lock selects. A kernel whose environment the host can't give refuses its parts: the lock selects what
   runs, so a header can't be shown to fit.

Building runs at any stage: nothing here reads the record's stage, and no finding is a verdict over the record
beyond what the build itself needs (FR-015). A key hit runs these checks too (FR-020); ``keys.decide_reuse`` takes
the plan's findings.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.provider.protocol_schema import KernelName
from benchhand_contracts.models.record.part_schema import MakeBuy

from benchhand_core.kernel import header, keys
from benchhand_core.kernel.header import HeaderRefused, PartHeader, TargetEnvironment
from benchhand_core.providers.environments.key import ResolvedDistribution
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordTransactionError
from benchhand_core.record.finding import error
from benchhand_core.record.model import Assembly, as_json
from benchhand_core.record.rules import assembly as assembly_rules
from benchhand_core.record.rules import completeness, nesting
from benchhand_core.record.store import RecordRead, read_consistent, read_pass
from benchhand_core.storage.hashing import PATH_REFUSED, TreeRefusedError, copy_snapshot, snapshot
from benchhand_core.storage.observed import observing
from benchhand_core.storage.record_changes import RecordChanges, compare_record

MODEL_FILE = "model.py"
RECORD_TOO_LARGE = "record.too_large"
INVENTORY_REFUSED = "kernel.inventory_refused"


@dataclass(frozen=True)
class ChosenEnvironment:
    """What a kernel's chosen manifest and lock select: the interpreter and platform, and the locked distributions
    (``kernel.keys.ResolvedEnvironment.distributions``, which spec 010's accessor gives apart from the key)."""

    target: TargetEnvironment
    distributions: tuple[ResolvedDistribution, ...]


class Environments(Protocol):
    """The environment each kernel's chosen manifest selects, known before any provider starts (FR-072)."""

    def chosen(self, kernel: KernelName) -> ChosenEnvironment | None:
        """The kernel's environment, or None when the host can't give it before it starts the provider."""
        ...


def _read_only(root: Path) -> None:
    """Take write permission off every file and folder at and below ``root``, the folders after their files."""
    for folder, _, names in root.walk(top_down=False):
        for name in names:
            os.chmod(folder / name, 0o444)
        os.chmod(folder, 0o555)


def _remove(folder: Path) -> None:
    """Remove ``folder`` and everything below it, giving each folder back its write permission first."""
    for below, _, _ in folder.walk(on_error=lambda _: None):
        try:
            os.chmod(below, 0o700)
        except OSError:
            continue
    shutil.rmtree(folder, ignore_errors=True)


class Snapshot:
    """The private copy of ``design/`` a plan was read from: ``root`` is a folder that holds that copy as its
    ``design/``, so a part's ``model.py`` and every other file of its folder are at their project paths below it.
    ``inputs`` is the sha256 of each file copied, hashed from the bytes copied (``storage.hashing.copy_snapshot``).
    Once copied, every file and folder of it, ``root`` included, is made read-only, so a worker's write to an input
    fails; every output goes to a folder of its own. The mode stops a write, not a worker that changes it back:
    ``changes`` hashes the copy again, which catches any change that lasts.

    One build owns it: ``claim`` answers True once, for the build that runs from it, and that build releases it
    once every worker it started has exited. A plan that no build claims is released by whoever holds it.
    ``release`` removes the copy and is idempotent."""

    def __init__(self, folder: Path, root: Path, inputs: Mapping[str, str]) -> None:
        self._folder = folder
        self.root = root
        self.inputs: Mapping[str, str] = dict(inputs)
        self._lock = threading.Lock()
        self._claimed = False
        self._released = False

    @classmethod
    def take(cls, project: Path, scratch: Path | None = None) -> Snapshot:
        """A fresh copy of ``project``'s ``design/`` in a private folder of its own, below ``scratch`` when given,
        else the system's temporary folder, made read-only. Raises ``TreeRefusedError`` or ``OSError``, with nothing
        left behind, when the tree can't be copied."""
        folder = Path(tempfile.mkdtemp(prefix="benchhand-snapshot-", dir=scratch))
        try:
            root = folder / "project"
            root.mkdir(mode=0o700)
            inputs = copy_snapshot(project, root)
            _read_only(root)
            return cls(folder, root, inputs)
        except BaseException:
            _remove(folder)
            raise

    @property
    def released(self) -> bool:
        with self._lock:
            return self._released

    def claim(self) -> bool:
        """Whether the caller now owns the copy: True once, while it isn't released."""
        with self._lock:
            if self._claimed or self._released:
                return False
            self._claimed = True
            return True

    def changes(self, inputs: Mapping[str, str]) -> RecordChanges | None:
        """How the copy differs from ``inputs`` now, hashed again, or None when it holds exactly their bytes. A copy
        that can't be hashed again, gone or refused, differs in every path."""
        try:
            with observing(_unobserved):
                found = compare_record(inputs, snapshot(self.root))
        except OSError:
            return RecordChanges(changed=(), added=(), removed=tuple(sorted(inputs)))
        return found if found else None

    def release(self) -> None:
        """Remove the copy. A later read of it fails: nothing is ever read from elsewhere in its place."""
        with self._lock:
            self._released = True
        _remove(self._folder)


@dataclass(frozen=True)
class Plan:
    """A record that passed the checks: its made parts with their headers, grouped by kernel in the record's part
    order, the sha256 of each record file below ``design/`` as the checks read it (``storage.hashing.snapshot``),
    the findings that never blocked, and the private ``snapshot`` those checks read, which a build runs from. A
    build reads nothing of the project's own ``design/`` once the snapshot is taken (FR-020)."""

    parts: tuple[PartHeader, ...]
    by_kernel: dict[KernelName, tuple[PartHeader, ...]]
    inputs: Mapping[str, str]
    findings: tuple[Finding, ...] = ()
    snapshot: Snapshot | None = None

    @cached_property
    def inputs_digest(self) -> str:
        """The digest of the plan's full input map (``keys.inputs_digest`` of ``inputs``), computed once per plan: a
        reused part's record must carry it to stand in (FR-020)."""
        return keys.inputs_digest(self.inputs)

    def release(self) -> None:
        """Release the plan's snapshot, for a holder that dispatches no build from it."""
        if self.snapshot is not None:
            self.snapshot.release()


@dataclass(frozen=True)
class Refused:
    """A record the build refuses before any dispatch: the findings of the envelope, an error first."""

    findings: tuple[Finding, ...]


def _is_blocking(finding: Finding) -> bool:
    return finding.severity == Severity.error


def _document_errors(read: RecordRead) -> list[Finding]:
    """The reader's errors on the documents a build reads: the assembly, the BOM and each part record, and any
    transaction error, which means no one state of the record was read."""
    reads = (documents.ASSEMBLY.path, documents.BOM.path)
    found: list[RecordError] = [
        each
        for each in read.errors
        if isinstance(each, RecordTransactionError)
        or each.path in reads
        or each.path.startswith(f"{documents.PARTS_DIR}/")
    ]
    return [finding for each in found for finding in each.findings()]


def _budget(read: RecordRead) -> list[Finding]:
    """FR-055's record budget: the ``assembly.too_large`` of a parsed ``assembly.yaml`` past its bound, and the
    reader's ``record.too_large`` for a document the build reads that it refused as past a work bound."""
    if read.assembly is not None:
        refusal = assembly_rules.too_large(as_json(read.assembly))
        if refusal is not None:
            return [refusal]
    reads = {documents.ASSEMBLY.path, documents.BOM.path}
    return [
        finding
        for each in read.errors
        if each.path in reads or each.path.startswith(f"{documents.PARTS_DIR}/")
        for finding in each.findings()
        if finding.code == RECORD_TOO_LARGE
    ]


def _assembly_gate(read: RecordRead, assembly: Assembly) -> list[Finding]:
    """The blocking findings of every rule FR-017's gate depends on: the inventory's, with each
    ``assembly.unknown_part`` that completeness relies on to cover its occurrence, the nesting check's, which names
    the cycle that refuses an inventory, and completeness's own. A refused inventory always blocks: when no rule
    names why, the build names it."""
    placed, problems = assembly_rules.inventory(assembly, read.parts, read.refused_parts)
    found = [*problems, *nesting.check(assembly, placed), *completeness.check(read, placed)]
    blocking = [each for each in found if _is_blocking(each)]
    if placed.refused and not blocking:
        message = (
            f"{documents.ASSEMBLY.path}'s inventory is refused, so the record's completeness can't be checked"
        )
        blocking.append(error(INVENTORY_REFUSED, documents.ASSEMBLY.path, message))
    return blocking


def _completeness(read: RecordRead) -> list[Finding]:
    """Spec 007's completeness findings, the assembly findings it depends on, and the errors of whatever kept the
    rule from running: a rule that didn't run is no pass."""
    if read.assembly is None:
        return [each for each in _document_errors(read) if _is_blocking(each)] or [
            error(
                "record.missing",
                documents.ASSEMBLY.path,
                f"{documents.ASSEMBLY.path} isn't there, so the record's completeness can't be checked",
            )
        ]
    blocking = _assembly_gate(read, read.assembly)
    unread = [each for each in _document_errors(read) if _is_blocking(each)]
    return blocking + [each for each in unread if each not in blocking]


def _made_parts(read: RecordRead) -> list[str]:
    return sorted(pn for pn, part in read.parts.items() if part.make_buy is MakeBuy.make)


def _headers(root: Path, read: RecordRead) -> tuple[list[PartHeader], list[Finding]]:
    parts: list[PartHeader] = []
    refused: list[Finding] = []
    for pn in _made_parts(read):
        path = f"{documents.PARTS_DIR}/{pn}/{MODEL_FILE}"
        try:
            parts.append(PartHeader(pn, path, header.read_header(root / path, path)))
        except HeaderRefused as refusal:
            refused.append(refusal.finding.model_copy(update={"subject": pn}))
    return parts, refused


def _unavailable(part: PartHeader) -> Finding:
    """A part whose kernel's environment the host can't give: its header can't be shown to fit."""
    return error(
        header.HEADER_INCOMPATIBLE,
        part.path,
        f"{part.path}: the environment of {part.header.kernel.value}'s lock isn't known, so the header can't be "
        "shown to fit it",
        subject=part.pn,
        action="Install the kernel provider, or check its manifest and lock.",
    )


def _fit(parts: Iterable[PartHeader], environments: Environments) -> list[Finding]:
    """One finding for each part whose header the chosen lock doesn't satisfy, in the parts' order."""
    chosen: dict[KernelName, ChosenEnvironment | None] = {}
    found: list[Finding] = []
    for part in parts:
        kernel = part.header.kernel
        if kernel not in chosen:
            chosen[kernel] = environments.chosen(kernel)
        environment = chosen[kernel]
        if environment is None:
            found.append(_unavailable(part))
        else:
            found.extend(header.incompatibilities(part, environment.target, environment.distributions))
    return found


def _header_findings(
    root: Path, read: RecordRead, environments: Environments, kernel: KernelName | None
) -> tuple[list[PartHeader], list[Finding]]:
    parts, found = _headers(root, read)
    if kernel is not None:
        found.extend(header.kernel_mismatches(kernel, parts))
    mismatched = {each.subject for each in found if each.code == header.KERNEL_MISMATCH}
    found.extend(_fit((each for each in parts if each.pn not in mismatched), environments))
    return parts, found


@dataclass(frozen=True)
class _Taken:
    """One pass of the preflight's read: the private copy of ``design/`` it made, with the sha256 of each file it
    copied, and the record read from that copy."""

    snapshot: Snapshot
    read: RecordRead


def _unobserved(path: Path, sha256: str) -> None:
    """The observer of the copy's reads: the copy is private, and the record files it holds were noted, with the
    digests of the bytes copied, as they were copied."""
    del path, sha256


def _take(root: Path, taken: list[Snapshot]) -> _Taken | Finding:
    """Copy ``design/`` into a fresh private folder, each file read once and hashed from the bytes copied, and read
    the record from that copy; or the finding of why the tree couldn't be copied. The record the plan is made of is
    then exactly the bytes its inputs name, an edit undone during the read included. Each copy is put in ``taken``,
    so the copies of passes that don't count are released."""
    try:
        snapshot = Snapshot.take(root)
    except TreeRefusedError as refused:
        return refused.finding
    except OSError as failure:
        return error(
            PATH_REFUSED, documents.DESIGN, f"{documents.DESIGN} couldn't be hashed: {failure.strerror}"
        )
    taken.append(snapshot)
    with observing(_unobserved):
        return _Taken(snapshot, read_pass(snapshot.root))


def _checked(taken: _Taken, environments: Environments, kernel: KernelName | None) -> Plan | Refused:
    read = taken.read
    if budget := _budget(read):
        return Refused(tuple(budget))
    blocked = _completeness(read)
    with observing(_unobserved):
        parts, headers = _header_findings(taken.snapshot.root, read, environments, kernel)
    refused = [*blocked, *headers]
    if any(_is_blocking(each) for each in refused):
        return Refused(tuple(refused))
    snapshot = taken.snapshot
    return Plan(tuple(parts), header.group_by_kernel(parts), snapshot.inputs, tuple(refused), snapshot)


def _planned(
    root: Path, environments: Environments, kernel: KernelName | None, taken: list[Snapshot]
) -> Plan | Refused:
    found = read_consistent(root, lambda: _take(root, taken))
    if isinstance(found, RecordTransactionError):
        return Refused(tuple(found.findings()))
    if isinstance(found, Finding):
        return Refused((found,))
    return _checked(found, environments, kernel)


def prepare(root: Path, environments: Environments, *, kernel: KernelName | None = None) -> Plan | Refused:
    """The checks before dispatch, on the record of the project at ``root``. ``kernel``, when the call names one,
    must be the kernel of every part's header. Copies ``design/`` once into a private folder, hashing each file
    from the bytes copied, and reads the record and the headers from that copy alone, all of one committed state
    of the transaction (FR-081): the plan's ``inputs`` are the digests of exactly the bytes the checks parsed. A
    tree that can't be hashed is refused with ``storage.path_refused``. Starts nothing.

    A plan keeps that copy as its ``snapshot``, which the build it is dispatched to runs from and releases; a
    caller that dispatches none releases it (``Plan.release``). A refusal keeps no copy."""
    taken: list[Snapshot] = []
    planned: Plan | Refused = Refused(())
    try:
        planned = _planned(root, environments, kernel, taken)
    finally:
        kept = planned.snapshot if isinstance(planned, Plan) else None
        for each in taken:
            if each is not kept:
                each.release()
    return planned


def build[T](
    root: Path,
    environments: Environments,
    dispatch: Callable[[Plan], T],
    *,
    kernel: KernelName | None = None,
) -> T | Refused:
    """``dispatch``'s result for a record that passed the checks, else the ``Refused`` findings, with ``dispatch``
    never called: no job is journaled and no provider request is sent. ``dispatch`` takes the plan's snapshot: it
    gives it to the build that runs from it, or releases it. One that raises has it released."""
    prepared = prepare(root, environments, kernel=kernel)
    if isinstance(prepared, Refused):
        return prepared
    try:
        return dispatch(prepared)
    except BaseException:
        prepared.release()
        raise
