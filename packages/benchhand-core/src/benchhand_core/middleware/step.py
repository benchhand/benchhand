# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The step interface of the chain (spec 011, research R6; data-model.md, "In-process entities").

Every step method takes one ``CallState`` (ruff ``PLR0913``). ``CallState`` holds no raw arguments: the chain
keeps the raw value outside it and hands it to the validation step alone, through ``ValidationStep.check``,
which the chain calls in place of validation's ``inbound`` (FR-024). These types cross no process boundary, so
ADR-0017 doesn't apply; whatever of them reaches the wire goes through a contract."""

from __future__ import annotations

import copy
import hashlib
import os
import time
from dataclasses import dataclass, field
from enum import StrEnum
from io import BufferedIOBase, BufferedReader
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from benchhand_contracts import Envelope, violations
from benchhand_contracts.provenance import PROVENANCE_SCHEMA_ID
from pydantic import BaseModel

from benchhand_core.envelope.warm import (
    NO_PROVIDER_RAN as NO_PROVIDER_RAN,  # spec 008 owns it; steps import it here
)
from benchhand_core.middleware.containment import (
    ContainedFile,
    InputOutsideRoots,
    NamedRoot,
    check_contained,
    contained_place,
    open_contained,
)
from benchhand_core.middleware.descriptors import ToolDescriptor
from benchhand_core.record.finding import Finding

if TYPE_CHECKING:
    from collections.abc import Buffer, Callable

    from benchhand_core.envelope.store import ResultStore
    from benchhand_core.jobs.finalise import ResultFinaliser
    from benchhand_core.providers.residency import ProviderUse

JsonObject = dict[str, Any]
"""A JSON object as the strict parser builds it: plain ``dict`` and ``list`` values (research R4)."""

INPUT_DEF = f"{PROVENANCE_SCHEMA_ID}#/$defs/ProvenanceInput"
"""The stamp's input entry in the contract, whose ``sha256`` rule an input's digest must meet."""
_DIGEST_REFUSED = "A reported input's sha256 is not 64 lowercase hex digits."
_DIGEST_MISMATCH = "A reported input's bytes don't match the sha256 expected of them."


class InputDigestMismatch(Exception):
    """The bytes of an input opened by ``ToolReport.read_input_matching`` don't hash to the sha256 the caller
    expected, so nothing was registered. Core gives it no finding code: the caller maps it to its own refusal. Its
    message is fixed and names neither the path nor either digest (FR-066)."""

    def __init__(self) -> None:
        super().__init__(_DIGEST_MISMATCH)


class CacheOutcome(StrEnum):
    """How the cache slot answered a call that reached it."""

    hit = "hit"
    miss = "miss"


class Surface(StrEnum):
    """Where a call came from. Edge code sets it, never a client value (FR-064)."""

    mcp = "mcp"
    debug = "debug"
    cli = "cli"


@dataclass(frozen=True, kw_only=True)
class CallContext:
    """What trusted edge code knows about one call (FR-024, FR-065). The named roots are the folders of
    ``user-config``, ``package`` and ``provider``; a root the call has no folder for is None or empty. ``package`` has
    a folder for each part of benchhand's installed package data: the ``benchhand_core`` package, the built-in
    providers and the packaged CEL profiles. ``provider`` has one folder for each provider package discovery verified,
    never a site-packages folder itself nor a package that isn't a provider's (spec 002, FR-046). Each is tried in
    order."""

    project_root: Path | None
    session_id: str
    call_id: str
    benchhand_version: str
    surface: Surface
    user_config_root: Path | None = None
    package_roots: tuple[Path, ...] = ()
    provider_roots: tuple[Path, ...] = ()
    state_dir: Path | None = None
    """The user state directory the edge read from ``BENCHHAND_STATE_DIR``, or None for the platform's user state
    folder (spec 011, FR-045; spec 003, FR-042). The core reads no environment variable of its own.
    The CLI edge sets it. STUB(bhn-mol-fvtx.5): the MCP edge still has to resolve BENCHHAND_STATE_DIR into this
    field; until it does, an MCP call leaves it None."""
    provisional_root: bool = False
    """Whether ``project_root`` is a folder the call is still to admit as a project: ``benchhand init``'s, which
    holds no project until its ``project.open`` call creates one. The call's state then starts with that folder as
    its ``refused_folder``, so a call rejected before the body opens it, such as one dispatch refuses, writes no audit
    entry or chain log into it and prunes nothing there; ``project.open``'s body clears it once the open succeeds
    (bead bhn-hiwen)."""


@dataclass(frozen=True)
class CallFacts:
    """What the chain knows of a call that no step decides: when it began (``time.monotonic``, read before
    dispatch), whether dispatch refused it (FR-064), the job whose final result this pass finalises, which
    only the finaliser sets (FR-043, FR-062), and the flags the edge turned on for the run, which a body reads
    for a choice a flag makes, such as ``kernel-tools``' registering of the model tools. The audit entry
    reads them."""

    started: float = field(default_factory=time.monotonic)
    dispatch_refused: bool = False
    finalised_job_id: str | None = None
    enabled_flags: frozenset[str] = frozenset()

    def duration_ms(self) -> int:
        """The wall time of the call so far, in whole milliseconds, never negative: the ``duration_ms`` the audit
        entry and the telemetry record carry (FR-043, FR-066)."""
        return max(0, int((time.monotonic() - self.started) * 1000))


@dataclass(frozen=True)
class ReplyBound:
    """What the chain tells a body of the reply it sends, so that a body that sizes its own result, such as
    ``result.retrieve``, sizes it as the chain's cut measures it (spec 008 FR-037, FR-048; spec 011 FR-063)."""

    store: ResultStore | None
    """The store the chain's cut saves each whole result in (``ChainSlots.store``); None is the process's store."""
    budget: int
    """The bytes the cut leaves a stamped reply whole in: the run's result bound less the chain's reserve."""
    stamp_bytes: Callable[[], int] = field(default=lambda: 0, repr=False)
    """The bytes the provenance step adds to the body's envelope as it stamps it, measured when asked, so the stamp
    holds what the body has read by then."""

    def room(self) -> int:
        """The bytes the body's own envelope may take, so that, once stamped, the cut leaves it whole."""
        return self.budget - self.stamp_bytes()


@dataclass(frozen=True)
class RefusedArgument:
    """One violation of a refused validation: its finding code and the JSON Pointer of the argument, never a
    value (FR-024)."""

    code: str
    pointer: str


@dataclass(frozen=True)
class ReportedInput:
    """An input file a body opened through ``open_input``: its root (None for the project), its path relative to
    that root with ``/`` separators, and the sha256 of the bytes the body read through the handle (FR-051,
    FR-065)."""

    root: NamedRoot | None
    path: str
    sha256: str


class InputNotReserved(Exception):
    """A job opened an input its starting call didn't report before the start (``ToolReport.open_reserved``). The
    message quotes no path; ``path`` is the contained relative path the job asked for."""

    def __init__(self, path: str) -> None:
        super().__init__("the job opened an input its starting call didn't report")
        self.path = path


class InputHandle(BufferedIOBase):
    """The read-only handle ``open_input`` returns. It hashes each byte as the body reads it, so the digest is of
    the bytes the body consumed: a partial read digests only what was read, and an edit in place between two
    reads digests what the body saw (FR-065, research R10). It can't seek, so no byte is read twice or skipped
    over."""

    def __init__(self, inner: BufferedReader) -> None:
        super().__init__()
        self._inner = inner
        self._hash = hashlib.sha256()
        self._ended = False

    @property
    def read_to_end(self) -> bool:
        """Whether a read has reached the end of the file, so the digest is of the whole file and not of a part."""
        return self._ended

    def hexdigest(self) -> str:
        """The sha256 of the bytes read so far."""
        return self._hash.hexdigest()

    def readable(self) -> bool:
        return True

    def size(self) -> int:
        """The size of the opened file as it stands, from its metadata: no byte is read, so the digest is unchanged.
        A body that weighs a file before it reads it reads this."""
        return os.fstat(self._inner.fileno()).st_size

    def read(self, size: int | None = -1, /) -> bytes:
        data = self._seen(self._inner.read(size))
        self._ended = self._ended or size is None or size < 0 or len(data) < size
        return data

    def read1(self, size: int = -1, /) -> bytes:
        data = self._seen(self._inner.read1(size))
        self._ended = self._ended or (not data and size != 0)
        return data

    def readinto(self, buffer: Buffer, /) -> int:
        count = self._seen_into(buffer, self._inner.readinto(buffer))
        self._ended = self._ended or count < memoryview(buffer).nbytes
        return count

    def readinto1(self, buffer: Buffer, /) -> int:
        count = self._seen_into(buffer, self._inner.readinto1(buffer))
        self._ended = self._ended or (count == 0 and memoryview(buffer).nbytes > 0)
        return count

    def readline(self, size: int | None = -1, /) -> bytes:
        data = self._seen(self._inner.readline(-1 if size is None else size))
        self._ended = (
            self._ended or not data.endswith(b"\n") and (size is None or size < 0 or len(data) < size)
        )
        return data

    def close(self) -> None:
        try:
            self._inner.close()
        finally:
            super().close()

    def _seen(self, data: bytes) -> bytes:
        self._hash.update(data)
        return data

    def _seen_into(self, buffer: Buffer, count: int) -> int:
        with memoryview(buffer) as view:
            self._hash.update(view.cast("B")[:count])
        return count


@dataclass(frozen=True)
class _OpenedInput:
    """An input as it was opened: where it lies, and the handle whose digest grows as the body reads."""

    root: NamedRoot | None
    path: str
    handle: InputHandle

    def reported(self) -> ReportedInput:
        return ReportedInput(root=self.root, path=self.path, sha256=self.handle.hexdigest())


@dataclass
class ToolReport:
    """The input files and providers a tool body reports, which provenance reads (FR-051, FR-065).

    While the body runs, each opened input's digest grows with its reads. ``freeze`` fixes each at the bytes read
    so far, and the chain calls it as the body returns, so no read after that changes the stamp. A copy is
    frozen the same way: it holds no handle, and a later read changes no copy."""

    context: CallContext
    refusals: list[Finding] = field(default_factory=list)
    """The ``chain.provenance.input_outside_roots`` finding of each refused input, which has no digest."""
    providers: list[str] = field(default_factory=list)
    """The registered name of each provider the body reported, in the order it reported them."""
    unstampable: str | None = None
    """Why no honest stamp can be built, set by the edge (a configuration file removed after it was loaded); the
    provenance step then leaves the stamp out with ``chain.provenance.not_stamped`` (FR-034, FR-058)."""
    uses: list[ProviderUse] = field(default_factory=list)
    """Each provider use the body reported through ``used``, in the order it reported them: a job's result builds
    its ``warm`` and ``warm_reason`` from them."""
    frozen: bool = field(default=False, init=False)
    """True once ``freeze`` ran, which the chain does as the body returns, so the report names all the body read.
    A job's finaliser stamps only a frozen report (FR-062)."""
    _opened: list[_OpenedInput | ReportedInput] = field(default_factory=list, repr=False)
    _reserved: dict[Path, tuple[NamedRoot | None, str]] = field(default_factory=dict, repr=False)
    """The name of each reserved input by the path it resolved to, which keys it: two folders of one root can hold
    files of one name, and reserving one must not let a job open the other."""

    @property
    def reserved(self) -> frozenset[tuple[NamedRoot | None, str]]:
        """The root (None for the project) and the contained relative path of each input a job was reported to
        open after the body returned (``reserve_input``)."""
        return frozenset(self._reserved.values())

    @property
    def inputs(self) -> list[ReportedInput]:
        """The inputs opened inside an allowed root, in the order the body opened them, each with the digest of
        the bytes read through its handle so far."""
        return self.inputs_from(0)

    @property
    def input_count(self) -> int:
        """How many inputs the call has opened so far, which counts them without reading any digest."""
        return len(self._opened)

    def inputs_from(self, start: int) -> list[ReportedInput]:
        """``inputs`` from the ``start``-th one on, so a caller that opened one file reads only the entries it added
        (take ``input_count`` first), never every entry of the call."""
        return [item.reported() if isinstance(item, _OpenedInput) else item for item in self._opened[start:]]

    def provider(self, name: str) -> None:
        """Report that the call used the provider registered as ``name``. Only the name is taken: the stamp reads
        the provider's version and code digest from what spec 010's host keeps, never from the provider's reply
        (FR-066)."""
        self.providers.append(str(name))

    def used(self, use: ProviderUse) -> None:
        """Report the host's ``use`` of a provider: its name, as ``provider`` takes it, and the use itself, whose
        ``started`` says whether its process started for the call, so a job's result says what ran warm and what
        started cold (spec 008, FR-003; bead bhn-qbxte). A use already reported as ``started_cold``, the evidence the
        lease recorded before its request went out, isn't counted again (bead bhn-78259)."""
        self.provider(use.name)
        if not (use.started and use in self.uses):
            self.uses.append(use)

    def started_cold(self, use: ProviderUse) -> None:
        """Report a provider whose process started for the call, ``use``, though no request the call sent reached
        it, as a hook it doesn't declare: the call's ``warm`` counts it, and its provenance doesn't list it, since it
        served nothing (spec 008, FR-003; bead bhn-qbxte)."""
        self.uses.append(use)

    def open_input(self, path: str | PathLike[str], *, within: Path | None = None) -> InputHandle:
        """Open a reported input inside an allowed root and return its read-only handle, which the body reads and
        closes. The digest is of the bytes the body reads through that handle; the path is never opened again.
        With ``within``, the path this opens must also resolve inside that folder, taken as already resolved and
        never resolved again. A refused input is kept in
        ``refusals`` and raises ``InputOutsideRoots``."""
        return self._open_input(path, within)

    def _open_input(
        self,
        path: str | PathLike[str],
        within: Path | None = None,
        spelling: str | PathLike[str] | None = None,
    ) -> InputHandle:
        """``open_input``, whose refusal finding names ``spelling`` when given, how the caller wrote ``path``."""
        contained = self._open_contained(path, within, spelling)
        handle = InputHandle(contained.handle)
        self._opened.append(_OpenedInput(root=contained.root, path=contained.path, handle=handle))
        return handle

    def reserve_input(self, path: str | PathLike[str]) -> None:
        """Report the path of an input a job will open after this body returns, as the chain stamps only inputs
        reported before the start (spec 011, FR-062). Nothing is opened or read, and the stamp names no input for
        it: only a file the job opens through ``open_reserved`` is stamped, with the digest of the bytes it reads.
        The file need not exist. A path that lies outside every root is refused as ``open_input`` refuses it."""
        root, name, resolved = self._placed(path)
        self._reserved[resolved] = (root, name)

    def open_reserved(self, path: str | PathLike[str], *, within: Path | None = None) -> InputHandle:
        """``open_input`` for an input that ``reserve_input`` reported, which is the only kind a job may open. Any
        other path raises ``InputNotReserved`` before it is opened. A path is reserved by where it resolves, and the
        open is of that resolved path, so a file of the same name in another folder of the root is refused. A refusal
        of the open names the path as it was written here, never the resolved path that is opened (FR-065)."""
        root, name, resolved = self._placed(path)
        if self._reserved.get(resolved) != (root, name):
            raise InputNotReserved(name)
        return self._open_input(resolved, within, spelling=path)

    def _placed(self, path: str | PathLike[str]) -> tuple[NamedRoot | None, str, Path]:
        try:
            found = contained_place(path, self.context)
        except InputOutsideRoots as refused:
            self.refusals.append(refused.finding.model_copy(deep=True))
            raise
        if found is None:
            self._open_contained(path)  # records and raises the refusal of a path outside every root
            raise RuntimeError("a path outside every root was opened")  # pragma: no cover
        return found

    def read_input_matching(self, path: str | PathLike[str], expected_sha256: str) -> bytes:
        """Open a reported input as ``open_input`` does, read all of it, and return its bytes, registering the
        input only when they hash to ``expected_sha256``. The stamp then names the bytes the caller checked.

        On a mismatch nothing is registered and ``InputDigestMismatch`` is raised, which is neither a refusal
        nor any other failure here. The checks of ``open_input`` still apply (FR-065): a refused input is kept in
        ``refusals`` and raises ``InputOutsideRoots``. An ``expected_sha256`` that breaks the contract's pattern
        raises ``ValueError`` with a fixed message before the file is opened, as in ``pre_read_input``."""
        expected = _given_digest(None, expected_sha256)
        contained = self._open_contained(path)
        with contained.handle as handle:
            data = handle.read()
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected:
            raise InputDigestMismatch
        self._opened.append(ReportedInput(root=contained.root, path=contained.path, sha256=digest))
        return data

    def _open_contained(
        self,
        path: str | PathLike[str],
        within: Path | None = None,
        spelling: str | PathLike[str] | None = None,
    ) -> ContainedFile:
        try:
            return open_contained(path, self.context, within, spelling)
        except InputOutsideRoots as refused:
            self.refusals.append(refused.finding.model_copy(deep=True))
            raise

    def pre_read_input(
        self,
        root: NamedRoot | None,
        path: str,
        *,
        data: bytes | None = None,
        sha256: str | None = None,
    ) -> None:
        """Report an input the edge read before the call, under ``root`` (None for the project) at the contained
        relative path ``path``, with either the bytes it read (``data``) or their ``sha256``. The stamp then
        carries that digest, so it names the bytes the loader read and validated, and the file isn't read again.

        The checks of ``open_input`` still apply (FR-065): the file is opened and closed unread, and ``path`` must
        be the contained relative path of ``root``. A file missing inside ``root`` raises ``FileNotFoundError``.
        One that isn't a regular file contained under ``root`` is refused: its finding is kept in ``refusals`` and
        ``InputOutsideRoots`` is raised. Neither registers anything. A ``sha256`` that breaks the contract's
        pattern raises ``ValueError`` with a fixed message before the file is opened and registers nothing;
        giving both or neither of ``data`` and ``sha256`` raises ``TypeError``.

        This checks where the file lies, never its bytes: the trusted edge that calls it vouches that ``data`` or
        ``sha256`` is what its own earlier read of that file gave."""
        digest = _given_digest(data, sha256)
        try:
            check_contained(root, str(path), self.context)
        except InputOutsideRoots as refused:
            self.refusals.append(refused.finding.model_copy(deep=True))
            raise
        self._opened.append(ReportedInput(root=root, path=str(path), sha256=digest))

    def freeze(self) -> None:
        """Fix each opened input's digest at the bytes read through its handle so far."""
        self._opened = list(self.inputs)
        self.frozen = True

    def __deepcopy__(self, memo: dict[int, Any]) -> ToolReport:
        copied = ToolReport(
            copy.deepcopy(self.context, memo),
            [finding.model_copy(deep=True) for finding in self.refusals],
            list(self.providers),
            self.unstampable,
        )
        copied.frozen = self.frozen
        copied.uses = list(self.uses)  # frozen dataclasses: shared, never changed
        copied._opened = list(self.inputs)  # frozen entries: the copy shares no handle
        copied._reserved = dict(self._reserved)
        return copied


def stampable(root: NamedRoot | None, path: str) -> bool:
    """Whether a provenance stamp can name the input at the contained relative path ``path`` under ``root`` (None for
    the project): whether its input entry meets the contract. A project path with a backslash, which POSIX allows in a
    name, is one it can't, so a tool that credits such a file would give a stamp that leaves it out."""
    wire: JsonObject = {"path": path, "sha256": "0" * 64}
    if root is not None:
        wire["root"] = root.value
    return not violations(INPUT_DEF, wire)


def _given_digest(data: bytes | None, sha256: str | None) -> str:
    """The digest of an input read before the call: of ``data``, or ``sha256`` once it meets the contract."""
    if (data is None) == (sha256 is None):
        raise TypeError("Report an input read before the call with either its bytes or its sha256.")
    if data is not None:
        return hashlib.sha256(bytes(data)).hexdigest()
    digest = str(sha256)
    if violations(f"{INPUT_DEF}/properties/sha256", digest):  # judged alone, so no path violation can hide it
        raise ValueError(_DIGEST_REFUSED)
    return digest


@dataclass(kw_only=True)
class CallState:
    """The state of one call, the one argument of every step method (research R6)."""

    descriptor: ToolDescriptor | None
    """The tool's descriptor; None only on the ``chain.dispatch.unknown_tool`` refusal, on which no inbound step
    and no body runs (FR-064). The audit entry and the stamp then carry ``unknown_tool: true`` and no name
    (FR-043, FR-066)."""
    context: CallContext
    facts: CallFacts = field(default_factory=CallFacts)
    """The chain's facts of the call, which no step changes."""
    report: ToolReport = field(init=False)
    """What the body reports, over the call's context."""
    arguments: JsonObject | None = None
    """The validated arguments, set by the validation step only when validation passed, never changed after."""
    input: BaseModel | None = None
    """The validated arguments as the tool's generated input model, built in strict JSON mode from the RFC 8785
    bytes of ``arguments``; set with ``arguments`` (FR-067, research R4)."""
    refusal: tuple[RefusedArgument, ...] | None = None
    """A refused validation's codes and pointers, with no values."""
    envelope: Envelope | None = None
    """The result: a refusal, a cache answer or the body's envelope, once there is one."""
    cache_outcome: CacheOutcome | None = None
    """What the cache slot did with the call: None when it didn't look (an empty slot, a refused call, or a failed
    lookup), ``miss`` when the cache had no answer, ``hit`` when it answered, in which case the envelope carries
    the miss's stamp with ``cached`` true and the provenance step leaves that stamp alone (FR-050, FR-053)."""
    added: list[Finding] = field(default_factory=list)
    """The findings steps added that the chain hasn't yet placed in the envelope."""
    added_owners: list[str | None] = field(default_factory=list)
    """The step that added each of ``added``, by index, which the chain fills in after each step; None for one the
    body added."""
    finding_owners: list[str | None] = field(default_factory=list)
    """The step that added each finding of ``envelope``, by index, which the chain carries through placement by
    the finding object, never by its value; None for the tool's own findings and those of an envelope that ended
    the inbound pass (FR-037).

    The limit: ``owners_of_findings`` notices a change outside the chain's placement only when the number of
    findings changed. A step that reorders the findings and keeps their count goes unnoticed, and its findings
    keep the owners of the places they moved to. Steps are the chain's own code, and the constitution's
    single-user threat model (spec 003, FR-063) doesn't count a step as an adversary, so this isn't guarded."""
    make_job_finaliser: Callable[[CallState, ToolReport | None, bool], ResultFinaliser] | None = field(
        default=None, repr=False
    )
    """How the chain builds the finaliser of a job this call starts, which the chain sets; None outside a chain."""
    reply: ReplyBound | None = field(default=None, repr=False)
    """The store and the size of the reply the chain sends, which the chain sets; None outside a chain."""
    refused_folder: Path | None = None
    """A folder the body refused to open as a project, which ``project.open``'s body sets: the logs zone writes
    nothing into it or below it, so the call's audit entry and chain log go to the user state directory instead
    (design-v8.7 §5 Open). It starts as the project root, resolved, when the context's root is provisional
    (``CallContext.provisional_root``), until ``project.open``'s body admits it; None for every other call."""

    def job_finaliser(
        self, report: ToolReport | None = None, *, success_report: bool = False
    ) -> ResultFinaliser:
        """The finaliser of a job this call's body starts, which the body passes in spec 004's ``JobStart``. It
        holds this call's context, descriptor, arguments digest and report, and runs the chain's outbound steps and
        commit on the job's result once the job ends (FR-062). With `report`, the job's own report, the finaliser
        stamps the result from it and not from this call's: the job fills it, and freezes it when it ends, so the
        chain's freeze of this call's report as the body returns can't fix a digest the job is still reading.
        With `success_report`, the job's output on success is a success report, its payload and its findings
        (``finaliser``), so a success keeps its warnings. Raises ``RuntimeError`` outside a chain's body."""
        if self.make_job_finaliser is None:
            raise RuntimeError("only a call inside a chain can start a job")
        return self.make_job_finaliser(self, report, success_report)

    def add_finding(self, finding: Finding) -> None:
        """Add a copy of a finding to the envelope through the chain, which places it (FR-027, FR-028). The
        copy keeps a later edit in the chain off an object the step keeps."""
        self.added.append(finding.model_copy(deep=True))

    def owners_of_findings(self) -> list[str | None]:
        """``finding_owners``, or None for every finding when a change outside the chain's placement left the two
        out of step, so that no finding of the tool's is then taken for a step's. An envelope whose ``findings``
        is no list, which only a malformed body result has, has no owners."""
        findings = None if self.envelope is None else self.envelope.findings
        count = len(findings) if isinstance(findings, list) else 0
        owners = self.finding_owners
        return list(owners) if len(owners) == count else [None] * count

    def __post_init__(self) -> None:
        self.report = ToolReport(self.context)
        root = self.context.project_root
        if self.context.provisional_root and root is not None and self.refused_folder is None:
            self.refused_folder = Path(os.path.realpath(root))


class Step(Protocol):
    """One of the chain's six steps (FR-020, FR-021, FR-026).

    The chain isolates the state it owns: the arguments, the descriptor, the envelope, the report and the added
    findings. It copies each as it comes in, and puts back its copy when a step fails. A step MUST NOT keep a
    reference to the call's state past its pass, and MUST store a copy of anything it keeps, such as a cached
    envelope."""

    def inbound(self, call: CallState) -> Envelope | None:
        """Before the body: None to go on, or an envelope that ends the inbound pass."""
        ...

    def outbound(self, call: CallState) -> None:
        """After the body or the envelope that ended the inbound pass, in reverse order."""
        ...

    def commit(self, call: CallState) -> None:
        """After the whole outbound pass, on the audit, cache and telemetry steps only, in that order: record the
        final result, and on the cache step store an ``ok`` miss."""
        ...


class ValidationStep(Step, Protocol):
    """The validation step, the only step that receives the raw arguments (FR-024)."""

    def check(self, raw: JsonObject, call: CallState) -> Envelope | None:
        """Called in place of ``inbound``: set ``call.arguments`` and ``call.input`` and return None, or set
        ``call.refusal`` and return the refusal."""
        ...
