# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``version.verify`` tool through the shipped registry, wiring and chain (spec 003, FR-009 to FR-011;
ADR-0026, cut 7; bead bhn-dl6r7). Every bundle is sealed through `assemble_bundle` and `publish_bundle`, and the
product record is the contract's first valid example."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Envelope,
    JobServicePort,
    NoJobService,
    OneShotSession,
    ProjectSession,
    Surface,
    build_chain,
)
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.storage.bundles import assemble_bundle, bundles_naming, publish_bundle
from benchhand_core.storage.labels import write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from pydantic_core import to_json
from recheck_support import FLAGS_FILE

from storage.test_version_verify import BUILD_DIGEST, CHECK, STEP, V1, V2, seal_check, seal_version

CONTRACTS = files("benchhand_contracts")
CHANGED_ACTION = "Restore the bundle from a copy or a Git checkout."


@dataclass(frozen=True)
class _RunInputs:
    """A run's inputs as the shipped wiring sees them, with no configuration file."""

    project_root: Path | None
    config_files: tuple[ConfigRead, ...] = ()
    yaml_max_bytes: int | None = None
    session: ProjectSession = field(default_factory=lambda: OneShotSession(None))
    jobs: JobServicePort = field(default_factory=NoJobService)
    home: Path | None = None
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


def call(
    root: Path | None, arguments: dict[str, Any] | None = None, state_dir: Path | None = None
) -> Envelope:
    """``version.verify`` through the shipped registry, wiring and chain; with no project, `state_dir` takes the
    audit log, so no call writes the runner's user state."""
    _registry, chain = build_chain(
        _RunInputs(root), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=()
    )
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
        state_dir=state_dir,
    )
    return chain.call("version.verify", json.dumps(arguments or {}).encode(), context)


def write_product(layout: ProjectLayout, storage: dict[str, str] | None = None) -> None:
    """design/product.yaml from the contract's first valid example, with the storage choice `storage`."""
    text = (CONTRACTS / "examples/record/product.examples.json").read_text()
    product: dict[str, Any] = json.loads(text)["cases"][0]["valid"][0]
    product.pop("storage", None)
    if storage is not None:
        product["storage"] = storage
    (layout.design / "product.yaml").write_text(yaml.safe_dump(product, sort_keys=False), encoding="utf-8")


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    root = tmp_path / "project"
    (root / "design").mkdir(parents=True)
    found = ProjectLayout(root.resolve())
    write_product(found)
    return found


@pytest.fixture
def store(layout: ProjectLayout) -> FilesystemObjectStore:
    return FilesystemObjectStore(layout, bundles_naming(layout))


def record_files(layout: ProjectLayout) -> dict[Path, bytes]:
    """Every file of the project with its bytes, but the chain's own audit log."""
    logs = layout.root / ".benchhand/logs"
    return {
        path: path.read_bytes()
        for path in layout.root.rglob("*")
        if path.is_file() and logs not in path.parents
    }


def payload(shown: Envelope) -> Any:
    return shown.model_dump(mode="json")["payload"]


def changed(bundle: str, key: str) -> dict[str, str]:
    return {
        "code": "version.file_changed",
        "severity": "error",
        "path": f"{bundle}/{key}",
        "message": f"{key} changed after it was sealed.",
        "action": CHANGED_ACTION,
        "subject": bundle,
    }


# --- the contract: the arguments, and the payload of each bundle's path and verdict plus the findings ----------


def test_the_registry_carries_version_verify_with_its_arguments_and_its_payload() -> None:
    registry = json.loads((CONTRACTS / "tools/registry.json").read_text())
    [entry] = [tool for tool in registry["tools"] if tool["descriptor"]["name"] == "version.verify"]
    base = "https://benchhand.dev/contracts/version/verify.schema.json"
    arguments = json.loads((CONTRACTS / "tools/version.verify.input.schema.json").read_text())

    assert {key: value for key, value in entry["descriptor"].items() if key != "description"} == {
        "name": "version.verify",
        "title": "Verify a version",
        "access": "read",
        "stage_gate_class": "none",
        "execution_mode": "sync",
        "phase": 3,
        "v8_layout": True,
        "annotations": {"read_only": True, "destructive": False, "idempotent": True, "open_world": False},
    }
    assert (entry["input"]["id"], entry["payload"]["id"]) == (base, f"{base}#/$defs/VersionVerifyPayload")
    assert (arguments["required"] if "required" in arguments else [], list(arguments["properties"])) == (
        [],
        ["version", "recompose"],
    )


@pytest.mark.parametrize(
    ("arguments", "refused"),
    [
        ({}, None),
        ({"version": "v3"}, None),
        ({"version": "0.1.0"}, None),
        ({"version": "../v1"}, "/version"),
        ({"pn": "LMP-0001"}, ""),
    ],
)
def test_the_arguments_are_an_optional_version_label_and_nothing_else(
    layout: ProjectLayout, arguments: dict[str, Any], refused: str | None
) -> None:
    shown = call(layout.root, arguments)

    if refused is None:
        assert [finding.code for finding in shown.findings] == ["version.not_sealed"]
    else:
        assert shown.payload is None
        assert [(f.code, f.argument.pointer if f.argument else None) for f in shown.findings] == [
            ("chain.validation.argument_invalid", refused)
        ]


def test_the_payload_gives_each_bundle_its_path_and_verdict_and_the_findings(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    first = seal_version(layout, store, "v1")
    seal_check(layout, store, "v1")
    (first / "build/metrics.json").write_bytes(b"{}")

    shown = call(layout.root, {"version": "v1"})

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert payload(shown) == {
        "bundles": [{"path": V1, "verdict": "fail"}, {"path": CHECK, "verdict": "pass"}],
        "findings": [changed(V1, "build/metrics.json")],
    }
    assert shown.model_dump(mode="json", exclude_none=True)["findings"] == [changed(V1, "build/metrics.json")]


def test_the_stamp_names_every_file_the_verification_read_with_its_digest(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal_version(layout, store)
    seal_check(layout, store)
    claim = next(layout.sealed(BundleKind.versions).glob("v1.*.claim.json"))
    read = [
        layout.design / "product.yaml",
        claim,
        *(path for path in folder.rglob("*") if path.is_file()),
        layout.root / CHECK / "manifest.json",
        layout.root / CHECK / "result.json",
    ]

    shown = call(layout.root)

    assert shown.verdict is Verdict.pass_
    assert shown.model_dump(mode="json", exclude_none=True)["provenance"]["inputs"] == sorted(
        (
            {
                "path": path.relative_to(layout.root).as_posix(),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
            for path in read
        ),
        key=lambda stamped: stamped["path"],
    )


def test_without_a_version_only_the_latest_sealed_version_is_verified(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    (seal_version(layout, store, "v1") / "build/metrics.json").write_bytes(b"{}")
    seal_version(layout, store, "v2")

    shown = call(layout.root)

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.pass_)
    assert payload(shown) == {"bundles": [{"path": V2, "verdict": "pass"}], "findings": []}


def test_a_version_published_without_its_claim_fails_the_call(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, claim=False)

    shown = call(layout.root, {"version": "v1"})

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert payload(shown)["bundles"] == [{"path": V1, "verdict": "pass"}]
    assert [(f.code, f.subject, f.path) for f in shown.findings] == [("version.seal_incomplete", "v1", V1)]


def test_a_check_bundle_linked_to_another_intact_one_fails(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    check = seal_check(layout, store)
    twin = check.parent / "twin"
    twin.symlink_to(check.name, target_is_directory=True)
    linked = f"{CHECK.rsplit('/', 1)[0]}/twin"

    shown = call(layout.root, {"version": "v1"})

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert payload(shown)["bundles"] == [
        {"path": V1, "verdict": "pass"},
        {"path": CHECK, "verdict": "pass"},
        {"path": linked, "verdict": "fail"},
    ]
    assert [(f.code, f.subject) for f in shown.findings] == [("version.symlink", linked)]


def stamped(shown: Envelope) -> dict[str, str]:
    """The stamp's inputs, by project-relative path, with their digests."""
    inputs = shown.model_dump(mode="json", exclude_none=True)["provenance"]["inputs"]
    return {item["path"]: item["sha256"] for item in inputs}


def test_the_stamp_names_a_malformed_check_manifest_by_the_bytes_read(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    check = seal_check(layout, store)
    garbage = b"{ not a manifest"
    (check / "manifest.json").write_bytes(garbage)

    shown = call(layout.root, {"version": "v1"})

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert [(f.code, f.path) for f in shown.findings] == [("version.file_changed", f"{CHECK}/manifest.json")]
    assert stamped(shown)[f"{CHECK}/manifest.json"] == hashlib.sha256(garbage).hexdigest()


VERSION_MANIFEST = ".benchhand/sealed/versions/v1/manifest.json"


def test_a_check_manifest_over_the_cap_is_never_read_past_it_and_is_left_unstamped(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0026: a large file copied over a check's manifest fails the bundle without being read to its end."""
    from benchhand_core.storage import verify

    seal_version(layout, store)
    check = seal_check(layout, store)
    cap = (
        len((check / "manifest.json").read_bytes()) + 64
    )  # every real manifest fits; the copied file doesn't
    monkeypatch.setattr(
        verify, "MANIFEST_CAP", max(cap, len((layout.root / VERSION_MANIFEST).read_bytes()) + 64)
    )
    (check / "manifest.json").write_bytes(b"x" * 1_000_000)

    shown = call(layout.root, {"version": "v1"})

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert [(f.code, f.path) for f in shown.findings] == [("version.file_changed", f"{CHECK}/manifest.json")]
    assert f"{CHECK}/manifest.json" not in stamped(shown)


def test_the_stamp_names_an_invalid_product_record_by_the_bytes_read(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    broken = b"storage: [unclosed\n"
    (layout.design / "product.yaml").write_bytes(broken)

    shown = call(layout.root)

    assert shown.status is EnvelopeStatus.error
    assert stamped(shown) == {"design/product.yaml": hashlib.sha256(broken).hexdigest()}


def test_a_product_record_that_is_a_link_inside_the_project_is_stamped_as_its_target(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    record = layout.design / "product.yaml"
    (layout.design / "product.real.yaml").write_bytes(record.read_bytes())
    record.unlink()
    record.symlink_to("product.real.yaml")

    shown = call(layout.root)

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.pass_)
    assert shown.findings == []
    assert stamped(shown)["design/product.real.yaml"] == hashlib.sha256(record.read_bytes()).hexdigest()
    assert "design/product.yaml" not in stamped(shown)


def test_a_check_folder_that_is_a_link_to_itself_is_one_symlink_finding_and_the_rest_is_verified(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    loop = layout.root / CHECK.rsplit("/", 1)[0] / "loop"
    loop.parent.mkdir(parents=True)
    loop.symlink_to("loop", target_is_directory=True)
    where = f"{CHECK.rsplit('/', 1)[0]}/loop"

    shown = call(layout.root, {"version": "v1"})

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert payload(shown)["bundles"] == [{"path": V1, "verdict": "pass"}, {"path": where, "verdict": "fail"}]
    assert [(f.code, f.subject) for f in shown.findings] == [("version.symlink", where)]


# --- the core service behind the chain ----------------------------------------------------------------------


def test_an_untouched_version_passes_with_no_finding(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    seal_check(layout, store)

    shown = call(layout.root, {"version": "v1"})

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.pass_)
    assert payload(shown) == {
        "bundles": [{"path": V1, "verdict": "pass"}, {"path": CHECK, "verdict": "pass"}],
        "findings": [],
    }
    assert shown.findings == []


def test_only_the_named_version_is_verified(layout: ProjectLayout, store: FilesystemObjectStore) -> None:
    seal_version(layout, store, "v1")
    (seal_version(layout, store, "v2") / "build/metrics.json").write_bytes(b"{}")

    shown = call(layout.root, {"version": "v1"})

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.pass_)
    assert payload(shown)["bundles"] == [{"path": V1, "verdict": "pass"}]


def test_an_absent_binary_is_not_assessed_never_a_pass(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    (seal_version(layout, store) / "build/arm.step").unlink()

    shown = call(layout.root)

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.not_assessed)
    assert payload(shown)["bundles"] == [{"path": V1, "verdict": "not_assessed"}]
    assert [(f.code, f.path) for f in shown.findings] == [("version.bytes_absent", f"{V1}/build/arm.step")]


def test_the_storage_choice_of_the_product_record_decides_a_missing_binary(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    write_product(layout, {"sealed_binaries": "git"})
    (seal_version(layout, store) / "build/arm.step").unlink()

    shown = call(layout.root)

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert payload(shown)["bundles"] == [{"path": V1, "verdict": "fail"}]
    assert [(f.code, f.path) for f in shown.findings] == [("version.file_missing", f"{V1}/build/arm.step")]


def test_a_changed_check_bundle_fails_and_the_version_bundle_still_passes(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    (seal_check(layout, store) / "result.json").write_bytes(b'{"ok": false}\n')

    shown = call(layout.root, {"version": "v1"})

    assert shown.verdict is Verdict.fail
    assert payload(shown) == {
        "bundles": [{"path": V1, "verdict": "pass"}, {"path": CHECK, "verdict": "fail"}],
        "findings": [changed(CHECK, "result.json")],
    }


def _seal_many(layout: ProjectLayout, store: FilesystemObjectStore, count: int) -> Path:
    """`v1` with `count` record files and one binary, published with its claim."""
    source = layout.root.parent / "step-source"
    source.write_bytes(STEP)
    staged = assemble_bundle(
        layout,
        store,
        path=V1,
        kind=BundleKind.versions,
        files={f"record/parts/p{index:03}.yaml": f"pn: P{index:03}\n".encode() for index in range(count)},
        binaries={"build/arm.step": store.put(source)},
        fields={"version": "v1", "build_digest": BUILD_DIGEST},
    )
    folder = publish_bundle(layout, staged)
    write_label_claim(layout, "v1")
    return folder


def test_a_fail_over_the_bound_keeps_its_verdict_and_names_its_findings_by_code_with_counts_and_paths(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    """bhn-s8kp4: 300 missing record files and an absent binary are far more findings than the 20,000-byte bound
    holds, so the chain sends its fallback; its one finding still says why the version failed."""
    folder = _seal_many(layout, store, 300)
    shutil.rmtree(folder / "record/parts")
    (folder / "build/arm.step").unlink()

    shown = call(layout.root, {"version": "v1"})

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert len(to_json(shown.to_wire())) <= RESULT_BOUND_BYTES
    assert shown.payload is None
    over = [f for f in shown.findings if f.code == "chain.result.over_bound"]
    assert [(f.severity.value, f.message) for f in over] == [
        (
            "error",
            "The result is too large to send. The part left out holds 300 errors, 0 warnings and 1 information "
            "finding. The whole result is saved. By code: version.file_missing 300 "
            f"({V1}/record/parts/p000.yaml, {V1}/record/parts/p001.yaml, {V1}/record/parts/p002.yaml and 297 more); "
            f"version.bytes_absent 1 ({V1}/build/arm.step).",
        )
    ]


def test_a_label_collision_fails_the_call_though_every_bundle_passes(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    write_label_claim(layout, "v1")
    other = {"version": "v1", "manifest_sha256": "c" * 64, "build_digest": "b" * 64}
    (layout.sealed(BundleKind.versions) / f"v1.{'c' * 12}.claim.json").write_text(
        json.dumps(other), encoding="utf-8"
    )

    shown = call(layout.root, {"version": "v1"})

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert payload(shown)["bundles"] == [{"path": V1, "verdict": "pass"}]
    assert [(f.code, f.path) for f in shown.findings] == [
        ("version.label_collision", f"{V1}.5a012cbbc861.claim.json")
    ]


@pytest.mark.parametrize(("arguments", "subject"), [({}, "versions"), ({"version": "v3"}, "v3")])
def test_a_version_that_is_not_sealed_is_an_error_with_no_payload(
    layout: ProjectLayout, store: FilesystemObjectStore, arguments: dict[str, Any], subject: str
) -> None:
    if arguments:
        seal_version(layout, store)

    shown = call(layout.root, arguments)

    assert shown.status is EnvelopeStatus.error
    assert [(f.code, f.subject) for f in shown.findings] == [("version.not_sealed", subject)]
    assert shown.payload is None and shown.verdict is None


def test_a_product_record_that_cannot_be_read_is_an_error_and_nothing_is_verified(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    (layout.design / "product.yaml").unlink()

    shown = call(layout.root)

    assert shown.status is EnvelopeStatus.error
    assert [(f.code, f.path) for f in shown.findings] == [("record.missing", "design/product.yaml")]
    assert shown.payload is None and shown.verdict is None


def test_a_call_with_no_project_is_an_error(tmp_path: Path) -> None:
    state = tmp_path / "state"

    shown = call(None, state_dir=state)

    assert shown.status is EnvelopeStatus.error
    assert [f.code for f in shown.findings] == ["flow.migration.no_project"]
    assert shown.payload is None
    assert any(path.is_file() for path in state.rglob("*"))  # the audit went to the given state folder


def test_verify_changes_nothing(layout: ProjectLayout, store: FilesystemObjectStore) -> None:
    folder = seal_version(layout, store)
    (folder / "build/metrics.json").write_bytes(b"{}")
    before = record_files(layout)

    shown = call(layout.root)

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert record_files(layout) == before
    assert layout.object_file(hashlib.sha256(STEP).hexdigest()).read_bytes() == STEP
