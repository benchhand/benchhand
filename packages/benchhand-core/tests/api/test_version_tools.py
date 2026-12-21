# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``version.seal`` and ``version.parts`` tools through the shipped registry, wiring and spec 011's chain (spec
003, FR-050 to FR-053, FR-060; beads bhn-mol-9jv.4 and bhn-90es; task-review T4).

Each call runs ``build_chain`` over the shipped wiring with a stage check that follows the shipped flow, so a seal
passes the policy step at stage ``layout`` and is refused at ``concept``. A seal's project is outside git, with a
product, a part record and a datasheet, and a staged build written by the staged-build writer (``storage.test_seal``).
A parts call reads a version sealed through ``assemble_bundle`` and ``publish_bundle`` (``storage.test_parts``). The
job tests run the real ``JobService``."""

from __future__ import annotations

import errno
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.jobs import Delivered, JobService, JobSpec, JobStart, Started, job_result
from benchhand_core.middleware import (
    CallContext,
    ChainSlots,
    Envelope,
    JobServicePort,
    NoJobService,
    Surface,
    build_chain,
    containment,
)
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.storage import bundles, recovery
from benchhand_core.storage import seal as seal_module
from benchhand_core.storage.bundles import bundles_naming
from benchhand_core.storage.ignores import render_gitattributes
from benchhand_core.storage.labels import write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.strict_read import Indeterminate
from benchhand_core.tools import version_parts, version_seal
from benchhand_core.tools.thread_work import ThreadWork
from job_support import EMPTY_RESULT, wait_until
from middleware.test_audit_step import entries_in
from middleware.test_policy_step import STAND_IN_CODE, ShippedFlowStandIn
from recheck_support import FLAGS_FILE
from referencing import Registry
from referencing.jsonschema import DRAFT202012
from storage.test_parts import PROTOTYPE_PROJECT, seal_version
from storage.test_seal import PART, _build, _check, _product
from storage.test_version_verify_tool import _RunInputs, write_product

from api.chain_jobs import completion_entry, start_job

SEAL = "version.seal"
PARTS = "version.parts"
CONTRACTS = files("benchhand_contracts")
OUTPUTS = {
    name: json.loads((CONTRACTS / f"tools/{name}.output.schema.json").read_text(encoding="utf-8"))
    for name in (SEAL, PARTS)
}
"""The bundled output (envelope) schema of each tool: the contract every result it sends meets."""
OUTPUT_REGISTRY = Registry().with_resources(
    [(schema["$id"], DRAFT202012.create_resource(schema)) for schema in OUTPUTS.values()]
)
OVER_A_MIB = json.dumps({"idempotency_key": "k" * (1 << 20)}).encode()
KEY = "seal:2026-12-20:01"
_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")


@dataclass
class Port:
    """The job port of a run over a real job service."""

    service: JobService

    def run[T](self, operation: Callable[[JobService], T], /) -> T:
        return operation(self.service)


def call(  # noqa: PLR0913 - the call, then the run's job service, stage and flags by keyword
    root: Path,
    tool: str,
    raw: bytes = b"{}",
    *,
    jobs: JobServicePort | None = None,
    stage: Stage = Stage.layout,
    flags: tuple[str, ...] = (),
) -> Envelope:
    """`tool` through the shipped registry, wiring and chain, at `stage` of the shipped flow, with `jobs` as the
    run's job service (none when None) and `flags` the flags the edge turned on."""
    inputs = _RunInputs(root, jobs=jobs or NoJobService())
    slots = ChainSlots(stage_check=ShippedFlowStandIn(stage))
    _registry, chain = build_chain(
        inputs, defined_flags=defined_flags(FLAGS_FILE), enabled_flags=flags, slots=slots
    )
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    return chain.call(tool, raw, context)


def conforms(tool: str, wire: dict[str, Any]) -> None:
    assert violations(OUTPUTS[tool]["$id"], wire, registry=OUTPUT_REGISTRY) == []


def stamp(wire: dict[str, Any]) -> dict[str, Any]:
    """The result's provenance stamp, which every result of these tools carries."""
    stamped = wire.get("provenance")
    assert stamped is not None, wire
    return stamped


def stamped_inputs(wire: dict[str, Any]) -> dict[str, str]:
    return {item["path"]: item["sha256"] for item in stamp(wire)["inputs"]}


def assert_no_provider_and_no_arguments(wire: dict[str, Any]) -> None:
    """A refused call's stamp: no provider and no arguments digest."""
    stamped = stamp(wire)
    assert stamped["providers"] == []
    assert "arguments_sha256" not in stamped


def audit(root: Path) -> list[dict[str, Any]]:
    folder = root / AUDIT_PATH
    return entries_in(folder) if folder.exists() else []


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tree(folder: Path) -> dict[str, bytes | None]:
    """Every entry below `folder` but the chain's logs: a file's bytes, None for a folder."""
    logs = folder / ".benchhand/logs"
    return {
        path.relative_to(folder).as_posix(): (path.read_bytes() if path.is_file() else None)
        for path in sorted(folder.rglob("*"))
        if path != logs and logs not in path.parents
    }


def versions(root: Path) -> list[str]:
    folder = root / ".benchhand/sealed/versions"
    return sorted(p.name for p in folder.iterdir() if p.is_dir()) if folder.exists() else []


@pytest.fixture(autouse=True)
def _plain_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def project(tmp_path: Path) -> ProjectLayout:
    """A project outside git with a product record, a part record and a datasheet, and one completed staged build."""
    root = tmp_path / "project"
    (root / "design/parts/LMP-0001").mkdir(parents=True)
    (root / "design/product.yaml").write_bytes(_product())
    (root / "design/parts/LMP-0001/part.yaml").write_bytes(PART)
    (root / "design/sources").mkdir()
    (root / "design/sources/datasheet.pdf").write_bytes(b"%PDF-1.4 a datasheet\n")
    layout = ProjectLayout(root.resolve())
    _build(layout)
    return layout


@pytest.fixture
def seal_runs(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Each run of the seal service by the tool body."""
    runs: list[object] = []
    real = version_seal.seal

    def counted(*args: Any, **kwargs: Any) -> Any:
        runs.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(version_seal, "seal", counted)
    return runs


@pytest.fixture
def over_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every seal's estimate is over 30 s: a second per byte."""
    monkeypatch.setattr(version_seal, "SECONDS_PER_BYTE", 1.0)


@pytest.fixture
def service(project: ProjectLayout) -> Iterator[JobService]:
    with JobService(project.root, grace_seconds=0.5) as running:
        yield running


def ended(service: JobService, job_id: str) -> dict[str, Any]:
    """The finalised result of the job `job_id`, once it ends."""

    def done() -> bool:
        service.reap()
        return service.status(job_id).status not in (JobStatus.queued, JobStatus.running)

    assert wait_until(done, 60)
    delivered = job_result(service, job_id)
    assert isinstance(delivered, Delivered), delivered
    return delivered.payload.result


def read_by_the_seal(layout: ProjectLayout) -> dict[str, str]:
    """Every file a seal of the project's one staged build reads, with the sha256 of its bytes: each record file,
    each output of the build and its build.json. Taken before the seal, whose cleanup removes the build."""
    root = layout.root
    build = layout.staged_build("job-1")
    found = [path for path in (root / "design").rglob("*") if path.is_file()]
    found += [path for path in (build / "build").rglob("*") if path.is_file()]
    found.append(build / "build.json")
    return {path.relative_to(root).as_posix(): sha(path.read_bytes()) for path in found}


# --- version.seal -------------------------------------------------------------------------------------------------


def test_the_registry_holds_version_seal_as_a_keyed_sync_or_job_write_tool_of_class_seal(
    project: ProjectLayout,
) -> None:
    registry, _chain = build_chain(
        _RunInputs(project.root), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=()
    )

    descriptor = registry.view(Surface.mcp)[SEAL].model_dump(mode="json", exclude_none=True)

    assert {
        key: descriptor[key] for key in ("access", "stage_gate_class", "execution_mode", "idempotency_key")
    } == {
        "access": "write",
        "stage_gate_class": "seal",
        "execution_mode": "sync-or-job",
        "idempotency_key": "idempotency_key",
    }
    assert descriptor["annotations"] == {
        "read_only": False,
        "destructive": False,
        "idempotent": False,
        "open_world": False,
    }


def test_a_stage_refusal_of_the_seal_leaves_sealed_and_staging_byte_identical_and_the_body_never_runs(
    project: ProjectLayout, seal_runs: list[object]
) -> None:
    before = tree(project.root)

    shown = call(project.root, SEAL, stage=Stage.concept)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.refused
    assert [finding["code"] for finding in wire["findings"]] == [STAND_IN_CODE]
    assert seal_runs == []
    assert tree(project.root) == before
    assert stamp(wire)["providers"] == []
    conforms(SEAL, wire)


@pytest.mark.xfail(
    strict=True,
    reason="needs-011: the chain's provenance step still stamps the arguments digest of a call the policy refused",
)
def test_a_stage_refused_seal_has_a_stamp_with_no_arguments_digest(project: ProjectLayout) -> None:
    shown = call(project.root, SEAL, stage=Stage.concept)

    assert_no_provider_and_no_arguments(shown.to_wire())


def test_seal_arguments_over_one_mib_are_refused_before_validation_with_no_change_on_disk(
    project: ProjectLayout, seal_runs: list[object]
) -> None:
    before = tree(project.root)

    shown = call(project.root, SEAL, OVER_A_MIB)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.error
    assert "chain.validation.arguments_too_large" in [finding["code"] for finding in wire["findings"]]
    assert seal_runs == []
    assert tree(project.root) == before
    assert_no_provider_and_no_arguments(wire)


def test_a_seal_off_the_main_line_is_refused_with_a_next_action(project: ProjectLayout) -> None:
    (project.design / "product.yaml").write_bytes(_product({"main_line": "trunk"}))
    subprocess.run(["git", "-C", str(project.root), "init", "-q", "-b", "feature"], check=True)
    subprocess.run(
        ["git", "-C", str(project.root), *_IDENTITY, "commit", "-q", "--allow-empty", "-m", "x"], check=True
    )
    _build(project, "job-2", minute=1)

    shown = call(project.root, SEAL)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.refused
    assert wire["findings"][0]["code"] == "version.not_main_line"
    assert wire["reason"] == wire["findings"][0]["message"]
    assert [action["tool"] for action in wire["next_actions"]] == [SEAL]
    assert wire["next_actions"][0]["reason"]
    assert "payload" not in wire
    assert stamp(wire)["providers"] == []
    conforms(SEAL, wire)


def test_a_seal_after_a_record_change_is_an_error_with_the_record_changed_finding_first(
    project: ProjectLayout,
) -> None:
    (project.design / "parts/LMP-0001/part.yaml").write_bytes(b"pn: LMP-0001\nmake_buy: buy\n")

    shown = call(project.root, SEAL)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.error
    assert (wire["findings"][0]["code"], wire["findings"][0]["subject"]) == (
        "version.record_changed",
        "design/",
    )
    assert wire["findings"][0]["action"]
    assert "payload" not in wire
    assert stamp(wire)["providers"] == []
    assert versions(project.root) == []
    conforms(SEAL, wire)


def test_a_seal_under_the_threshold_answers_in_the_call_with_its_payload(project: ProjectLayout) -> None:
    shown = call(project.root, SEAL)  # the run has no job service, so a job start would be refused

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.ok
    assert (wire["payload"]["version"], wire["payload"]["path"]) == ("v1", ".benchhand/sealed/versions/v1")
    manifest = project.root / ".benchhand/sealed/versions/v1/manifest.json"
    assert wire["payload"]["manifest_sha256"] == sha(manifest.read_bytes())
    assert wire["payload"]["staging_removed"] == ["job-1"]
    assert versions(project.root) == ["v1"]
    conforms(SEAL, wire)


def _older_manifest_only_build(layout: ProjectLayout) -> bytes:
    """A completed staged build `job-0`, older than `job-1`, that holds only its `build.json`: job-1's, renamed and
    moved a minute earlier, as the writer emits it plus a trailing newline, so the sha256 of its raw bytes isn't the
    sha256 of its canonical form."""
    document = json.loads((layout.staged_build("job-1") / "build.json").read_bytes())
    document |= {"job_id": "job-0", "completed_at": "2026-11-28T08:59:00Z"}
    raw = canonical_json(document) + b"\n"
    layout.staged_build("job-0").mkdir()
    (layout.staged_build("job-0") / "build.json").write_bytes(raw)
    return raw


def test_an_unkeyed_seal_of_a_build_json_linked_outside_the_project_is_refused_by_name(
    project: ProjectLayout, tmp_path: Path, seal_runs: list[object]
) -> None:
    """FR-063: the estimate the tool makes before the seal meets the link, and leaves the decision to the seal, which
    names the path; the call isn't a `chain.tool.failed`."""
    link = project.staged_build("job-1") / "build.json"
    outside = tmp_path / "outside.json"
    link.rename(outside)
    link.symlink_to(outside)

    shown = call(project.root, SEAL)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.error
    assert [(f["code"], f["path"]) for f in wire["findings"]] == [
        ("storage.path_refused", ".benchhand/staging/job-1/build.json")
    ]
    assert len(seal_runs) == 1
    assert "payload" not in wire
    assert versions(project.root) == []
    conforms(SEAL, wire)


def test_a_reporting_reopen_that_fails_after_a_failed_intent_lookup_keeps_the_recovery_refusal(
    project: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-051, FR-052: staging turns unreadable after recovery read job-1's `build.json`, so its intent lookup fails
    and so does the reopen that reports the `build.json`. The call keeps recovery's `version.seal_incomplete`, which
    names the intent, and goes out unstamped; the report's own fault is never the outcome."""
    intent = project.seal_intent("job-1")
    faulted: list[Path] = []
    real_read, real_open = recovery.read_strict, containment._open_for_read

    def read(path: Path, cap: int) -> bytes:
        if path == intent:
            faulted.append(path)
            raise Indeterminate(path, PermissionError(errno.EACCES, "Permission denied"))
        return real_read(path, cap)

    def reopen(path: Path) -> int:
        if faulted and path.name == "build.json":
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return real_open(path)

    monkeypatch.setattr(recovery, "read_strict", read)
    monkeypatch.setattr(containment, "_open_for_read", reopen)

    shown = call(project.root, SEAL)

    wire = shown.to_wire()
    assert faulted
    assert shown.status is EnvelopeStatus.error
    assert [(f["code"], f.get("path")) for f in wire["findings"]] == [
        ("version.seal_incomplete", intent.relative_to(project.root).as_posix()),
        ("chain.provenance.not_stamped", None),
    ]
    assert "provenance" not in wire
    assert versions(project.root) == []
    conforms(SEAL, wire)


def test_the_seal_stamp_lists_every_file_the_seal_read_with_the_sha256_of_its_bytes(
    project: ProjectLayout,
) -> None:
    """FR-051: each file once per bytes read. The older build's `build.json` is named by its raw bytes, and of the
    managed files the stale `.gitignore` by the bytes compared before step 12 restored it."""
    stale = b"# an older managed file\n"
    (project.machine / ".gitignore").write_bytes(stale)
    (project.machine / ".gitattributes").write_bytes(render_gitattributes(None))
    read = read_by_the_seal(project)
    read[".benchhand/staging/job-0/build.json"] = sha(_older_manifest_only_build(project))
    read[".benchhand/.gitignore"] = sha(stale)
    read[".benchhand/.gitattributes"] = sha(render_gitattributes(None))

    shown = call(project.root, SEAL)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.ok
    assert (wire["payload"]["staging_removed"], wire["payload"]["managed_files_restored"]) == (
        ["job-0", "job-1"],
        [".benchhand/.gitignore"],
    )
    assert sorted((item["path"], item["sha256"]) for item in stamp(wire)["inputs"]) == sorted(read.items())
    assert sorted(read) == [
        ".benchhand/.gitattributes",
        ".benchhand/.gitignore",
        ".benchhand/staging/job-0/build.json",
        ".benchhand/staging/job-1/build.json",
        ".benchhand/staging/job-1/build/metrics/report.json",
        ".benchhand/staging/job-1/build/parts/LMP-0001.stl",
        "design/parts/LMP-0001/part.yaml",
        "design/product.yaml",
        "design/sources/datasheet.pdf",
    ]
    assert stamp(wire)["providers"] == []


@pytest.mark.usefixtures("over_threshold")
def test_a_seal_over_the_threshold_returns_pending_and_its_job_result_is_finalised_once_and_conforms(
    project: ProjectLayout, service: JobService
) -> None:
    read = read_by_the_seal(project)

    pending = call(project.root, SEAL, jobs=Port(service))

    started = pending.to_wire()
    assert pending.status is EnvelopeStatus.pending
    assert pending.job is not None
    assert pending.job.kind == "version/seal"
    assert stamp(started)["providers"] == []
    build_json = ".benchhand/staging/job-1/build.json"
    assert stamped_inputs(started) == {build_json: read[build_json]}  # the estimate's read that chose the job
    result = ended(service, pending.job.job_id)
    assert result["status"] == "ok"
    assert result["payload"]["version"] == "v1"
    assert stamped_inputs(result) == read
    assert stamp(result)["providers"] == []
    assert stamp(result)["tool"] == SEAL
    conforms(SEAL, result)
    completion = completion_entry(service, pending.job.job_id)  # exactly one: the job was finalised once
    assert completion["status"] == "ok"
    assert versions(project.root) == ["v1"]


def test_the_same_seal_key_replays_its_job_and_seals_once(
    project: ProjectLayout, service: JobService
) -> None:
    keyed = json.dumps({"idempotency_key": KEY}).encode()
    first = call(project.root, SEAL, keyed, jobs=Port(service))
    assert first.job is not None
    result = ended(service, first.job.job_id)
    _build(project, "job-2", minute=1)  # a new build, which a second seal would seal as v2

    again = call(project.root, SEAL, keyed, jobs=Port(service))

    assert again.status is EnvelopeStatus.pending
    assert again.job is not None
    assert (again.job.job_id, again.job.idempotency_key) == (first.job.job_id, KEY)
    assert ended(service, again.job.job_id) == result
    assert versions(project.root) == ["v1"]
    assert stamp(again.to_wire())["providers"] == []


def test_a_seal_key_another_job_holds_with_other_inputs_is_refused(
    project: ProjectLayout, service: JobService
) -> None:
    other = JobStart(
        "jobs.start",
        {"kind": "kernel/build", "arguments": {}, "idempotency_key": KEY},
        JobSpec("kernel/build", [sys.executable, "-c", "pass"]),
        finaliser=EMPTY_RESULT,
    )
    assert isinstance(start_job(service, other), Started)

    shown = call(project.root, SEAL, json.dumps({"idempotency_key": KEY}).encode(), jobs=Port(service))

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.refused
    assert wire["findings"][0]["code"] == "jobs.key_conflict"
    assert wire["next_actions"]
    assert versions(project.root) == []
    assert stamp(wire)["providers"] == []
    conforms(SEAL, wire)


def test_a_cancel_after_the_seal_published_keeps_its_result_and_a_retry_with_the_key_seals_nothing_more(
    project: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    published, stopping = threading.Event(), threading.Event()
    claim, terminate = seal_module.write_label_claim, ThreadWork.terminate

    def claimed(*args: Any, **kwargs: Any) -> Any:
        """Step 10, held until the job service has decided the cancel and asks the work to stop."""
        published.set()
        assert stopping.wait(60)
        return claim(*args, **kwargs)

    def stopped(work: ThreadWork, grace_seconds: float) -> int:
        stopping.set()
        return terminate(work, grace_seconds)

    monkeypatch.setattr(seal_module, "write_label_claim", claimed)
    monkeypatch.setattr(ThreadWork, "terminate", stopped)
    keyed = json.dumps({"idempotency_key": KEY}).encode()
    with JobService(project.root, grace_seconds=60) as service:
        first = call(project.root, SEAL, keyed, jobs=Port(service))
        assert first.job is not None
        assert published.wait(60)  # the version stands: the seal is past its commit point

        cancelled = service.cancel(first.job.job_id)
        _build(project, "job-2", minute=1)  # a new build, which a fresh seal would seal as v2
        again = call(project.root, SEAL, keyed, jobs=Port(service))

        assert again.job is not None
        assert (cancelled.status, again.job.job_id) == (JobStatus.succeeded, first.job.job_id)
        delivered = job_result(service, first.job.job_id)
        assert isinstance(delivered, Delivered)
        assert (delivered.payload.result["status"], delivered.payload.result["payload"]["version"]) == (
            "ok",
            "v1",
        )
    assert versions(project.root) == ["v1"]


@pytest.mark.usefixtures("over_threshold")
def test_a_seal_job_s_success_keeps_the_seal_s_warnings_and_infos(
    project: ProjectLayout, service: JobService, monkeypatch: pytest.MonkeyPatch
) -> None:
    synced = bundles.sync_folder

    def unsynced_versions(folder: Path) -> None:
        if folder == project.sealed_root / "versions":
            raise OSError(errno.EIO, "Input/output error")
        synced(folder)

    monkeypatch.setattr(bundles, "sync_folder", unsynced_versions)

    pending = call(project.root, SEAL, jobs=Port(service))

    assert pending.job is not None
    result = ended(service, pending.job.job_id)
    assert result["status"] == "ok"
    assert [(f["code"], f["severity"]) for f in result["findings"]] == [
        ("storage.durability_unconfirmed", "warning"),
        ("ignores.restored", "info"),
        ("ignores.restored", "info"),
    ]
    assert result["payload"]["version"] == "v1"
    conforms(SEAL, result)


def test_a_keyed_seal_with_no_job_service_is_refused_with_a_retry_that_keeps_its_key(
    project: ProjectLayout,
) -> None:
    shown = call(project.root, SEAL, json.dumps({"idempotency_key": KEY}).encode())

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.refused
    assert wire["findings"][0]["code"] == "version.job_unavailable"
    assert [(action["tool"], action["arguments"]) for action in wire["next_actions"]] == [
        (SEAL, {"idempotency_key": KEY})
    ]
    assert versions(project.root) == []
    conforms(SEAL, wire)


def test_the_seal_stamp_names_the_staged_manifest_and_files_of_each_check_it_carries(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "design/parts/LMP-0001").mkdir(parents=True)
    (root / "design/product.yaml").write_bytes(_product())
    (root / "design/parts/LMP-0001/part.yaml").write_bytes(PART)
    layout = ProjectLayout(root.resolve())
    digest = _build(layout, result=False)
    staged = _check(layout, digest, "LMP-0001")
    results = layout.staged_build("job-1") / "results/checks/LMP-0001"
    check = {
        f".benchhand/staging/job-1/results.taken/checks/LMP-0001/{path.name}": sha(path.read_bytes())
        for path in results.iterdir()
    }

    shown = call(layout.root, SEAL)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.ok
    assert [(entry["subject"], entry["staged_manifest_sha256"]) for entry in wire["payload"]["carried"]] == [
        ("LMP-0001", staged)
    ]
    assert sorted(check) == [
        ".benchhand/staging/job-1/results.taken/checks/LMP-0001/manifest.json",
        ".benchhand/staging/job-1/results.taken/checks/LMP-0001/result.json",
    ]
    stamped = stamped_inputs(wire)
    assert {path: stamped.get(path) for path in check} == check
    assert stamped["design/product.yaml"] == sha(_product())  # the one input the check recorded


def _one_staged_check(tmp_path: Path) -> tuple[ProjectLayout, str, str]:
    """A project with one completed staged build and one check result its writer staged for LMP-0001: the layout,
    the build digest and the sha256 of the check's staged manifest."""
    root = tmp_path / "project"
    (root / "design/parts/LMP-0001").mkdir(parents=True)
    (root / "design/product.yaml").write_bytes(_product())
    (root / "design/parts/LMP-0001/part.yaml").write_bytes(PART)
    layout = ProjectLayout(root.resolve())
    digest = _build(layout, result=False)
    return layout, digest, _check(layout, digest, "LMP-0001")


def _staged_results_row(digest: str, manifest_sha256: str) -> dict[str, Any]:
    """The stamp's entry for the LMP-0001 check's `staged_results` row: the digest is of the RFC 8785 bytes of the
    four columns the seal read, written out by hand."""
    row = (
        f'{{"build_digest":"{digest}","kind":"checks","manifest_sha256":"{manifest_sha256}",'
        '"subject":"LMP-0001"}'
    )
    return {
        "table": "staged_results",
        "key": {"build_digest": digest, "kind": "checks", "subject": "LMP-0001"},
        "sha256": sha(row.encode()),
    }


def test_the_seal_stamp_names_the_staged_results_row_it_trusted_with_the_digest_of_the_row(
    tmp_path: Path,
) -> None:
    layout, digest, staged = _one_staged_check(tmp_path)

    wire = call(layout.root, SEAL).to_wire()

    assert [entry["subject"] for entry in wire["payload"]["carried"]] == ["LMP-0001"]
    assert stamp(wire)["state_rows"] == [_staged_results_row(digest, staged)]
    conforms(SEAL, wire)


def test_the_seal_stamp_names_a_staged_results_row_that_differs_from_the_result_it_left_unverified(
    tmp_path: Path,
) -> None:
    layout, digest, _staged = _one_staged_check(tmp_path)
    connection = sqlite3.connect(layout.state_database)
    with connection:
        connection.execute("UPDATE staged_results SET manifest_sha256 = ?", ("f" * 64,))
    connection.close()

    wire = call(layout.root, SEAL).to_wire()

    assert [entry["reason"] for entry in wire["payload"]["not_carried"]] == ["writer_unverified"]
    assert stamp(wire)["state_rows"] == [_staged_results_row(digest, "f" * 64)]


def test_a_seal_whose_state_database_was_lost_stamps_no_state_row(tmp_path: Path) -> None:
    layout, _digest, _staged = _one_staged_check(tmp_path)
    for name in ("state.sqlite", "state.sqlite-wal", "state.sqlite-shm"):
        (layout.machine / name).unlink(missing_ok=True)

    wire = call(layout.root, SEAL).to_wire()

    assert [entry["reason"] for entry in wire["payload"]["not_carried"]] == ["writer_unverified"]
    assert "state_rows" not in stamp(wire)


def test_a_refused_seal_s_stamp_names_the_product_record_as_its_policy_read_it(
    project: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    product = project.design / "product.yaml"
    before = product.read_bytes()
    recover = seal_module.recover

    def saved_after_the_policy(*args: Any, **kwargs: Any) -> Any:
        """An ordinary save of the product record between the policy's read and the snapshot's."""
        product.write_bytes(before + b"# saved\n")
        return recover(*args, **kwargs)

    monkeypatch.setattr(seal_module, "recover", saved_after_the_policy)

    shown = call(project.root, SEAL)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.error
    assert wire["findings"][0]["code"] == "version.record_changed"
    stamped = {(item["path"], item["sha256"]) for item in stamp(wire)["inputs"]}
    assert {sha256 for path, sha256 in stamped if path == "design/product.yaml"} == {
        sha(before),  # as the policy read it
        sha(product.read_bytes()),  # as the snapshot read it, which refused the seal
    }
    assert versions(project.root) == []


def test_the_seal_audit_log_holds_one_record_for_the_success_and_one_for_each_refusal(
    project: ProjectLayout,
) -> None:
    sealed = call(project.root, SEAL)
    nothing_left = call(project.root, SEAL)
    out_of_stage = call(project.root, SEAL, stage=Stage.concept)

    assert [shown.status for shown in (sealed, nothing_left, out_of_stage)] == [
        EnvelopeStatus.ok,
        EnvelopeStatus.refused,
        EnvelopeStatus.refused,
    ]
    assert nothing_left.findings[0].code == "version.no_staged_build"
    entries = audit(project.root)
    assert [(entry["tool"], entry["status"]) for entry in entries] == [
        (SEAL, "ok"),
        (SEAL, "refused"),
        (SEAL, "refused"),
    ]
    assert [entry["provenance"] for entry in entries] == [
        stamp(shown.to_wire()) for shown in (sealed, nothing_left, out_of_stage)
    ]


# --- version.parts ------------------------------------------------------------------------------------------------


@pytest.fixture
def versioned(tmp_path: Path) -> ProjectLayout:
    """A project with its product record and the version v4, sealed with its claim."""
    root = tmp_path / "project"
    (root / "design").mkdir(parents=True)
    layout = ProjectLayout(root.resolve())
    write_product(layout)
    seal_version(layout, FilesystemObjectStore(layout, bundles_naming(layout)))
    write_label_claim(layout, "v4")
    return layout


@pytest.fixture
def parts_runs(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Each run of the parts service by the tool body."""
    runs: list[object] = []
    real = version_parts.read_version_parts

    def counted(*args: Any, **kwargs: Any) -> Any:
        runs.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(version_parts, "read_version_parts", counted)
    return runs


def test_the_registry_holds_version_parts_as_a_read_only_sync_tool(versioned: ProjectLayout) -> None:
    registry, _chain = build_chain(
        _RunInputs(versioned.root), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=()
    )

    descriptor = registry.view(Surface.mcp)[PARTS].model_dump(mode="json", exclude_none=True)

    assert {key: descriptor[key] for key in ("access", "stage_gate_class", "execution_mode")} == {
        "access": "read",
        "stage_gate_class": "none",
        "execution_mode": "sync",
    }
    assert "idempotency_key" not in descriptor
    assert descriptor["annotations"] == {
        "read_only": True,
        "destructive": False,
        "idempotent": True,
        "open_world": False,
    }


def test_a_parts_call_conforms_and_its_stamp_lists_every_file_read_with_its_sha256(
    versioned: ProjectLayout,
) -> None:
    root = versioned.root
    folder = root / ".benchhand/sealed/versions/v4"
    claim = next(versioned.sealed(BundleKind.versions).glob("v4.*.claim.json"))
    read = [root / "design/product.yaml", claim, *(path for path in folder.rglob("*") if path.is_file())]

    shown = call(root, PARTS)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.ok
    assert wire["payload"]["version"] == "v4"
    assert [part["pn"] for part in wire["payload"]["parts"]] == ["LMP-0001"]
    assert stamped_inputs(wire) == {
        path.relative_to(root).as_posix(): sha(path.read_bytes()) for path in read
    }
    assert stamp(wire)["providers"] == []
    conforms(PARTS, wire)
    [entry] = audit(root)
    assert (entry["tool"], entry["status"], entry["provenance"]) == (PARTS, "ok", stamp(wire))


def test_a_collided_latest_parts_label_is_refused_with_a_next_action(versioned: ProjectLayout) -> None:
    other = {"version": "v4", "manifest_sha256": "c" * 64, "build_digest": "b" * 64}
    (versioned.sealed(BundleKind.versions) / f"v4.{'c' * 12}.claim.json").write_text(json.dumps(other))

    shown = call(versioned.root, PARTS)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.refused
    assert (wire["findings"][0]["code"], wire["findings"][0]["subject"]) == ("version.label_collision", "v4")
    assert wire["reason"]
    assert [action["tool"] for action in wire["next_actions"]] == [PARTS]
    assert "payload" not in wire
    assert stamp(wire)["providers"] == []
    conforms(PARTS, wire)


def test_an_unknown_pn_is_an_error_with_its_parts_finding_first(versioned: ProjectLayout) -> None:
    shown = call(versioned.root, PARTS, json.dumps({"pn": "LMP-0009"}).encode())

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.error
    assert (wire["findings"][0]["code"], wire["findings"][0]["subject"]) == ("version.part_unknown", "v4")
    assert wire["findings"][0]["action"]
    assert "payload" not in wire
    assert stamp(wire)["providers"] == []
    conforms(PARTS, wire)


def test_parts_arguments_over_one_mib_are_refused_before_validation_and_the_body_never_runs(
    versioned: ProjectLayout, parts_runs: list[object]
) -> None:
    raw = json.dumps({"pn": "P" * (1 << 20)}).encode()

    shown = call(versioned.root, PARTS, raw)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.error
    assert "chain.validation.arguments_too_large" in [finding["code"] for finding in wire["findings"]]
    assert parts_runs == []
    assert_no_provider_and_no_arguments(wire)


def test_a_parts_read_that_storage_fails_is_an_error_envelope_never_a_raise(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "design").mkdir(parents=True)
    layout = ProjectLayout(root.resolve())
    write_product(layout)
    (root / ".benchhand/sealed").mkdir(parents=True)
    (root / ".benchhand/sealed/versions").write_text("not a folder")

    shown = call(layout.root, PARTS)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.error
    assert [(f["code"], f["message"]) for f in wire["findings"]] == [
        (
            "version.read_failed",
            "A file of the sealed versions couldn't be read (ENOTDIR), so their parts can't be listed.",
        )
    ]
    assert stamp(wire)["providers"] == []
    conforms(PARTS, wire)


def test_the_parts_audit_log_holds_one_record_for_the_call_and_one_for_each_refusal(
    versioned: ProjectLayout,
) -> None:
    read = call(versioned.root, PARTS)
    unknown = call(versioned.root, PARTS, json.dumps({"pn": "LMP-0009"}).encode())
    invalid = call(versioned.root, PARTS, json.dumps({"version": "../v1"}).encode())

    entries = audit(versioned.root)
    assert [(entry["tool"], entry["status"]) for entry in entries] == [
        (PARTS, "ok"),
        (PARTS, "error"),
        (PARTS, "error"),
    ]
    assert [entry["provenance"] for entry in entries] == [
        stamp(shown.to_wire()) for shown in (read, unknown, invalid)
    ]
    assert_no_provider_and_no_arguments(invalid.to_wire())


def test_a_refused_parts_read_s_stamp_names_the_files_that_established_the_refusal(
    versioned: ProjectLayout,
) -> None:
    root = versioned.root
    claims = versioned.sealed(BundleKind.versions)
    [claim] = claims.glob("v4.*.claim.json")
    manifest = root / ".benchhand/sealed/versions/v4/manifest.json"
    unknown = call(root, PARTS, json.dumps({"pn": "LMP-0009"}).encode())
    other = {"version": "v4", "manifest_sha256": "c" * 64, "build_digest": "b" * 64}
    second = claims / f"v4.{'c' * 12}.claim.json"
    second.write_text(json.dumps(other))

    collided = call(root, PARTS)

    assert (unknown.status, collided.status) == (EnvelopeStatus.error, EnvelopeStatus.refused)
    product = {"design/product.yaml": sha((root / "design/product.yaml").read_bytes())}
    snapshot = root / ".benchhand/sealed/versions/v4/record/product.yaml"  # read to check its record version
    of = {path.relative_to(root).as_posix(): sha(path.read_bytes()) for path in (claim, manifest)}
    read = {snapshot.relative_to(root).as_posix(): sha(snapshot.read_bytes())}
    assert stamped_inputs(unknown.to_wire()) == {**product, **of, **read}
    assert stamped_inputs(collided.to_wire()) == {
        **product,
        **of,
        second.relative_to(root).as_posix(): sha(second.read_bytes()),
    }


def _sealed_at_record_version(
    layout: ProjectLayout, version: int, padding: int = 0, *, text: str | None = None
) -> None:
    """Put v4's sealed product.yaml at `record_version` (past `padding` bytes of YAML comments), or with `text` as
    its whole content, list its new sha256 in the manifest and claim the new manifest, as a seal of a record at
    that version would leave it."""
    folder = layout.root / ".benchhand/sealed/versions/v4"
    product = folder / "record/product.yaml"
    product.write_text(
        text if text is not None else f"id: lamp\nrecord_version: {version}\n" + "# pad\n" * (padding // 6),
        encoding="utf-8",
    )
    manifest = folder / "manifest.json"
    fields = json.loads(manifest.read_text(encoding="utf-8"))
    fields["files"]["record/product.yaml"] = sha(product.read_bytes())
    manifest.write_text(json.dumps(fields, indent=1, sort_keys=True), encoding="utf-8")
    for claim in layout.sealed(BundleKind.versions).glob("v4.*.claim.json"):
        claim.unlink()
    write_label_claim(layout, "v4")


@pytest.mark.parametrize("version", [1, 2])
def test_a_version_sealed_at_a_prototype_record_version_lists_no_parts(
    versioned: ProjectLayout, version: int
) -> None:
    """A host-format seal under .benchhand/sealed/ whose snapshot is the prototype's: refused with no payload."""
    _sealed_at_record_version(versioned, version)

    shown = call(versioned.root, PARTS)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.error
    assert [(f["code"], f["subject"]) for f in wire["findings"]] == [("evidence.prototype_sealed", "v4")]
    assert wire["findings"][0]["path"] == ".benchhand/sealed/versions/v4/record/product.yaml"
    assert "payload" not in wire
    conforms(PARTS, wire)


def _refused_with(versioned: ProjectLayout, code: str) -> None:
    shown = call(versioned.root, PARTS)
    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.error
    assert [f["code"] for f in wire["findings"]] == [code]
    assert wire["findings"][0]["path"] == ".benchhand/sealed/versions/v4/record/product.yaml"
    assert "payload" not in wire
    conforms(PARTS, wire)


def test_a_listed_snapshot_past_the_text_cap_lists_no_parts(versioned: ProjectLayout) -> None:
    """The product matches its manifest but can't be classified: no payload, not an `ok` with no version."""
    _sealed_at_record_version(versioned, 2, padding=5 * 1024 * 1024)

    _refused_with(versioned, "evidence.snapshot_unreadable")


@pytest.mark.parametrize(
    "text", ["id: lamp\n", "id: lamp\nrecord_version: true\n", 'id: lamp\nrecord_version: "3"\n']
)
def test_a_listed_snapshot_with_no_recognised_record_version_lists_no_parts(
    versioned: ProjectLayout, text: str
) -> None:
    """The product matches its manifest and is valid YAML, but names no integer version the reader knows."""
    _sealed_at_record_version(versioned, 0, text=text)

    _refused_with(versioned, "evidence.snapshot_unreadable")


def test_a_listed_snapshot_that_is_missing_lists_no_parts(versioned: ProjectLayout) -> None:
    (versioned.root / ".benchhand/sealed/versions/v4/record/product.yaml").unlink()

    _refused_with(versioned, "evidence.snapshot_unreadable")


def test_a_snapshot_that_leads_outside_the_project_is_refused_unread(
    versioned: ProjectLayout, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_text("record_version: 3\n", encoding="utf-8")
    product = versioned.root / ".benchhand/sealed/versions/v4/record/product.yaml"
    product.unlink()
    product.symlink_to(outside)

    _refused_with(versioned, "storage.path_refused")


def test_a_version_sealed_at_the_current_record_version_still_lists_its_parts(
    versioned: ProjectLayout,
) -> None:
    _sealed_at_record_version(versioned, 3)

    assert call(versioned.root, PARTS).status is EnvelopeStatus.ok


def test_a_snapshot_that_doesnt_match_its_manifest_lists_no_parts(versioned: ProjectLayout) -> None:
    product = versioned.root / ".benchhand/sealed/versions/v4/record/product.yaml"
    product.write_text(product.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")

    shown = call(versioned.root, PARTS)

    assert shown.status is EnvelopeStatus.error
    assert [f["code"] for f in shown.to_wire()["findings"]] == ["version.file_changed"]
    assert "payload" not in shown.to_wire()


def test_a_manifest_that_lists_no_snapshot_still_lists_its_parts(versioned: ProjectLayout) -> None:
    """A snapshot isn't mandatory: a manifest with no `record/` files reads as before."""
    folder = versioned.root / ".benchhand/sealed/versions/v4"
    manifest = folder / "manifest.json"
    fields = json.loads(manifest.read_text(encoding="utf-8"))
    fields["files"] = {key: value for key, value in fields["files"].items() if not key.startswith("record/")}
    manifest.write_text(json.dumps(fields, indent=1, sort_keys=True), encoding="utf-8")
    shutil.rmtree(folder / "record")
    for claim in versioned.sealed(BundleKind.versions).glob("v4.*.claim.json"):
        claim.unlink()
    write_label_claim(versioned, "v4")

    shown = call(versioned.root, PARTS)

    assert shown.status is EnvelopeStatus.ok
    assert shown.to_wire()["payload"]["version"] == "v4"


def test_a_prototype_only_project_reads_nothing_under_hw(tmp_path: Path) -> None:
    """The record-migration flag that read the prototype's sealed history under hw/ is removed (owner, 2026-12-21):
    a project with hw/ and no design/ has no sealed version for version.parts to list."""
    root = tmp_path / "project"
    shutil.copytree(PROTOTYPE_PROJECT / "hw", root / "hw")

    shown = call(root, PARTS, flags=("record-migration",))  # whatever the edge turned on

    assert shown.status is EnvelopeStatus.error
    assert [finding["code"] for finding in shown.to_wire()["findings"]] == ["record.missing"]
