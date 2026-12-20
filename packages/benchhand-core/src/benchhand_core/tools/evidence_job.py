# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job path of ``evidence.assess`` (spec 007, FR-028, FR-044, FR-045; spec 011, FR-023, FR-051, FR-062; spec 004,
FR-054, FR-056).

The body resolves the version once and then chooses a path. ``estimate`` reads the version manifest, and under the
packet threshold the manifest of each carried check bundle, with the sizes of files, never their content: the number
of packets the version lists as carried, and the bytes of the files it lists and of the members each carried check
bundle's manifest lists. A file no manifest lists counts for nothing, and no folder is walked. Over either job
threshold, the registry's ``evidence.job_threshold_packets`` or ``evidence.job_threshold_bytes`` as the run resolved
them (``JobThresholds``), the assessment runs as a job and the call answers ``pending``; a
surface with no job service refuses it with ``evidence.job_unavailable`` rather than assess it in the call. Before
the job starts, the body:

- reads the record and the manifest of each packet the version carries or the ledger cites, once, and credits
  nothing. A manifest that doesn't read or breaks the bundle manifest contract refuses the call with
  ``evidence.inputs_unresolved``, naming each citation, and a manifest whose sha256 isn't the one the ledger cites
  refuses it with ``evidence.hash_mismatch``: no job starts;
- builds the job's own ``ToolReport``. It reports there the path of every file the job may open
  (``reserve_input``): each file below ``design/``, the version's folder and its checks folder, the record's
  transaction generation, each file a cited packet's manifest lists and each other file the ledger cites. It
  reports there, with their digests, the manifests it read, whose bytes the job is handed, and the shipped
  service-class table, which it reports to the call's own report too. A bundle manifest is chosen by its place at a
  bundle's root, never by its name, so a payload named manifest.json is opened by the job. A known input (a
  manifest, the ledger, a file it cites, the sources folder or the generation) whose path a stamp can't name
  (``stampable``: a project path with a backslash, which a link can resolve to) refuses the call with
  ``evidence.input_unstampable``, so a stamp never leaves out a credited file; any other such file ends the job with
  the same finding, and no credit, only when the job opens it;
- reports what it read to the call's own report, as the sync path does.

The job runs in this process on a thread of its own, and the chain's finaliser stamps its result from the job's
report, which the job freezes as it ends, so the chain's freeze of the starting call's report can't fix a digest the
job is still reading. It reads every project file through the report's opener (``open_reserved``, served to the
bounded readers of ``storage.inside`` by ``serving``), so each stamped digest is of the bytes the assessment credited,
and a file changed after the start is stamped and assessed as the job read it. A manifest the start read is served
from the bytes the start read and never opened again. The generation is read afresh each time, and a generation
that differs from the one the job began with ends the job with ``record.read_inconsistent`` and no credit: the record
reader's second pass would read the first pass's documents from the kept bytes, a mixture of two states. A file
outside the reported set, or a packaged file the start didn't report, is ``InputNotReserved``, which ends the job
with ``evidence.input_unreported``, no credit and no digest. An
input not read to its end, on any end of the job, leaves the stamp out (``chain.provenance.not_stamped``), as a digest
of a part of a file would name bytes the assessment didn't judge.

The job's output is the assessment as the sync path's payload; a job whose acceptance can't form ends ``failed`` with
a failure report of the same findings. The body passes the chain's per-start finaliser in spec 004's ``JobStart``, so
the chain finalises the result once with ``evidence.assess``'s own descriptor. The tool is read, so it declares no
idempotency key."""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from io import BufferedIOBase, BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from benchhand_contracts import EvidenceAssessment, Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import ProcessIdentity
from benchhand_contracts.models.validation.tools_schema import EvidenceAssessInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.jobs import JobKind, JobKinds, JobStart, Refused, WorkLaunch, WorkSpec, start_job
from benchhand_core.jobs.errors import KindRequiresOwnTool
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.work import WaitTimedOut
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Envelope,
    InputHandle,
    InputNotReserved,
    InputOutsideRoots,
    JobServiceUnavailable,
    NamedRoot,
    stampable,
)
from benchhand_core.middleware.containment import contained_name, named_path
from benchhand_core.middleware.step import ToolReport
from benchhand_core.record import contracts
from benchhand_core.record.errors import RecordError
from benchhand_core.record.evidence import scope
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.digest import LEDGER_FILES, MANIFEST, SOURCES_DIR, cited_paths
from benchhand_core.record.evidence.paths import SEALED_ROOT
from benchhand_core.record.evidence.reader import carried_checks, read_built_version
from benchhand_core.record.evidence.view import mapping, view
from benchhand_core.record.finding import Severity
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.record.limits import ENTRIES
from benchhand_core.record.store import TXN_GENERATION, read_inconsistent, read_record
from benchhand_core.storage.atomic import write_atomic
from benchhand_core.storage.inside import inside, read_regular
from benchhand_core.storage.observed import observing_packaged
from benchhand_core.storage.served import serving
from benchhand_core.tools.ports import JobServicePort
from benchhand_core.tools.reads import reporting_packaged

if TYPE_CHECKING:
    from benchhand_core.config.limits import ResolvedLimits

__all__ = [
    "INPUTS_UNRESOLVED",
    "INPUT_UNREPORTED",
    "INPUT_UNSTAMPABLE",
    "JOB_KIND",
    "JOB_UNAVAILABLE",
    "JobPath",
    "JobThresholds",
    "assess_version",
    "choose_path",
    "estimate",
    "job_kind",
    "register_job_kind",
    "unstampable",
]

log = logging.getLogger("benchhand.evidence")

JOB_KIND = "evidence/assess"
INPUTS_UNRESOLVED = "evidence.inputs_unresolved"
INPUT_UNREPORTED = "evidence.input_unreported"
INPUT_UNSTAMPABLE = "evidence.input_unstampable"
JOB_UNAVAILABLE = "evidence.job_unavailable"
HASH_MISMATCH = "evidence.hash_mismatch"
_PACKETS_LIMIT = "evidence.job_threshold_packets"
_BYTES_LIMIT = "evidence.job_threshold_bytes"

_TOOL = "evidence.assess"
_FIX_CITATIONS = "fix the named citations"
_RENAME = "rename the named file, or the file a link leads to, so its path holds no backslash"
_JOBS = "call evidence.assess on a surface that runs jobs, such as the MCP server"
_NOT_ENDED = "an input of the job was not read to its end"
_WORKER_FAILED = 1
_REGULAR = 0o100000
_FILE_TYPE = 0o170000


def assess_version(root: Path, label: str, today: date) -> EvidenceAssessment:
    """The assessment of the sealed version `label` of the project at `root`, on the record and the version as they
    stand, with the shipped guideline sets not read. Raises ``RecordError`` for a record or a built version that
    doesn't read."""
    record = read_record(root).record()
    built = read_built_version(root, record, label, shipped_guidelines=None)
    return assess(record, built, today)


# --- the manifests and the estimate --------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Manifest:
    """A manifest.json read once before the start: its project path, its bytes and what they parse as."""

    path: str
    raw: bytes
    data: dict[str, Any]


def _read_manifest(root: Path, path: str) -> _Manifest | str:
    """The manifest.json at the project path `path`, read once through the text cap, or why it doesn't read as a JSON
    object."""
    try:
        raw = read_regular(inside(root, path), MAX_TEXT_BYTES)
    except (FileNotFoundError, NotADirectoryError):
        return f"it has no {MANIFEST}"
    except (OSError, ValueError):  # a path outside the project is a ValueError
        return f"its {MANIFEST} does not read"
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        return f"its {MANIFEST} is not JSON"
    return _Manifest(path, raw, data) if isinstance(data, dict) else f"its {MANIFEST} is not a JSON object"


@dataclass(frozen=True)
class Estimate:
    """What a version manifest says the assessment will do: the packets it lists as carried, and the bytes of the
    files it lists and of the carried check bundles."""

    packets: int
    declared_bytes: int

    def over(self, thresholds: JobThresholds) -> bool:
        """Whether the estimate is over either of `thresholds`, so the assessment runs as a job."""
        return self.packets > thresholds.packets or self.declared_bytes > thresholds.declared_bytes


@dataclass(frozen=True)
class JobThresholds:
    """The job threshold in force (spec 007, FR-044): the most packets a version may list as carried and the most
    bytes it may declare, and still be assessed in the call. Each defaults to its registry entry's default."""

    packets: int = ENTRIES[_PACKETS_LIMIT].default
    declared_bytes: int = ENTRIES[_BYTES_LIMIT].default

    @classmethod
    def of(cls, limits: ResolvedLimits) -> JobThresholds:
        """The thresholds `limits` resolved: the user's file, the project's file or ``--limit`` over each default."""
        return cls(limits.values[_PACKETS_LIMIT].value, limits.values[_BYTES_LIMIT].value)


def _size(path: Path) -> int:
    """The size on disk of the regular file `path`, looked up and never opened, links not followed; 0 for anything
    else."""
    try:
        info = path.lstat()
    except OSError:
        return 0
    return info.st_size if (info.st_mode & _FILE_TYPE) == _REGULAR else 0


def _one_name(name: object) -> bool:
    return isinstance(name, str) and name not in ("", ".", "..") and "/" not in name


def _declared_size(folder: Path, name: object) -> int:
    """The size of the file `name` below `folder`; 0 for a name that leaves the folder."""
    if not isinstance(name, str) or name.startswith("/") or ".." in name.split("/"):
        return 0
    return _size(folder / name)


def _bundle_bytes(root: Path, bundle: str) -> int:
    """The bytes of the members the manifest of the check bundle `bundle` lists, by their sizes on disk: the manifest
    is read, no member is opened, no folder is walked and no link is followed, so a file the manifest doesn't list
    counts for nothing. 0 for a manifest that doesn't read or lists no files."""
    manifest = _read_manifest(root, f"{bundle}/{MANIFEST}")
    listed = manifest.data.get("files") if isinstance(manifest, _Manifest) else None
    if not isinstance(listed, dict):
        return 0
    return sum(_declared_size(root / bundle, name) for name in listed)


def _estimate_of(
    root: Path, label: str, manifest: dict[str, Any], thresholds: JobThresholds
) -> Estimate | None:
    try:
        carried = carried_checks(SEALED_ROOT, manifest)
    except (KeyError, TypeError):
        return None
    listed = manifest.get("files")
    names = listed if isinstance(listed, dict) else {}
    declared = sum(_declared_size(root / SEALED_ROOT / "versions" / label, name) for name in names)
    if len(carried) > thresholds.packets:
        return Estimate(
            len(carried), declared
        )  # over on its packets: no bundle manifest is read for its bytes
    checks = f"{SEALED_ROOT}/checks/{label}"
    declared += sum(_bundle_bytes(root, f"{checks}/{subject}") for subject in carried if _one_name(subject))
    return Estimate(len(carried), declared)


def _version_manifest(root: Path, label: str) -> _Manifest | str:
    return _read_manifest(root, f"{SEALED_ROOT}/versions/{label}/{MANIFEST}")


def estimate(root: Path, label: str, thresholds: JobThresholds | None = None) -> Estimate | None:
    """The estimate of the version `label`, from its manifest alone and the sizes of the files it lists and of the
    files of its carried check bundles, or None when the manifest doesn't read, which leaves the call to the path
    that reports why. A version over the packet threshold of `thresholds` has no bundle manifest read for its bytes."""
    manifest = _version_manifest(root, label)
    if isinstance(manifest, str):
        return None
    return _estimate_of(root, label, manifest.data, thresholds or JobThresholds())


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


def _resolve_bundle(root: Path, bundle: str) -> _Manifest | str:
    """The manifest of `bundle`, read once and checked against the bundle manifest contract, or why the packet
    doesn't resolve."""
    manifest = _read_manifest(root, f"{bundle}/{MANIFEST}")
    if isinstance(manifest, str):
        return manifest
    found = contracts.violations("bundle-manifest", manifest.data)
    if found:
        return f"its {MANIFEST} breaks the bundle manifest contract at {found[0].pointer or '/'}"
    return manifest


def _finding(code: str, path: str, message: str, action: str) -> Finding:
    """An error about the project file `path`, named by its path when a finding can hold it."""
    where = {"path": path} if stampable(None, path) else {"subject": "evidence"}
    fields = {"code": code, "severity": Severity.error, "message": message, "action": action, **where}
    return Finding.model_validate(fields)


def _resolved(root: Path, bundles: list[str]) -> tuple[dict[str, _Manifest], list[Finding]]:
    """The manifest of each of `bundles` that resolves, by bundle, and the finding of each that doesn't."""
    read: dict[str, _Manifest] = {}
    unresolved: list[Finding] = []
    for bundle in bundles:
        found = _resolve_bundle(root, bundle)
        if isinstance(found, str):
            message = f"The cited packet {bundle} doesn't resolve before the start: {found}."
            unresolved.append(_finding(INPUTS_UNRESOLVED, f"{bundle}/{MANIFEST}", message, _FIX_CITATIONS))
        else:
            read[bundle] = found
    return read, unresolved


def _citations(record: Any) -> set[tuple[str, str]]:
    """Each (bundle, manifest sha256) the ledger cites: its entries' bundles and its dispositions' producers."""
    evidence = view(record)
    bundles = [mapping(entry.get("bundle")) for entry in evidence.evidence]
    producers = [mapping(disposition.get("producer")) for disposition in evidence.dispositions]
    pairs = {(item.get("path"), item.get("manifest_sha256")) for item in bundles}
    pairs |= {(item.get("bundle"), item.get("manifest_sha256")) for item in producers}
    return {(path, sha) for path, sha in pairs if isinstance(path, str) and isinstance(sha, str)}


def _mismatches(record: Any, read: dict[str, _Manifest]) -> list[Finding]:
    """The ``evidence.hash_mismatch`` of each manifest the ledger cites with a sha256 its bytes don't have."""
    found: list[Finding] = []
    for bundle, cited in sorted(_citations(record)):
        manifest = read.get(bundle)
        actual = None if manifest is None else hashlib.sha256(manifest.raw).hexdigest()
        if actual is not None and actual != cited:
            path = f"{bundle}/{MANIFEST}"
            message = (
                f"The ledger cites {path} with sha256 {cited}, but it reads as {actual} before the start."
            )
            found.append(_finding(HASH_MISMATCH, path, message, _FIX_CITATIONS))
    return found


def _files_below(root: Path, folder: str) -> Iterator[str]:
    """Each file below the project folder `folder` by project path, found by listing: none is opened."""
    for directory, _folders, names in os.walk(root / folder, followlinks=False):
        for name in names:
            yield (Path(directory) / name).relative_to(root).as_posix()


def _reported_paths(root: Path, label: str, listed: list[str], known: set[str]) -> list[str]:
    """The path of every file the job may open: the record below design/, the version's folder and its checks
    folder, the files the cited packets' manifests list, and the `known` inputs (``_known_paths``)."""
    found: set[str] = {*listed, *known}
    for folder in ("design", f"{SEALED_ROOT}/versions/{label}", f"{SEALED_ROOT}/checks/{label}"):
        found.update(_files_below(root, folder))
    return sorted(found)


def _known_paths(root: Path, record: Any, bundles: list[str]) -> set[str]:
    """The inputs the assessment is known to read, whose names the start checks a stamp can hold: the ledger files,
    the files the ledger cites, the sources folder and the record's transaction generation. The manifests are
    checked as they are handed over; any other reported file is checked as the job opens it."""
    found: set[str] = {TXN_GENERATION, *LEDGER_FILES, *_files_below(root, SOURCES_DIR)}
    found.update(cited_paths(view(record), bundles))
    return found


@dataclass(frozen=True)
class _Job:
    """What the start hands the job: its own report, which holds the reported paths and the inputs the start read
    for it, and the bytes of each manifest the start read, by resolved path."""

    report: ToolReport
    manifests: dict[Path, bytes]
    fresh: frozenset[Path]


def _handed(root: Path, job: ToolReport, manifests: list[_Manifest]) -> dict[Path, bytes]:
    """Report each of `manifests` to `job` with the digest of its bytes, and give them by resolved path."""
    top = root.resolve()
    handed: dict[Path, bytes] = {}
    for manifest in manifests:
        where = inside(root, manifest.path)
        job.pre_read_input(None, where.relative_to(top).as_posix(), data=manifest.raw)
        handed[where] = manifest.raw
    return handed


def _other_manifests(label: str, paths: list[str], read: set[str]) -> list[str]:
    """The path of each bundle manifest among `paths` that isn't in `read`, as a bundle no citation names holds one:
    a manifest chosen by its place at a bundle's root, `<checks>/<bundle>/manifest.json`, and never by its name, so a
    bundle's payload named manifest.json is the job's to open. Nothing is opened."""
    checks = f"{SEALED_ROOT}/checks/{label}/"
    below = ((path, path.removeprefix(checks).split("/")) for path in paths if path.startswith(checks))
    return [path for path, parts in below if parts[1:] == [MANIFEST] and path not in read]


def _unstampable_known(context: CallContext, paths: list[str]) -> list[str]:
    """The contained name of each of `paths` that a stamp can't name, sorted; a path outside every root is left to
    the report, which refuses it."""
    named = (contained_name(path, context) for path in paths)
    return sorted({found[1] for found in named if found is not None and not stampable(*found)})


def _job_of(
    root: Path, call: CallState, label: str, inputs: tuple[list[str], set[str]], manifests: list[_Manifest]
) -> _Job | Envelope:
    """The job's report with every path of the reported `inputs` reported, `manifests` and the shipped table read
    into it; or the refusal of a known input of `inputs` a stamp can't name."""
    paths, known = inputs
    job = ToolReport(call.context)
    for path in paths:
        job.reserve_input(path)
    others = _other_manifests(label, paths, {manifest.path for manifest in manifests})
    names = _unstampable_known(call.context, sorted({*known, *others, *(item.path for item in manifests)}))
    if names:
        return unstampable(names)
    found = (_read_manifest(root, path) for path in others)
    handed = _handed(root, job, [*manifests, *(item for item in found if isinstance(item, _Manifest))])
    with reporting_packaged(job):
        scope.shipped()  # the table the job reads, reported to its report and to the call's before the start
    return _Job(job, handed, frozenset({inside(root, TXN_GENERATION)}))


def _prepared(call: CallState, root: Path, label: str, version: _Manifest) -> _Job | Envelope:
    """The job of the version `label`, whose manifest the start read as `version`, or the call's refusal."""
    try:
        record = read_record(root).record()
    except RecordError as failure:
        return _failed(failure.findings())
    bundles = _cited_bundles(label, version.data, record)
    read, unresolved = _resolved(root, bundles)
    if unresolved:
        return _refused(unresolved, "a cited packet doesn't resolve, so no job started")
    mismatched = _mismatches(record, read)
    if mismatched:
        return _refused(
            mismatched, "a cited packet manifest isn't the one the ledger cites, so no job started"
        )
    listed = [f"{bundle}/{name}" for bundle, found in read.items() for name in sorted(found.data["files"])]
    known = _known_paths(root, record, bundles)
    paths = _reported_paths(root, label, listed, known)
    return _job_of(root, call, label, (paths, known), [version, *read.values()])


# --- the body's choice ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class JobPath:
    """The body's choice of path. `envelope` is the call's answer when the job path ends it (`pending`, or a refusal
    before any start), and None when the assessment runs in the call."""

    envelope: Envelope | None = None


SYNC = JobPath()


def _refused(
    findings: list[Finding], reason: str, action: str = _FIX_CITATIONS, *, user: bool = False
) -> Envelope:
    step = EnvelopeNextAction(tool=_TOOL, arguments={}, reason=action, needs_user=user)
    return build(
        ResultParts(status=EnvelopeStatus.refused, findings=findings, reason=reason, next_actions=[step])
    )


def _failed(findings: list[Finding]) -> Envelope:
    action = EnvelopeNextAction(
        tool="record.validate", arguments={}, reason="fix the named findings", needs_user=False
    )
    return build(ResultParts(status=EnvelopeStatus.error, findings=findings, next_actions=[action]))


def unstampable(names: list[str]) -> Envelope:
    """The refusal of an assessment that read, or would read, the files `names` (contained project paths), whose
    names a provenance stamp can't hold: nothing is credited, so no stamp leaves out a credited file."""
    findings = _unstampable_findings(names)
    return _refused(findings, "an input's name can't be stamped, so nothing is credited", _RENAME, user=True)


def _unstampable_findings(names: list[str]) -> list[Finding]:
    return [
        Finding.model_validate(
            {
                "code": INPUT_UNSTAMPABLE,
                "severity": Severity.error,
                "subject": "evidence",
                "message": f"The assessment reads the file {ascii(name)}, whose name a provenance stamp can't hold, "
                "so nothing is credited.",
                "action": _RENAME,
            }
        )
        for name in names
    ]


def _dumped(findings: list[Finding]) -> list[dict[str, Any]]:
    return [found.model_dump(mode="json", exclude_none=True) for found in findings]


def _job_unavailable() -> Envelope:
    message = "The version is over the job threshold, so it is assessed only as a job, and this surface runs no jobs."
    finding = Finding.model_validate(
        {
            "code": JOB_UNAVAILABLE,
            "severity": Severity.error,
            "subject": "evidence",
            "message": message,
            "action": _JOBS,
        }
    )
    return _refused([finding], "the assessment needs a job, and no job service runs", _JOBS, user=True)


def choose_path(  # noqa: PLR0913 - the call, the version, the thresholds, the job port and the two ways to finish
    call: CallState,
    label: str,
    *,
    thresholds: JobThresholds,
    jobs: JobServicePort,
    today: Callable[[], date],
    make: Callable[[EvidenceAssessment], Envelope],
) -> JobPath:
    """The path of the call for the resolved version `label`: the assessment in the call (``SYNC``) when the manifest
    is under both of `thresholds`, else the job path as the module describes."""
    root = call.context.project_root
    assert root is not None  # the caller checked
    version = _version_manifest(root, label)
    if isinstance(version, str):
        return SYNC
    expected = _estimate_of(root, label, version.data, thresholds)
    if expected is None or not expected.over(thresholds):
        return SYNC
    job = _prepared(call, root, label, version)
    if isinstance(job, Envelope):
        return JobPath(job)
    return _started(call, label, job, jobs, (today, make))


def _started(
    call: CallState,
    label: str,
    job: _Job,
    jobs: JobServicePort,
    finish: tuple[Callable[[], date], Callable[[EvidenceAssessment], Envelope]],
) -> JobPath:
    assert call.arguments is not None  # the body runs only on validated arguments
    root = call.context.project_root
    assert root is not None
    work = _Assessing(root, label, job, *finish, contextvars.copy_context())
    start = JobStart(
        tool=_TOOL,
        arguments=call.arguments,
        spec=WorkSpec(kind=JOB_KIND, launcher=work.launch),
        finaliser=call.job_finaliser(job.report),
    )
    try:
        outcome = jobs.run(lambda service: start_job(service, start))
    except JobServiceUnavailable:
        return JobPath(_job_unavailable())  # FR-044: over the threshold the assessment never runs in the call
    if isinstance(outcome, Refused):
        findings = [outcome.finding]
        refusal = build(
            ResultParts(status=outcome.status, findings=findings, next_actions=list(outcome.next_actions))
        )
        return JobPath(refusal)
    return JobPath(build(ResultParts(status=EnvelopeStatus.pending, job=outcome.handle)))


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
        **({"path": error.path} if stampable(None, error.path) else {"subject": "evidence"}),
    }
    return _report([Finding.model_validate(fields).model_dump(mode="json", exclude_none=True)])


@contextmanager
def _declared_packaged(report: ToolReport) -> Iterator[None]:
    """Refuse, as ``InputNotReserved`` once the block ends, each packaged file the block loads that `report` doesn't
    hold with the digest it was loaded at: the start reports each one the job reads."""
    seen: set[tuple[Path, str]] = set()
    with observing_packaged(lambda path, sha256: seen.add((path, sha256))):
        yield
    tops = [folder.resolve() for folder in report.context.package_roots]
    if not tops:
        return  # nothing is stamped under the package root, and the start's report holds the refusal
    held = {(item.path, item.sha256) for item in report.inputs if item.root is NamedRoot.package}
    for path, sha256 in sorted(seen):
        real = path.resolve()
        top = next((top for top in tops if real.is_relative_to(top)), None)
        if top is None:  # outside every declared root: the basename is for the diagnostic only
            raise InputNotReserved(real.name)
        name = named_path(NamedRoot.package, top, real)
        if (name, sha256) not in held:
            raise InputNotReserved(name)


class _Assessing:
    """The work of one job: the assessment of `label`, read through the opener of the job's own report."""

    def __init__(  # noqa: PLR0913 - what the job needs of the call, each its own argument
        self,
        root: Path,
        label: str,
        job: _Job,
        today: Callable[[], date],
        make: Callable[[EvidenceAssessment], Envelope],
        context: contextvars.Context,
    ) -> None:
        self._root = root
        self._label = label
        self._job = job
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
        """The job's output and exit status. However it ends, an input not read to its end leaves the stamp out, and
        the job's report is frozen, which lets the finaliser stamp from it."""
        report = self._job.report
        once = _ReadOnce(report, self._job)
        try:
            once.settle()
            with _declared_packaged(report), serving(once.open):
                return self._output()
        except InputNotReserved as error:
            return _unreported(error), _WORKER_FAILED
        except _Unstampable as error:
            return _report(_dumped(_unstampable_findings([error.name]))), _WORKER_FAILED
        finally:
            if not once.all_read_to_the_end():
                report.unstampable = _NOT_ENDED
            report.freeze()

    def _output(self) -> tuple[bytes | None, int]:
        try:
            assessment = assess_version(self._root, self._label, self._today())
        except RecordError as failure:
            return _report(_dumped(failure.findings())), _WORKER_FAILED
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


class _Unstampable(Exception):
    """The job opened a reported file whose name, `name`, a stamp can't hold: nothing is credited."""

    def __init__(self, name: str) -> None:
        super().__init__("the job opened a file whose name a provenance stamp can't hold")
        self.name = name


class _ReadOnce:
    """The opener of a job: each file is read through the step interface once. A manifest the start read is served
    from the bytes the start read and handed over, and never opened. A file of up to the text cap that was read to its
    end is served again from the bytes first read, so the record, the inventory and the stamp all name the one
    reading even when the file changes during the job; a larger file is opened again. A file whose name a stamp can't
    hold is refused as it is opened (``_Unstampable``), before any byte of it is read.

    A `fresh` file, the record's transaction generation, is opened and read each time, and must hold what it held as
    the job began (``settle``): a record write during the job is ``record.read_inconsistent``, as the record reader's
    second pass would read the documents of the first from the kept bytes and could certify a mixture."""

    def __init__(self, report: ToolReport, job: _Job) -> None:
        self._report = report
        self._kept: dict[Path, bytes] = dict(job.manifests)
        self._fresh = job.fresh
        self._first: dict[Path, bytes | None] = {}
        self._opened: list[InputHandle] = []

    def settle(self) -> None:
        """Take what each fresh file holds as the job begins: its bytes, or None while it is absent."""
        self._first = {path: self._read(path) if os.path.lexists(path) else None for path in self._fresh}

    def open(self, path: Path) -> BufferedIOBase:
        kept = self._kept.get(path)
        if kept is not None:
            return BytesIO(kept)
        self._refuse_unstampable(path)
        if path in self._fresh:
            data = self._read(path)
            if data != self._first.get(path):
                raise read_inconsistent()
            return BytesIO(data)
        handle = self._report.open_reserved(path)
        self._opened.append(handle)
        return _Keeping(handle, lambda data: self._kept.update({path: data}), MAX_TEXT_BYTES)

    def _refuse_unstampable(self, path: Path) -> None:
        try:
            found = contained_name(path, self._report.context)
        except InputOutsideRoots:
            return  # the report refuses it as it opens it, and keeps the refusal
        if found is not None and not stampable(*found):
            raise _Unstampable(found[1])

    def _read(self, path: Path) -> bytes:
        handle = self._report.open_reserved(path)
        self._opened.append(handle)
        with handle:
            return handle.read(MAX_TEXT_BYTES + 1)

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
