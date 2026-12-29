# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``version.parts`` tool through the shipped registry, wiring and spec 011's chain (spec 003, FR-050 to FR-053;
beads bhn-mol-9jv.4 and bhn-90es; task-review T4). A parts call reads a version sealed through ``assemble_bundle``
and ``publish_bundle`` (``storage.test_parts``). The ``version.seal`` tool's cases went with the tool (design-v8.7
§14, M5.7b); the seal service's own cases stay in ``storage.test_seal``."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.jobs import JobService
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
from benchhand_core.tools import version_parts
from middleware.test_audit_step import entries_in
from middleware.test_policy_step import ShippedFlowStandIn
from recheck_support import FLAGS_FILE
from referencing import Registry
from referencing.jsonschema import DRAFT202012
from storage.test_parts import PROTOTYPE_PROJECT, seal_version
from storage.test_version_verify_tool import _RunInputs, write_product

PARTS = "version.parts"
CONTRACTS = files("benchhand_contracts")
OUTPUTS = {
    name: json.loads((CONTRACTS / f"tools/{name}.output.schema.json").read_text(encoding="utf-8"))
    for name in (PARTS,)
}
"""The bundled output (envelope) schema of each tool: the contract every result it sends meets."""
OUTPUT_REGISTRY = Registry().with_resources(
    [(schema["$id"], DRAFT202012.create_resource(schema)) for schema in OUTPUTS.values()]
)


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


def versions(root: Path) -> list[str]:
    folder = root / ".benchhand/sealed/versions"
    return sorted(p.name for p in folder.iterdir() if p.is_dir()) if folder.exists() else []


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
