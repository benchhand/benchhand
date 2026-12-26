# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``evidence.assess`` as a sync-or-job tool (spec 007, FR-028, FR-044, FR-045; spec 011, FR-023, FR-051, FR-062;
bead bhn-w38s), through the shipped registry, wiring and spec 011's ``Chain.call``.

Most tests drive the job by hand. A recording job service keeps the ``JobStart`` the body passed and runs nothing;
the test then runs the work the start names, as the service does, and hands the output to the start's finaliser. So
the test, not the job, decides when the job reads, and a file can change between the start and the job's read. The
files the job opens are watched at the system's opens, and the bytes it reads at the handles of the step interface,
so neither the stamp nor the report is its own oracle. One test runs the job on the real ``JobService``."""

from __future__ import annotations

import hashlib
import io
import json
import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus
from benchhand_core.config.limits import REGISTRY, ResolvedLimits, resolve_limits
from benchhand_core.config.load import CONFIG_FILE, ConfigPaths, load_config
from benchhand_core.jobs import (
    JobKinds,
    JobService,
    JobStart,
    WorkLaunch,
    WorkSpec,
    job_result,
)
from benchhand_core.jobs.errors import KindRequiresOwnTool
from benchhand_core.jobs.finalise import FinishedJob
from benchhand_core.jobs.work import BoundedLog
from benchhand_core.middleware import (
    CallContext,
    Envelope,
    InputHandle,
    InputNotReserved,
    NamedRoot,
    Surface,
    ToolReport,
    build_chain,
)
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.record import documents
from benchhand_core.record.evidence import scope
from benchhand_core.record.store import TXN_GENERATION, save_document_text
from benchhand_core.storage.observed import note_packaged
from benchhand_core.tools import evidence_job
from flow.conftest import lamp_arm as lamp_arm  # a converted lamp-arm project root
from flow.conftest import parse_each_text_once_cached
from job_support import wait_until
from middleware.test_audit_step import entries_in
from recheck_support import FLAGS_FILE
from record.evidence.conftest import build, seal_check
from store_support import patch_store

from api.test_validation_tools import (
    ASSESS,
    CAD_BUNDLE,
    DIGEST,
    PACKAGE_ROOT,
    _RunInputs,
    carried_packet,
    carried_refused_packet,
    codes,
    observed,
    packet_with_a_ledger_entry,
    reported,
    sealed,
    second_seal_of_v1,
    wire,
)
from api.test_validation_tools import opened as opened  # the fixture that watches the opens

pytestmark = pytest.mark.skipif(
    not Path("/proc/self/fd").is_dir(), reason="the opens are named through /proc"
)

DAY = date(2026, 12, 20)
LEDGER = "design/manufacturing/evidence.yaml"
READBACK_FILE = "design/docs/readback.txt"
JOB_ARGUMENTS: dict[str, Any] = {}
"""The arguments of the calls here: no `version`, so the latest sealed version is the one assessed."""
PACKETS = "evidence.job_threshold_packets"
BYTES = "evidence.job_threshold_bytes"
OVER = {BYTES: 1}
"""A job threshold every sealed version is over, as ``--limit`` sets it: one byte, which the files each version's
manifest lists pass."""
IN_FORCE: dict[str, int] = {}
"""The ``--limit`` values of a call that names none: none, so each threshold is its registry default."""


# --- a job service that keeps the start, and the call through the shipped chain -----------------------------------


def _handle(job_id: str, arguments: dict[str, Any]) -> JobHandle:
    return JobHandle.model_validate(
        {
            "jobId": job_id,
            "kind": "evidence/assess",
            "idempotencyKey": None,
            "inputsDigest": "a" * 64,
            "status": "running",
            "progress": {"fraction": None, "message": None},
            "resultPath": None,
            "logPath": f"/home/user/lamp/.benchhand/logs/jobs/{job_id}.log",
            "exitCode": None,
            "error": None,
            "createdAt": "2026-12-20T05:08:13Z",
            "startedAt": "2026-12-20T05:08:14Z",
            "finishedAt": None,
        }
    )


@dataclass
class RecordingService:
    """Spec 004's service as far as a body's start goes: it keeps each ``JobStart`` and runs nothing."""

    starts: list[JobStart] = field(default_factory=list)

    def start_or_replay(self, start: JobStart) -> tuple[JobHandle, bool]:
        self.starts.append(start)
        return _handle(f"job{len(self.starts)}", dict(start.arguments)), False


@dataclass
class Port:
    """The job port of a run, over any service."""

    service: Any

    def run[T](self, operation: Callable[[Any], T], /) -> T:
        return operation(self.service)


@dataclass(frozen=True)
class _Inputs(_RunInputs):
    """A run's inputs with the limits the edge resolves: the project's ``benchhand.toml``, when there is one, and
    the ``--limit`` values `cli` over each registry default."""

    cli: Mapping[str, int] = field(default_factory=dict)

    @property
    def limits(self) -> ResolvedLimits:
        assert self.project_root is not None
        paths = ConfigPaths(user_file=None, project_file=self.project_root / CONFIG_FILE)
        loaded = load_config(paths, limit_paths=REGISTRY.key_paths())
        return resolve_limits(loaded.layers, self.cli)


def call(
    root: Path, tool: str, arguments: Any, jobs: Port | None = None, limits: Mapping[str, int] | None = None
) -> Envelope:
    """`tool` through the shipped registry, wiring and chain, with `jobs` as the run's job service and `limits` as
    the run's ``--limit`` values, ``IN_FORCE`` when None."""
    cli = dict(IN_FORCE if limits is None else limits)
    inputs = _Inputs(root, cli=cli) if jobs is None else _Inputs(root, jobs=jobs, cli=cli)  # type: ignore[arg-type]
    _registry, chain = build_chain(inputs, defined_flags=defined_flags(FLAGS_FILE), enabled_flags=())
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        package_roots=(PACKAGE_ROOT,),
    )
    return chain.call(tool, json.dumps(arguments).encode(), context)


@pytest.fixture(autouse=True)
def table_read_again() -> None:
    """The shipped service-class table is loaded once per process; read it again for each test, so its read shows."""
    scope._loaded.cache_clear()  # noqa: SLF001 (the test needs the table's open to show)


@pytest.fixture(autouse=True)
def parse_each_text_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """The record's YAML parse is kept per text, as in tests/flow: each call reads the lamp-arm record several times,
    and the pure-Python parse of the same few hundred texts was most of a test's time. A file that changes between
    two reads is a different text, so it parses again; the opens the tests watch are unaffected."""
    patch_store(monkeypatch, "parse_yaml", parse_each_text_once_cached)


@pytest.fixture
def recording() -> RecordingService:
    return RecordingService()


@pytest.fixture
def job_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every sealed version is over the job threshold."""
    for name, value in OVER.items():
        monkeypatch.setitem(IN_FORCE, name, value)


def started(recording: RecordingService) -> JobStart:
    assert len(recording.starts) == 1, recording.starts
    return recording.starts[0]


@dataclass
class Ended:
    """A job run to its end by hand: the final result the finaliser kept, and what the job read."""

    result: dict[str, Any]
    status: JobStatus
    output: bytes | None

    @property
    def payload(self) -> dict[str, Any]:
        return self.result["payload"]

    @property
    def stamped(self) -> dict[tuple[str | None, str], str]:
        return {
            (item.get("root"), item["path"]): item["sha256"] for item in self.result["provenance"]["inputs"]
        }


def run_job(start: JobStart, folder: Path, job_id: str = "job1") -> Ended:
    """Run the work `start` names and finalise its output, as the job service does when the job ends."""
    assert isinstance(start.spec, WorkSpec)
    output = folder / f"{job_id}.output.json"
    launch = WorkLaunch(job_id, folder, output, BoundedLog(io.BytesIO()), 5.0)
    work = start.spec.launcher(launch)
    assert wait_until(work.exited, 60), "the job didn't end"
    status = JobStatus.succeeded if work.terminate(1.0) == 0 else JobStatus.failed
    data = output.read_bytes() if output.exists() else None
    finished = FinishedJob(job_id, start.tool, start.arguments, status, data)
    return Ended(json.loads(start.finaliser.finalise(finished)), status, data)


@pytest.fixture
def seen_through_the_opener(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[bytes]]:
    """The bytes each open of each file read through the step interface's handles, by resolved path."""
    got: dict[str, list[bytes]] = {}
    names: dict[int, str] = {}
    real_open, real_read = ToolReport.open_reserved, InputHandle.read

    def open_reserved(self: ToolReport, path: Any, **keywords: Any) -> InputHandle:
        handle = real_open(self, path, **keywords)
        names[id(handle)] = str(Path(path).resolve())
        got.setdefault(names[id(handle)], []).append(b"")
        return handle

    def read(self: InputHandle, size: int | None = -1, /) -> bytes:
        data = real_read(self, size)
        got[names[id(self)]][-1] += data
        return data

    monkeypatch.setattr(ToolReport, "open_reserved", open_reserved)
    monkeypatch.setattr(InputHandle, "read", read)
    return got


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sync_call(root: Path, tool: str = ASSESS, arguments: Any = JOB_ARGUMENTS) -> Envelope:
    """The call that runs in the call: the shipped thresholds, which the version is under, and no job service."""
    return call(root, tool, arguments, limits={})


def two_carried_packets(root: Path) -> None:
    """Two carried, sealed packets for v1, `cad` and `fea`, and no ledger entry: a version of two packets."""
    manifest = root / ".benchhand/sealed/versions/v1/manifest.json"
    listing = json.loads(manifest.read_text(encoding="utf-8"))
    listing["carried"] = [{"kind": "checks", "subject": subject} for subject in ("cad", "fea")]
    manifest.write_text(json.dumps(listing, indent=1, sort_keys=True), encoding="utf-8")
    version_sha = sha(manifest.read_bytes())
    for subject in ("cad", "fea"):
        bundle = root / ".benchhand/sealed/checks/v1" / subject
        bundle.mkdir(parents=True)
        (bundle / "result.json").write_text(json.dumps(carried_packet()), encoding="utf-8")
        seal_check(bundle, version_manifest_sha256=version_sha)


def assessed_sync(root: Path, arguments: Any = JOB_ARGUMENTS) -> dict[str, Any]:
    """The payload of the call that runs in the call: under the shipped thresholds, so no job is started."""
    result = sync_call(root, ASSESS, arguments)
    assert result.status is EnvelopeStatus.ok, [found.message for found in result.findings]
    return wire(result)["payload"]


# --- one version, both paths ------------------------------------------------------------------------------------


@pytest.mark.usefixtures("job_threshold")
def test_the_sync_result_and_the_jobs_final_result_carry_the_same_payload(
    lamp_arm: Path, recording: RecordingService, tmp_path: Path
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    sync = assessed_sync(lamp_arm)

    pending = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    ended = run_job(started(recording), tmp_path)

    assert pending.status is EnvelopeStatus.pending
    assert pending.job is not None and pending.job.job_id == "job1"
    assert ended.status is JobStatus.succeeded
    assert ended.result["status"] == "ok"
    assert ended.payload == sync
    assert sync["version"] == "v1"


@pytest.mark.usefixtures("job_threshold")
def test_the_job_runs_through_the_real_job_service_and_its_kept_result_has_the_sync_payload(
    lamp_arm: Path,
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    sync = assessed_sync(lamp_arm)
    with JobService(lamp_arm, grace_seconds=0.5) as service:
        pending = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(service))
        assert pending.status is EnvelopeStatus.pending
        assert pending.job is not None
        job_id = pending.job.job_id

        def ended() -> bool:
            service.reap()
            return service.status(job_id).status not in (JobStatus.queued, JobStatus.running)

        assert wait_until(ended, 60)
        delivered = job_result(service, job_id)
    result = delivered.payload.result  # type: ignore[union-attr]
    assert result["status"] == "ok"
    assert result["payload"] == sync
    assert result["provenance"]["tool"] == ASSESS


# --- the preflight (FR-044) -------------------------------------------------------------------------------------


def manifest_of(root: Path) -> Path:
    return root / ".benchhand/sealed/versions/v1/manifest.json"


def carried_many(root: Path, count: int) -> None:
    """v1 sealed with `count` carried check bundles, each sealed to v1."""
    subjects = tuple(f"S{number:04d}" for number in range(count))
    version_sha = build(root, carried=subjects)
    for subject in subjects:
        bundle = root / ".benchhand/sealed/checks/v1" / subject
        bundle.mkdir(parents=True)
        (bundle / "result.json").write_text("{}", encoding="utf-8")
        seal_check(bundle, version_manifest_sha256=version_sha)


def opened_names(seen: list[Path], root: Path) -> set[str]:
    top = root.resolve()
    return {path.relative_to(top).as_posix() for path in seen if path.is_relative_to(top)}


@pytest.mark.parametrize(("count", "pending"), [(201, True), (200, False)], ids=["over 200", "200"])
def test_a_manifest_listing_over_200_packets_returns_pending_before_any_payload_is_read(
    lamp_arm: Path, recording: RecordingService, opened: list[Path], count: int, pending: bool
) -> None:
    carried_many(lamp_arm, count)
    before = len(opened)

    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))

    read = opened_names(opened[before:], lamp_arm)
    assert len(recording.starts) == (1 if pending else 0)
    if pending:
        assert result.status is EnvelopeStatus.pending
        assert not {name for name in read if name.endswith("/result.json")}, (
            "a payload was read before the start"
        )
    else:
        assert result.status is not EnvelopeStatus.pending, "the assessment ran in the call"
        assert {name for name in read if name.endswith("/result.json")}


def test_a_manifest_listing_over_256_mib_returns_pending_before_any_payload_is_read_or_hashed(
    lamp_arm: Path, recording: RecordingService, opened: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    sealed(lamp_arm)
    manifest = manifest_of(lamp_arm)
    listing = json.loads(manifest.read_text(encoding="utf-8"))
    big = manifest.parent / "big.bin"
    with big.open("wb") as handle:
        handle.truncate(256 * 1024 * 1024 + 1)
    listing["files"]["big.bin"] = "0" * 64
    manifest.write_text(json.dumps(listing, indent=1, sort_keys=True), encoding="utf-8")
    hashed: list[Path] = []
    from benchhand_core.storage import inside  # noqa: PLC0415

    real = inside.sha256_regular
    monkeypatch.setattr(inside, "sha256_regular", lambda path: (hashed.append(path), real(path))[1])
    before = len(opened)

    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))

    assert result.status is EnvelopeStatus.pending
    assert len(recording.starts) == 1
    assert hashed == []
    assert big.resolve() not in opened[before:]


def test_a_version_under_both_thresholds_runs_in_the_call(
    lamp_arm: Path, recording: RecordingService
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    assert result.status is EnvelopeStatus.ok
    assert recording.starts == []


@pytest.mark.parametrize(
    ("limits", "make"),
    [({PACKETS: 1}, two_carried_packets), ({BYTES: 1}, packet_with_a_ledger_entry)],
    ids=["packets", "bytes"],
)
def test_with_no_job_service_a_version_over_either_threshold_is_refused_not_assessed_in_the_call(
    lamp_arm: Path, opened: list[Path], limits: dict[str, int], make: Callable[[Path], None]
) -> None:
    sealed(lamp_arm)
    make(lamp_arm)
    before = len(opened)

    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, limits=limits)

    assert result.status is EnvelopeStatus.refused
    assert codes(result) == ["evidence.job_unavailable"]
    assert result.payload is None
    assert result.next_actions and result.next_actions[0].needs_user
    read = opened_names(opened[before:], lamp_arm)
    assert not {name for name in read if name.endswith("/result.json")}, "a payload was read in the call"


@pytest.mark.parametrize(("packets", "started_jobs"), [(1, 1), (2, 0)])
def test_the_projects_benchhand_toml_sets_the_packet_threshold(
    lamp_arm: Path, recording: RecordingService, packets: int, started_jobs: int
) -> None:
    """A version of two packets runs as a job under the project's `job_threshold_packets = 1`, and in the call at 2,
    which it isn't over (spec 007, FR-044; spec 009, FR-072)."""
    sealed(lamp_arm)
    two_carried_packets(lamp_arm)
    (lamp_arm / CONFIG_FILE).write_text(f"[evidence]\njob_threshold_packets = {packets}\n", encoding="utf-8")

    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))

    assert len(recording.starts) == started_jobs
    assert (result.status is EnvelopeStatus.pending) is (started_jobs == 1)


@pytest.mark.usefixtures("job_threshold")
def test_evidence_digest_has_no_job_path(lamp_arm: Path, recording: RecordingService) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    result = call(lamp_arm, DIGEST, JOB_ARGUMENTS, Port(recording))
    assert result.status is EnvelopeStatus.ok
    assert recording.starts == []


# --- the reported set and the stamp (FR-045, 011 FR-051, FR-062) ---------------------------------------------------


@pytest.mark.usefixtures("job_threshold")
def test_the_stamp_lists_exactly_the_files_the_job_opens_each_reported_before_the_start_and_digested_as_read(  # noqa: PLR0913
    lamp_arm: Path,
    recording: RecordingService,
    opened: list[Path],
    seen_through_the_opener: dict[str, list[bytes]],
    tmp_path: Path,
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    pending = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    start = started(recording)
    reserved = start.finaliser.report.reserved  # type: ignore[attr-defined]
    version_manifest = ".benchhand/sealed/versions/v1/manifest.json"
    cad_manifest = f"{CAD_BUNDLE}/manifest.json"
    table = ("package", "benchhand_core/record/evidence/data/service-scope.yaml")
    assert {(None, LEDGER), (None, version_manifest), (None, cad_manifest), table} <= reported(
        pending
    ).keys(), (
        "the starting call stamps what it read to resolve the job's inputs, the table it read for the job included"
    )
    before = len(opened)

    ended = run_job(start, tmp_path)

    top = lamp_arm.resolve()
    opens = observed(opened[before:], lamp_arm)
    handed = {(None, version_manifest), (None, cad_manifest), table}
    assert not handed & opens, "the job opens no manifest the start read, nor the table it reported"
    assert ended.stamped.keys() == opens | handed
    for _root, path in handed - {table}:
        assert ended.stamped[(None, path)] == sha((lamp_arm / path).read_bytes())
    assert {
        (None, "design/manufacturing/evidence.yaml"),
        (None, ".benchhand/sealed/checks/v1/cad/result.json"),
    } <= opens
    for root, path in opens:
        if root is None:
            assert (None, path) in reserved, f"{path} was opened but not reported before the start"
            assert [sha(read) for read in seen_through_the_opener[str(top / path)]] == [
                ended.stamped[(root, path)]
            ], path
    assert ended.stamped[("package", "benchhand_core/record/evidence/data/service-scope.yaml")] == sha(
        (PACKAGE_ROOT / "benchhand_core/record/evidence/data/service-scope.yaml").read_bytes()
    )
    assert LEDGER in {path for _root, path in opens}


@pytest.mark.usefixtures("job_threshold")
def test_a_reported_file_changed_in_place_after_the_start_is_stamped_and_credited_as_the_job_read_it(
    lamp_arm: Path,
    recording: RecordingService,
    seen_through_the_opener: dict[str, list[bytes]],
    tmp_path: Path,
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    before = assessed_sync(lamp_arm)
    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    start = started(recording)
    changed = b"readback changed after the start\n"
    (lamp_arm / READBACK_FILE).write_bytes(changed)

    ended = run_job(start, tmp_path)

    assert ended.stamped[(None, READBACK_FILE)] == sha(changed)
    assert seen_through_the_opener[str((lamp_arm / READBACK_FILE).resolve())] == [changed]
    assert ended.payload == assessed_sync(lamp_arm), "the credit is computed from the bytes the job read"
    assert ended.payload != before, "the changed file changes the credit"
    assert ended.payload["acceptance"]["inventory"][READBACK_FILE] == sha(changed)
    assert before["acceptance"]["inventory"][READBACK_FILE] != sha(changed)


def cite_bundle_in_ledger(root: Path, bundle: str) -> None:
    ledger = root / LEDGER
    data = yaml.safe_load(ledger.read_text(encoding="utf-8"))
    data["entries"][0]["bundle"] = {"path": bundle, "manifest_sha256": "e" * 64}
    ledger.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


@pytest.mark.usefixtures("job_threshold")
def test_a_ledger_edited_after_the_start_to_cite_an_unreported_packet_gives_input_unreported_and_no_credit(
    lamp_arm: Path, recording: RecordingService, tmp_path: Path
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    start = started(recording)
    extra = lamp_arm / ".benchhand/sealed/checks/v1/extra"
    extra.mkdir(parents=True)
    (extra / "result.json").write_text("{}", encoding="utf-8")
    seal_check(extra, version_manifest_sha256=sha(manifest_of(lamp_arm).read_bytes()))
    cite_bundle_in_ledger(lamp_arm, ".benchhand/sealed/checks/v1/extra")

    ended = run_job(start, tmp_path)

    assert ended.status is JobStatus.failed
    assert ended.result["status"] == "error"
    assert "evidence.input_unreported" in [found["code"] for found in ended.result["findings"]]
    assert "payload" not in ended.result, "no credit"
    assert "evidence_sha256" not in json.dumps(ended.result), "no digest"
    assert (None, ".benchhand/sealed/checks/v1/extra/manifest.json") not in ended.stamped


@pytest.mark.usefixtures("job_threshold")
def test_a_new_seal_landing_after_the_job_starts_does_not_change_the_version_it_assesses(
    lamp_arm: Path, recording: RecordingService, tmp_path: Path
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    build(lamp_arm, "v2")

    ended = run_job(started(recording), tmp_path)

    assert ended.payload["version"] == "v1"
    assert assessed_sync(lamp_arm)["version"] == "v2"


# --- the refusals (FR-044) ----------------------------------------------------------------------------------------


@pytest.mark.usefixtures("job_threshold")
def test_a_cited_packet_that_does_not_resolve_refuses_the_call_and_starts_no_job(
    lamp_arm: Path, recording: RecordingService
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    (lamp_arm / ".benchhand/sealed/checks/v1/cad/manifest.json").unlink()

    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))

    assert result.status is EnvelopeStatus.refused
    assert codes(result) == ["evidence.inputs_unresolved"]
    assert result.findings[0].path == ".benchhand/sealed/checks/v1/cad/manifest.json"
    assert ".benchhand/sealed/checks/v1/cad" in result.findings[0].message
    assert [action.reason for action in result.next_actions] == ["fix the named citations"]
    assert result.payload is None
    assert recording.starts == [], "spec 004 holds no job for it"


@pytest.mark.usefixtures("job_threshold")
def test_a_ledger_cited_packet_that_does_not_resolve_is_named_too(
    lamp_arm: Path, recording: RecordingService
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    cite_bundle_in_ledger(lamp_arm, ".benchhand/sealed/checks/v1/gone")

    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))

    assert result.status is EnvelopeStatus.refused
    assert [found.path for found in result.findings] == [".benchhand/sealed/checks/v1/gone/manifest.json"]
    assert recording.starts == []


def refusal_no_version(root: Path) -> dict[str, Any]:
    return {}


def refusal_collided(root: Path) -> dict[str, Any]:
    sealed(root)
    second_seal_of_v1(root)
    return {}


def refusal_unknown(root: Path) -> dict[str, Any]:
    sealed(root)
    return {"version": "v9"}


@pytest.mark.parametrize("make", [refusal_no_version, refusal_collided, refusal_unknown])
def test_each_refusal_before_the_path_is_chosen_gives_the_same_finding_on_both_paths(
    lamp_arm: Path, recording: RecordingService, make: Callable[[Path], Any]
) -> None:
    arguments = make(lamp_arm)
    on_sync = call(lamp_arm, ASSESS, arguments, Port(recording))
    on_job = call(lamp_arm, ASSESS, arguments, Port(recording), limits=OVER)

    assert on_job.status is on_sync.status is not EnvelopeStatus.ok
    assert wire(on_job)["findings"] == wire(on_sync)["findings"]
    assert recording.starts == []


@pytest.mark.parametrize("refusal", ["contradicts itself", "another subject"])
@pytest.mark.usefixtures("job_threshold")
def test_a_digest_that_cannot_form_gives_the_same_findings_on_both_paths(
    lamp_arm: Path, recording: RecordingService, tmp_path: Path, refusal: str
) -> None:
    carried_refused_packet(lamp_arm, refusal)
    sync = sync_call(lamp_arm)
    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))

    ended = run_job(started(recording), tmp_path)

    assert sync.status is EnvelopeStatus.error
    assert ended.result["status"] == "error"
    assert [found["code"] for found in ended.result["findings"]] == [
        *codes(sync),
        "chain.job.not_succeeded",
    ]
    assert ended.result["findings"][:2] == wire(sync)["findings"]
    assert ended.payload == wire(sync)["payload"]
    assert "evidence_sha256" not in json.dumps(ended.result)
    assert CAD_BUNDLE in json.dumps(ended.result["findings"])


# --- the chain's finaliser (011 FR-023, FR-062) -------------------------------------------------------------------


def completions(root: Path) -> list[dict[str, Any]]:
    return [entry for entry in entries_in(root / AUDIT_PATH) if entry["status"] != "pending"]


@pytest.mark.usefixtures("job_threshold")
def test_the_jobs_work_passes_the_chain_with_the_tools_own_descriptor(
    lamp_arm: Path, recording: RecordingService, tmp_path: Path
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    start = started(recording)

    ended = run_job(start, tmp_path)

    assert start.tool == ASSESS
    assert ended.result["provenance"]["tool"] == ASSESS
    assert ended.result["provenance"]["contracts"]["payload"]["id"].endswith(
        "evidence-assessment.schema.json"
    )
    (completion,) = completions(lamp_arm)
    assert (completion["tool"], completion["job_id"], completion["status"]) == (ASSESS, "job1", "ok")
    assert completion["provenance"] == ended.result["provenance"]


@pytest.mark.usefixtures("job_threshold")
def test_the_chains_commit_runs_once_for_the_job_and_a_second_finalise_returns_the_first_bytes(
    lamp_arm: Path, recording: RecordingService, tmp_path: Path
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    start = started(recording)
    ended = run_job(start, tmp_path)
    entries = entries_in(lamp_arm / AUDIT_PATH)
    reads = len(os.listdir(lamp_arm / ".benchhand"))
    finished = FinishedJob("job1", start.tool, start.arguments, ended.status, ended.output)

    first = start.finaliser.finalise(finished)
    again = start.finaliser.finalise(finished)

    assert again == first
    assert json.loads(first) == ended.result
    assert entries_in(lamp_arm / AUDIT_PATH) == entries
    assert len(completions(lamp_arm)) == 1
    assert len(os.listdir(lamp_arm / ".benchhand")) == reads


@pytest.mark.usefixtures("job_threshold")
def test_the_job_start_declares_no_idempotency_key(lamp_arm: Path, recording: RecordingService) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    start = started(recording)
    assert "idempotency_key" not in start.arguments
    assert isinstance(start.spec, WorkSpec) and start.spec.kind == "evidence/assess"


def test_the_job_kind_is_in_spec_004_s_registry_and_jobs_start_refuses_it_naming_the_tool() -> None:
    kinds = JobKinds()
    evidence_job.register_job_kind(kinds)
    registered = kinds.get("evidence/assess")
    assert registered is not None and registered.repeatable
    with pytest.raises(KindRequiresOwnTool) as refused:
        kinds.start_of(
            "evidence/assess",
            {},
            project_root=Path("."),
            finaliser=None,  # type: ignore[arg-type]
        )
    assert refused.value.tool == "evidence.assess"


@pytest.mark.usefixtures("job_threshold")
def test_an_input_the_job_read_only_in_part_leaves_the_result_unstamped_rather_than_stamp_a_partial_digest(
    lamp_arm: Path, recording: RecordingService, tmp_path: Path
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    bundle = lamp_arm / ".benchhand/sealed/checks/v1/cad"
    result = bundle / "result.json"
    result.write_text(result.read_text(encoding="utf-8") + " " * (4 * 1024 * 1024 + 1), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=sha(manifest_of(lamp_arm).read_bytes()))
    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))

    ended = run_job(started(recording), tmp_path)

    assert "provenance" not in ended.result
    assert "chain.provenance.not_stamped" in [found["code"] for found in ended.result["findings"]]


@pytest.mark.usefixtures("job_threshold")
def test_an_input_read_in_part_before_an_unreported_file_leaves_the_failed_result_unstamped(
    lamp_arm: Path, recording: RecordingService, tmp_path: Path
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    bundle = lamp_arm / CAD_BUNDLE
    result = bundle / "result.json"
    result.write_text(result.read_text(encoding="utf-8") + " " * (4 * 1024 * 1024 + 1), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=sha(manifest_of(lamp_arm).read_bytes()))
    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    extra = lamp_arm / ".benchhand/sealed/checks/v1/extra"  # listed after cad, so read after its partial read
    extra.mkdir(parents=True)
    (extra / "result.json").write_text("{}", encoding="utf-8")
    seal_check(extra, version_manifest_sha256=sha(manifest_of(lamp_arm).read_bytes()))

    ended = run_job(started(recording), tmp_path)

    found = [found["code"] for found in ended.result["findings"]]
    assert "evidence.input_unreported" in found
    assert "provenance" not in ended.result, (
        "a partial digest is never stamped, on this end of the job either"
    )
    assert "chain.provenance.not_stamped" in found


# --- what the start checks (FR-044) ---------------------------------------------------------------------------


def sources_link_to_a_backslash_name(root: Path) -> str:
    """A file with a backslash in its name, inside the project, and a normal-named link to it in the sources folder,
    whose bytes the inventory hashes under the link's name. The name of the file the link leads to."""
    target = root / "design/docs/odd\\name.txt"
    target.write_text("a datasheet kept under an odd name\n", encoding="utf-8")
    link = root / "design/manufacturing/sources/linked.txt"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    return target.relative_to(root).as_posix()


def test_a_source_linked_to_a_backslash_name_gets_no_digest_on_the_sync_path(lamp_arm: Path) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    name = sources_link_to_a_backslash_name(lamp_arm)

    result = sync_call(lamp_arm)

    assert result.status is EnvelopeStatus.refused
    assert codes(result)[0] == "evidence.input_unstampable"
    assert ascii(name) in result.findings[0].message
    assert result.payload is None
    assert "evidence_sha256" not in json.dumps(wire(result)), "no digest"


@pytest.mark.usefixtures("job_threshold")
def test_a_source_linked_to_a_backslash_name_gets_no_digest_on_the_job_path_and_no_job_starts(
    lamp_arm: Path, recording: RecordingService
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    sources_link_to_a_backslash_name(lamp_arm)

    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))

    assert result.status is EnvelopeStatus.refused
    assert codes(result) == ["evidence.input_unstampable"]
    assert "evidence_sha256" not in json.dumps(wire(result))
    assert recording.starts == []


@pytest.mark.usefixtures("job_threshold")
def test_a_cited_manifest_that_breaks_its_contract_refuses_the_call_before_any_job_starts(
    lamp_arm: Path, recording: RecordingService
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    manifest = lamp_arm / CAD_BUNDLE / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["files"]["result.json"] = "not a sha256"  # still an object of files, so only the contract refuses it
    manifest.write_text(json.dumps(data), encoding="utf-8")

    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))

    assert result.status is EnvelopeStatus.refused
    assert codes(result) == ["evidence.inputs_unresolved"]
    assert result.findings[0].path == f"{CAD_BUNDLE}/manifest.json"
    assert "contract" in result.findings[0].message
    assert recording.starts == []


@pytest.mark.usefixtures("job_threshold")
def test_a_ledger_citing_a_manifest_by_another_sha256_refuses_the_call_before_any_job_starts(
    lamp_arm: Path, recording: RecordingService
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    cite_bundle_in_ledger(lamp_arm, CAD_BUNDLE)  # cited with the sha256 e...e

    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))

    assert result.status is EnvelopeStatus.refused
    assert codes(result) == ["evidence.hash_mismatch"]
    assert result.findings[0].path == f"{CAD_BUNDLE}/manifest.json"
    assert "e" * 64 in result.findings[0].message
    assert [action.reason for action in result.next_actions] == ["fix the named citations"]
    assert recording.starts == []


def sparse(path: Path) -> None:
    """A file of 256 MiB and a byte at `path`, no byte of it written."""
    with path.open("wb") as handle:
        handle.truncate(256 * 1024 * 1024 + 1)


def test_a_listed_carried_check_member_over_256_mib_routes_to_the_job_unread(
    lamp_arm: Path, recording: RecordingService, opened: list[Path]
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    sparse(lamp_arm / CAD_BUNDLE / "scan.bin")
    manifest = lamp_arm / CAD_BUNDLE / "manifest.json"
    listing = json.loads(manifest.read_text(encoding="utf-8"))
    listing["files"]["scan.bin"] = "0" * 64  # listed, so its bytes count; never hashed before the start
    manifest.write_text(json.dumps(listing, indent=1, sort_keys=True), encoding="utf-8")
    before = len(opened)

    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))

    assert result.status is EnvelopeStatus.pending
    assert len(recording.starts) == 1
    read = opened_names(opened[before:], lamp_arm)
    assert f"{CAD_BUNDLE}/scan.bin" not in read
    assert f"{CAD_BUNDLE}/result.json" not in read


def test_an_unlisted_file_over_256_mib_in_a_carried_check_bundle_does_not_route_to_the_job(
    lamp_arm: Path, recording: RecordingService
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    sparse(lamp_arm / CAD_BUNDLE / "scan.bin")  # after the seal: no manifest lists it

    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))

    assert result.status is not EnvelopeStatus.pending
    assert recording.starts == [], "a file no manifest lists counts for nothing in the estimate"


@pytest.mark.usefixtures("job_threshold")
def test_an_uncited_file_with_a_backslash_name_does_not_refuse_the_job(
    lamp_arm: Path, recording: RecordingService, tmp_path: Path
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    (lamp_arm / "design/docs/odd\\name.txt").write_text("a note no assessment reads\n", encoding="utf-8")
    sync = assessed_sync(lamp_arm)

    pending = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    ended = run_job(started(recording), tmp_path)

    assert pending.status is EnvelopeStatus.pending
    assert ended.status is JobStatus.succeeded, ended.result.get("findings")
    assert ended.payload == sync


@pytest.mark.usefixtures("job_threshold")
def test_a_reported_file_with_a_backslash_name_ends_the_job_unstampable_as_the_job_opens_it(
    lamp_arm: Path, recording: RecordingService, opened: list[Path], tmp_path: Path
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    bundle = lamp_arm / CAD_BUNDLE
    odd = bundle / "odd\\name.bin"
    odd.write_bytes(b"a member the packet's manifest lists\n")
    seal_check(bundle, version_manifest_sha256=sha(manifest_of(lamp_arm).read_bytes()))
    pending = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    assert pending.status is EnvelopeStatus.pending, "a listed member isn't checked before the start"
    before = len(opened)

    ended = run_job(started(recording), tmp_path)

    assert ended.status is JobStatus.failed
    assert "evidence.input_unstampable" in [found["code"] for found in ended.result["findings"]]
    name = ascii(odd.relative_to(lamp_arm).as_posix())
    assert [found for found in ended.result["findings"] if name in found["message"]]
    assert "payload" not in ended.result, "no credit"
    assert "evidence_sha256" not in json.dumps(ended.result), "no digest"
    assert odd.resolve() not in opened[before:], "refused before it is opened"


@pytest.mark.usefixtures("job_threshold")
def test_a_payload_named_manifest_json_is_first_opened_by_the_job_and_not_credited_from_the_preflight(
    lamp_arm: Path,
    recording: RecordingService,
    seen_through_the_opener: dict[str, list[bytes]],
    tmp_path: Path,
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    bundle = lamp_arm / CAD_BUNDLE
    nested = bundle / "details/manifest.json"
    nested.parent.mkdir()
    nested.write_text('{"note": "a payload, not a bundle manifest"}\n', encoding="utf-8")
    manifest = bundle / "manifest.json"
    listing = json.loads(manifest.read_text(encoding="utf-8"))
    listing["files"]["details/manifest.json"] = sha(
        nested.read_bytes()
    )  # the conftest seal lists no manifest.json
    manifest.write_text(json.dumps(listing, indent=1, sort_keys=True), encoding="utf-8")
    assessed_sync(lamp_arm)  # sealed as it stands: the packet is credited
    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    start = started(recording)
    changed = b'{"note": "changed after the start"}\n'
    nested.write_bytes(changed)
    fresh = sync_call(lamp_arm)
    assert fresh.status is EnvelopeStatus.error, "the change leaves the packet stale"

    ended = run_job(start, tmp_path)

    assert seen_through_the_opener[str(nested.resolve())] == [changed], "the job opens the payload itself"
    assert ended.stamped[(None, f"{CAD_BUNDLE}/details/manifest.json")] == sha(changed)
    assert ended.result["status"] == "error"
    assert ended.result["findings"][: len(fresh.findings)] == wire(fresh)["findings"]
    assert "evidence_sha256" not in json.dumps(ended.result), "the preflight's bytes are never credited"


# --- the job's reads ----------------------------------------------------------------------------------------------


@pytest.mark.usefixtures("job_threshold")
def test_after_a_completed_record_write_the_same_record_gives_the_same_payload_on_both_paths(
    lamp_arm: Path, recording: RecordingService, tmp_path: Path
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    product = (lamp_arm / documents.PRODUCT.path).read_text(encoding="utf-8")
    save_document_text(lamp_arm, documents.PRODUCT, product + "# noted after the seal\n")
    assert (lamp_arm / TXN_GENERATION).is_file(), "the write left its generation"
    sync = assessed_sync(lamp_arm)

    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    ended = run_job(started(recording), tmp_path)

    assert ended.status is JobStatus.succeeded, ended.result.get("findings")
    assert ended.payload == sync
    assert (None, TXN_GENERATION) in ended.stamped


@pytest.mark.usefixtures("job_threshold")
def test_a_carried_manifest_replaced_after_the_start_does_not_change_the_jobs_digest(
    lamp_arm: Path, recording: RecordingService, opened: list[Path], tmp_path: Path
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    manifest = lamp_arm / CAD_BUNDLE / "manifest.json"
    first = manifest.read_bytes()
    before = assessed_sync(lamp_arm)
    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    start = started(recording)
    # another valid manifest, bound to the same version and listing the same files, that no citation names
    seal_check(
        lamp_arm / CAD_BUNDLE, version_manifest_sha256=sha(manifest_of(lamp_arm).read_bytes()), note="x"
    )
    assert manifest.read_bytes() != first
    assert assessed_sync(lamp_arm) != before, "the replacement changes the digest of a fresh assessment"
    opens = len(opened)

    ended = run_job(start, tmp_path)

    assert ended.payload == before, "the job assesses the manifest the start read"
    assert ended.stamped[(None, f"{CAD_BUNDLE}/manifest.json")] == sha(first)
    assert manifest.resolve() not in opened[opens:], "the job never opens a manifest the start read"


@pytest.mark.usefixtures("job_threshold")
def test_a_record_write_during_the_jobs_record_read_ends_the_job_read_inconsistent_with_no_credit(
    lamp_arm: Path, recording: RecordingService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording))
    start = started(recording)
    product = (lamp_arm / documents.PRODUCT.path).resolve()
    text = product.read_text(encoding="utf-8")
    real = ToolReport.open_reserved
    wrote: list[Path] = []

    def open_reserved(self: ToolReport, path: Any, **keywords: Any) -> InputHandle:
        handle = real(self, path, **keywords)
        if Path(path).resolve() == product and not wrote:  # once the first pass has opened the product
            write = threading.Thread(  # a writer of its own, outside the job's context
                target=save_document_text,
                args=(lamp_arm, documents.PRODUCT, text + "# written during the job\n"),
            )
            write.start()
            write.join()
            wrote.append(product)
        return handle

    monkeypatch.setattr(ToolReport, "open_reserved", open_reserved)

    ended = run_job(start, tmp_path)

    assert wrote, "the write landed during the job's read"
    assert ended.status is JobStatus.failed
    assert "record.read_inconsistent" in [found["code"] for found in ended.result["findings"]]
    assert "payload" not in ended.result, "no credit from a mixture of two record states"
    assert "evidence_sha256" not in json.dumps(ended.result)


def test_a_packaged_load_outside_every_declared_root_is_refused_though_a_declared_file_shares_its_name_and_bytes(
    tmp_path: Path,
) -> None:
    first, second, outside = tmp_path / "A", tmp_path / "B", tmp_path / "outside"
    for folder in (first, second, outside):
        folder.mkdir()
    table = b"classes: []\n"
    (second / "table.yaml").write_bytes(table)
    (outside / "table.yaml").write_bytes(table)
    context = CallContext(
        project_root=None,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        package_roots=(first.resolve(), second.resolve()),
    )
    report = ToolReport(context)
    report.pre_read_input(NamedRoot.package, "table.yaml", data=table)  # the start declared B's table

    with pytest.raises(InputNotReserved) as refused, evidence_job._declared_packaged(report):  # noqa: SLF001
        note_packaged(outside / "table.yaml", table)

    assert refused.value.path == "table.yaml", "the basename names the file in the diagnostic only"


def test_a_version_over_the_threshold_whose_record_does_not_read_is_an_error_with_the_record_s_findings(
    lamp_arm: Path, recording: RecordingService
) -> None:
    """The job path reads the record before it starts anything; a record that doesn't read ends the call as an
    ``error`` that names the record's own findings and sends the user to ``record.validate``."""
    sealed(lamp_arm)
    broken = lamp_arm / "design" / "manufacturing" / "evidence.yaml"
    broken.write_text("evidence: [unclosed\n", encoding="utf-8")

    result = call(lamp_arm, ASSESS, JOB_ARGUMENTS, Port(recording), limits=OVER)

    assert result.status is EnvelopeStatus.error
    assert codes(result) == ["record.unreadable"]
    assert [(step.tool, step.arguments, step.needs_user) for step in result.next_actions] == [
        ("record.validate", {}, False)
    ]
    assert recording.starts == []


def _listed_bytes(folder: Path) -> int:
    """The bytes of the files the manifest in `folder` lists, from the disk, each file once."""
    listed = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["files"]
    return sum((folder / name).stat().st_size for name in listed)


def test_the_estimate_of_a_sealed_version_counts_its_carried_packets_and_the_bytes_its_manifests_list(
    lamp_arm: Path,
) -> None:
    sealed(lamp_arm)
    plain = _listed_bytes(lamp_arm / ".benchhand/sealed/versions/v1")
    assert evidence_job.estimate(lamp_arm, "v1") == evidence_job.Estimate(0, plain)
    packet_with_a_ledger_entry(lamp_arm)
    bundle = _listed_bytes(lamp_arm / CAD_BUNDLE)
    carried = _listed_bytes(lamp_arm / ".benchhand/sealed/versions/v1")

    assert evidence_job.estimate(lamp_arm, "v1") == evidence_job.Estimate(1, carried + bundle)
    over_on_packets = evidence_job.JobThresholds(packets=0)  # no bundle manifest is read for the bytes
    assert evidence_job.estimate(lamp_arm, "v1", over_on_packets) == evidence_job.Estimate(1, carried)


def test_the_estimate_of_a_version_that_was_never_sealed_is_none(lamp_arm: Path) -> None:
    sealed(lamp_arm)

    assert evidence_job.estimate(lamp_arm, "v9") is None
