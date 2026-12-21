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

import hashlib
import json
import subprocess
import sys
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
)
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.storage.bundles import bundles_naming
from benchhand_core.storage.labels import write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.tools import version_parts, version_seal
from job_support import EMPTY_RESULT, wait_until
from middleware.test_audit_step import entries_in
from middleware.test_policy_step import STAND_IN_CODE, ShippedFlowStandIn
from recheck_support import FLAGS_FILE
from referencing import Registry
from referencing.jsonschema import DRAFT202012
from storage.test_parts import seal_version
from storage.test_seal import PART, _build, _product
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


def call(
    root: Path,
    tool: str,
    raw: bytes = b"{}",
    *,
    jobs: JobServicePort | None = None,
    stage: Stage = Stage.layout,
) -> Envelope:
    """`tool` through the shipped registry, wiring and chain, at `stage` of the shipped flow, with `jobs` as the
    run's job service (none when None)."""
    inputs = _RunInputs(root, jobs=jobs or NoJobService())
    slots = ChainSlots(stage_check=ShippedFlowStandIn(stage))
    _registry, chain = build_chain(
        inputs, defined_flags=defined_flags(FLAGS_FILE), enabled_flags=(), slots=slots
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


def test_the_seal_stamp_lists_every_file_the_seal_read_with_the_sha256_of_its_bytes(
    project: ProjectLayout,
) -> None:
    read = read_by_the_seal(project)

    shown = call(project.root, SEAL)

    wire = shown.to_wire()
    assert shown.status is EnvelopeStatus.ok
    assert stamped_inputs(wire) == read
    assert sorted(read) == [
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
