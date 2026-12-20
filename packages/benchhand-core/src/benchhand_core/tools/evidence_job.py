# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job path of ``evidence.assess`` (spec 007, FR-028, FR-044, FR-045; spec 011, FR-023, FR-051, FR-062; spec 004,
FR-054, FR-056).

The body resolves the version once and then chooses a path. ``estimate`` reads the version manifest alone: the number
of packets it lists as carried and the declared bytes of the files it lists (their sizes on disk, never their
content). Over ``JOB_THRESHOLD_PACKETS`` or ``JOB_THRESHOLD_BYTES`` the assessment runs as a job and the call answers
``pending``. Before the job starts, the body:

- reads the record and each cited packet's ``manifest.json`` and credits nothing, and refuses the call with
  ``evidence.inputs_unresolved``, naming each citation, when a cited packet doesn't resolve: no job starts;
- reports to the call's ``ToolReport`` the path of every file the job may open (``reserve_input``): each file below
  ``design/``, the version's folder and its checks folder, each file a cited packet's manifest lists and each
  other file the ledger cites. Only paths are reported, so the starting call's stamp holds no input, and the
  finished job's stamp holds exactly the files the job opened.

The job runs in this process on a thread of its own. It reads every project file through the report's opener
(``open_reserved``, served to the bounded readers of ``storage.inside`` by ``serving``), so each stamped digest is of
the bytes the assessment credited, and a file changed after the start is stamped and assessed as the job read it. A
file outside the reported set is ``InputNotReserved`` to the opener, which ends the job with ``evidence.input_unreported``,
no credit and no digest. An input not read to its end leaves the stamp out (``chain.provenance.not_stamped``), as a
digest of a part of a file would name bytes the assessment didn't judge. The shipped service-class table is a packaged
file and is reported under the ``package`` root as its loader tells it.

The job's output is the assessment as the sync path's payload; a job whose acceptance can't form ends ``failed`` with
a failure report of the same findings. The body passes the chain's per-start finaliser in spec 004's ``JobStart``, so
the chain finalises the result once with ``evidence.assess``'s own descriptor. The tool is read, so it declares no
idempotency key.

STUB(bhn-5gsb): the thresholds are spec 009's registry entries ``evidence.job_threshold_packets`` (200, ceiling 3,200)
and ``evidence.job_threshold_bytes`` (256 MiB, ceiling 4 GiB). Until the registry lands they are these constants, and
bhn-ektj moves them."""

from __future__ import annotations

import contextvars
import json
import logging
import os
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from io import BufferedIOBase, BytesIO
from pathlib import Path
from typing import Any

from benchhand_contracts import EvidenceAssessment, Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import ProcessIdentity
from benchhand_contracts.models.validation.tools_schema import EvidenceAssessInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.jobs import JobKind, JobKinds, JobStart, Refused, Started, WorkLaunch, WorkSpec, start_job
from benchhand_core.jobs.errors import KindRequiresOwnTool
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.work import WaitTimedOut
from benchhand_core.middleware import (
    CallState,
    Envelope,
    InputHandle,
    InputNotReserved,
    JobServiceUnavailable,
)
from benchhand_core.middleware.step import ToolReport
from benchhand_core.record.errors import RecordError
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.digest import LEDGER_FILES, MANIFEST, SOURCES_DIR, cited_paths
from benchhand_core.record.evidence.paths import SEALED_ROOT
from benchhand_core.record.evidence.reader import carried_checks, read_built_version
from benchhand_core.record.evidence.view import mapping, view
from benchhand_core.record.finding import Severity
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.record.store import read_record
from benchhand_core.storage.atomic import write_atomic
from benchhand_core.storage.inside import inside, read_regular
from benchhand_core.storage.served import serving
from benchhand_core.tools.ports import JobServicePort
from benchhand_core.tools.reads import reporting_packaged

__all__ = [
    "INPUT_UNREPORTED",
    "INPUTS_UNRESOLVED",
    "JOB_KIND",
    "JOB_THRESHOLD_BYTES",
    "JOB_THRESHOLD_PACKETS",
    "JobPath",
    "assess_version",
    "choose_path",
    "estimate",
    "job_kind",
    "register_job_kind",
]

log = logging.getLogger("benchhand.evidence")

JOB_KIND = "evidence/assess"
INPUTS_UNRESOLVED = "evidence.inputs_unresolved"
INPUT_UNREPORTED = "evidence.input_unreported"
JOB_THRESHOLD_PACKETS = 200  # STUB(bhn-5gsb)
JOB_THRESHOLD_BYTES = 256 * 1024 * 1024  # STUB(bhn-5gsb)

_TOOL = "evidence.assess"
_FIX_CITATIONS = "fix the named citations"
_NOT_ENDED = "an input of the job was not read to its end"
_WORKER_FAILED = 1


def assess_version(root: Path, label: str, today: date) -> EvidenceAssessment:
    """The assessment of the sealed version `label` of the project at `root`, on the record and the version as they
    stand, with the shipped guideline sets not read. Raises ``RecordError`` for a record or a built version that
    doesn't read."""
    record = read_record(root).record()
    built = read_built_version(root, record, label, shipped_guidelines=None)
    return assess(record, built, today)


# --- the preflight --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Estimate:
    """What a version manifest says the assessment will do: the packets it lists as carried, and the bytes of the
    files it lists."""

    packets: int
    declared_bytes: int

    @property
    def over_threshold(self) -> bool:
        return self.packets > JOB_THRESHOLD_PACKETS or self.declared_bytes > JOB_THRESHOLD_BYTES


def _manifest_of(root: Path, folder: str) -> dict[str, Any] | None:
    """The manifest.json of the project folder `folder` as a JSON object, or None when it doesn't read as one."""
    try:
        data = json.loads(read_regular(inside(root, f"{folder}/{MANIFEST}"), MAX_TEXT_BYTES))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _declared_size(folder: Path, name: object) -> int:
    """The size on disk of the file `name` below `folder`, looked up and never opened; 0 for one that is absent, not
    a file or named by a path that leaves the folder."""
    if not isinstance(name, str) or name.startswith("/") or ".." in name.split("/"):
        return 0
    try:
        info = (folder / name).lstat()
    except OSError:
        return 0
    return info.st_size if (info.st_mode & 0o170000) == 0o100000 else 0


def estimate(root: Path, label: str) -> Estimate | None:
    """The estimate of the version `label`, from its manifest alone and the sizes of the files it lists, or None
    when the manifest doesn't read, which leaves the call to the path that reports why."""
    folder = f"{SEALED_ROOT}/versions/{label}"
    manifest = _manifest_of(root, folder)
    if manifest is None:
        return None
    try:
        packets = len(carried_checks(SEALED_ROOT, manifest))
    except (KeyError, TypeError):
        return None
    listed = manifest.get("files")
    names = listed if isinstance(listed, dict) else {}
    declared = sum(_declared_size(root / folder, name) for name in names)
    return Estimate(packets, declared)


# --- resolving the inputs ---------------------------------------------------------------------------------------


def _cited_bundles(label: str, manifest: dict[str, Any], record: Any) -> list[str]:
    """Each packet bundle the version manifest carries or the ledger cites, by project path, sorted."""
    try:
        carried = carried_checks(SEALED_ROOT, manifest)
    except (KeyError, TypeError):
        carried = frozenset()
    found = {f"{SEALED_ROOT}/checks/{label}/{subject}" for subject in carried}
    evidence = view(record)
    for entry in evidence.evidence:
        path = mapping(entry.get("bundle")).get("path")
        if isinstance(path, str):
            found.add(path)
    for disposition in evidence.dispositions:
        bundle = mapping(disposition.get("producer")).get("bundle")
        if isinstance(bundle, str):
            found.add(bundle)
    return sorted(found)


def _resolve_bundle(root: Path, bundle: str) -> tuple[list[str], str | None]:
    """The project paths of the files the manifest of `bundle` lists, and why the packet doesn't resolve, if it
    doesn't: a manifest that is absent or isn't a bundle manifest."""
    manifest = _manifest_of(root, bundle)
    if manifest is None:
        return [], f"{bundle} has no manifest.json that reads"
    listed = manifest.get("files")
    if not isinstance(listed, dict):
        return [], f"the manifest.json of {bundle} lists no files"
    return [f"{bundle}/{name}" for name in sorted(listed) if isinstance(name, str)], None


def _unresolved(citation: str, reason: str) -> Finding:
    fields = {
        "code": INPUTS_UNRESOLVED,
        "severity": Severity.error,
        "path": f"{citation}/{MANIFEST}",
        "message": f"The cited packet {citation} doesn't resolve before the start: {reason}.",
        "action": _FIX_CITATIONS,
    }
    return Finding.model_validate(fields)


def _files_below(root: Path, folder: str) -> Iterator[str]:
    """Each file below the project folder `folder` by project path, found by listing: none is opened."""
    for directory, _folders, names in os.walk(root / folder, followlinks=False):
        for name in names:
            yield (Path(directory) / name).relative_to(root).as_posix()


def _reported_paths(root: Path, label: str, record: Any, listed: list[str], bundles: list[str]) -> list[str]:
    """The path of every file the job may open: the record below design/, the version's folder and its checks
    folder, the files the cited packets' manifests list, the ledger files, the files the ledger cites and the
    sources folder."""
    found: set[str] = set(listed)
    for folder in ("design", f"{SEALED_ROOT}/versions/{label}", f"{SEALED_ROOT}/checks/{label}"):
        found.update(_files_below(root, folder))
    found.update(_files_below(root, SOURCES_DIR))
    found.update(LEDGER_FILES)
    found.update(cited_paths(view(record), bundles))
    return sorted(found)


# --- the body's choice ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class JobPath:
    """The body's choice of path. `envelope` is the call's answer when the job path ends it (`pending`, or a refusal
    before any start), and None when the assessment runs in the call. `started` is whether a job runs: the body then
    reports none of the reads that resolved it."""

    envelope: Envelope | None = None
    started: bool = False


SYNC = JobPath()


def _refused(findings: list[Finding], reason: str) -> Envelope:
    action = EnvelopeNextAction(tool=_TOOL, arguments={}, reason=_FIX_CITATIONS, needs_user=False)
    return build(
        ResultParts(status=EnvelopeStatus.refused, findings=findings, reason=reason, next_actions=[action])
    )


def _failed(findings: list[Finding]) -> Envelope:
    action = EnvelopeNextAction(
        tool="record.validate", arguments={}, reason="fix the named findings", needs_user=False
    )
    return build(ResultParts(status=EnvelopeStatus.error, findings=findings, next_actions=[action]))


def choose_path(  # noqa: PLR0913 - the call, the version, the thresholds' port and the two ways to finish
    call: CallState,
    label: str,
    *,
    jobs: JobServicePort,
    today: Callable[[], date],
    make: Callable[[EvidenceAssessment], Envelope],
) -> JobPath:
    """The path of the call for the resolved version `label`: the assessment in the call (``SYNC``) when the manifest
    is under both thresholds or no job service runs, else the job path as the module describes."""
    root = call.context.project_root
    assert root is not None  # the caller checked
    expected = estimate(root, label)
    if expected is None or not expected.over_threshold:
        return SYNC
    try:
        record = read_record(root).record()
    except RecordError as failure:
        return JobPath(_failed(failure.findings()))
    manifest = _manifest_of(root, f"{SEALED_ROOT}/versions/{label}") or {}
    bundles = _cited_bundles(label, manifest, record)
    listed: list[str] = []
    unresolved: list[Finding] = []
    for bundle in bundles:
        files, reason = _resolve_bundle(root, bundle)
        listed += files
        if reason is not None:
            unresolved.append(_unresolved(bundle, reason))
    if unresolved:
        return JobPath(_refused(unresolved, "a cited packet doesn't resolve, so no job started"))
    for path in _reported_paths(root, label, record, listed, bundles):
        call.report.reserve_input(path)
    return _started(call, label, jobs, today, make)


def _started(
    call: CallState,
    label: str,
    jobs: JobServicePort,
    today: Callable[[], date],
    make: Callable[[EvidenceAssessment], Envelope],
) -> JobPath:
    assert call.arguments is not None  # the body runs only on validated arguments
    root = call.context.project_root
    assert root is not None
    work = _Assessing(root, label, call.report, today, make, contextvars.copy_context())
    start = JobStart(
        tool=_TOOL,
        arguments=call.arguments,
        spec=WorkSpec(kind=JOB_KIND, launcher=work.launch),
        finaliser=call.job_finaliser(),
    )
    try:
        outcome = jobs.run(lambda service: start_job(service, start))
    except JobServiceUnavailable:
        return SYNC  # no job thread runs in this process: the assessment runs in the call
    if isinstance(outcome, Refused):
        findings = [outcome.finding]
        refusal = build(
            ResultParts(status=outcome.status, findings=findings, next_actions=list(outcome.next_actions))
        )
        return JobPath(refusal)
    pending = build(ResultParts(status=EnvelopeStatus.pending, job=outcome.handle))
    return JobPath(pending, started=isinstance(outcome, Started))


# --- the job ----------------------------------------------------------------------------------------------------


def _report(findings: list[dict[str, Any]], payload: Any = None) -> bytes:
    """The failure report of a job: its findings, and the detail beside them when there is some."""
    body: dict[str, Any] = {"findings": findings}
    if payload is not None:
        body["payload"] = payload
    return json.dumps(body).encode()


def _unreported(error: InputNotReserved) -> bytes:
    fields = {
        "code": INPUT_UNREPORTED,
        "severity": Severity.error,
        "message": "The job opened a file its starting call didn't report before the start, so nothing is credited.",
        "action": "run evidence.assess again",
        "path": error.path,
    }
    return _report([Finding.model_validate(fields).model_dump(mode="json", exclude_none=True)])


class _Assessing:
    """The work of one job: the assessment of `label`, read through the report's opener."""

    def __init__(  # noqa: PLR0913 - what the job needs of the call, each its own argument
        self,
        root: Path,
        label: str,
        report: ToolReport,
        today: Callable[[], date],
        make: Callable[[EvidenceAssessment], Envelope],
        context: contextvars.Context,
    ) -> None:
        self._root = root
        self._label = label
        self._report = report
        self._today = today
        self._make = make
        self._context = context

    def launch(self, launch: WorkLaunch) -> _Thread:
        """Start the job's thread, which writes its output to `launch.output`."""
        pid = os.getpid()
        identity = process_identity(pid)
        if identity is None:
            raise RuntimeError("the process has no identity")
        work = _Thread(ProcessIdentity(pid=pid, identity=identity), launch.output)
        work.start(lambda: self._context.run(self.run))
        return work

    def run(self) -> tuple[bytes | None, int]:
        """The job's output and exit status. The shipped table's read is reported, the project's by the opener."""
        once = _ReadOnce(self._report)
        try:
            with reporting_packaged(self._report), serving(once.open):
                output = self._output()
        except InputNotReserved as error:
            return _unreported(error), _WORKER_FAILED
        if not once.all_read_to_the_end():
            self._report.unstampable = _NOT_ENDED
        return output

    def _output(self) -> tuple[bytes | None, int]:
        try:
            assessment = assess_version(self._root, self._label, self._today())
        except RecordError as failure:
            findings = [found.model_dump(mode="json", exclude_none=True) for found in failure.findings()]
            return _report(findings), _WORKER_FAILED
        wire = self._make(assessment).to_wire()
        if wire["status"] == EnvelopeStatus.ok.value:
            return json.dumps(wire["payload"]).encode(), 0
        return _report(wire["findings"], wire.get("payload")), _WORKER_FAILED


class _Keeping(BufferedIOBase):
    """A handle that keeps the bytes it hands out, up to `limit`, and gives them to `kept` once it is closed having
    read its file to the end."""

    def __init__(self, handle: InputHandle, kept: Callable[[bytes], None], limit: int) -> None:
        super().__init__()
        self._handle = handle
        self._kept = kept
        self._limit = limit
        self._seen: list[bytes] = []
        self._size = 0

    def readable(self) -> bool:
        return True

    def read(self, size: int | None = -1, /) -> bytes:
        data = self._handle.read(size)
        if self._size <= self._limit:
            self._seen.append(data)
            self._size += len(data)
        return data

    def close(self) -> None:
        try:
            if self._handle.read_to_end and self._size <= self._limit:
                self._kept(b"".join(self._seen))
        finally:
            self._handle.close()
            super().close()


class _ReadOnce:
    """The opener of a job: each file is read through the step interface once. A file of up to the text cap that was
    read to its end is served again from the bytes first read, so the record, the inventory and the stamp all name the
    one reading even when the file changes during the job; a larger file is opened again."""

    def __init__(self, report: ToolReport) -> None:
        self._report = report
        self._kept: dict[Path, bytes] = {}
        self._opened: list[InputHandle] = []

    def open(self, path: Path) -> BufferedIOBase:
        kept = self._kept.get(path)
        if kept is not None:
            return BytesIO(kept)
        handle = self._report.open_reserved(path)
        self._opened.append(handle)
        return _Keeping(handle, lambda data: self._kept.update({path: data}), MAX_TEXT_BYTES)

    def all_read_to_the_end(self) -> bool:
        return all(handle.read_to_end for handle in self._opened)


class _Thread:
    """A job's work on a thread of this process: ``JobWork`` for work that isn't a command. Its output is written to
    the job's output file before it exits, and its status is 0 for an assessment that gave a payload and 1 for any
    other end."""

    def __init__(self, identity: ProcessIdentity, output: Path) -> None:
        self._identity = identity
        self._output = output
        self._done = threading.Event()
        self._status = _WORKER_FAILED
        self._thread: threading.Thread | None = None

    @property
    def identity(self) -> ProcessIdentity:
        return self._identity

    @property
    def provider_id(self) -> None:
        return None

    def start(self, run: Callable[[], tuple[bytes | None, int]]) -> None:
        def target() -> None:
            try:
                output, status = run()
                if output is not None:
                    write_atomic(self._output, output)
                self._status = status
            except Exception:  # noqa: BLE001 - the job fails, whatever went wrong
                log.exception("the evidence assessment job failed")
            finally:
                self._done.set()

        self._thread = threading.Thread(target=target, name="evidence-assess-job", daemon=True)
        self._thread.start()

    def exited(self) -> bool:
        return self._done.is_set()

    def settled(self) -> bool:
        return self._done.is_set()

    def terminate(self, grace_seconds: float) -> int:
        """Wait up to `grace_seconds` for the assessment, which can't be interrupted, and return its status. Raises
        ``WaitTimedOut`` when it still runs, so the job stays tracked."""
        if not self._done.wait(grace_seconds):
            raise WaitTimedOut("the evidence assessment did not end")
        return self._status


# --- the job kind -----------------------------------------------------------------------------------------------


def _own_tool(arguments: EvidenceAssessInput) -> Any:
    """The factory of the kind: ``jobs.start`` can't run it, as only ``evidence.assess`` has the reported set the job
    needs, so it is refused naming the tool."""
    raise KindRequiresOwnTool(JOB_KIND, arguments.model_dump(mode="json", exclude_none=True))


def job_kind() -> JobKind[EvidenceAssessInput]:
    """The registration of the kind of the assessment job. It is read, so a re-run is safe."""
    return JobKind(name=JOB_KIND, arguments=EvidenceAssessInput, repeatable=True, factory=_own_tool)


def register_job_kind(kinds: JobKinds) -> None:
    """Register the assessment job's kind in spec 004's ``JobKinds``."""
    kinds.register(job_kind())
