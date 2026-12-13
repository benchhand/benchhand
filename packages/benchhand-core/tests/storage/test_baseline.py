# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Baselines and the presence check (spec 003, FR-021, FR-024, FR-037; quickstart scenarios 3 and 6), read from
versions sealed through `assemble_bundle` and `publish_bundle` and a product record from the contract's first valid
example."""

from __future__ import annotations

import hashlib
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core.storage.baseline import (
    BaselineRefusedError,
    check_freeze_precondition,
    check_presence,
    frozen_marker,
    resolve_baseline,
)
from benchhand_core.storage.bundles import assemble_bundle, bundles_naming, publish_bundle
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.staging import BuildWriter, latest_staged_build

STEP = b"ISO-10303-21;\n"
BUILD_A = "a" * 64
BUILD_B = "b" * 64
SEALED = ".benchhand/sealed/versions"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_product(layout: ProjectLayout, *, frozen: dict[str, str] | None = None, lfs: bool = False) -> None:
    """design/product.yaml from the contract's first valid example, with `flow.frozen` and the storage choice."""
    text = (files("benchhand_contracts") / "examples/record/product.examples.json").read_text()
    product: dict[str, Any] = json.loads(text)["cases"][0]["valid"][0]
    product.pop("storage", None)
    if lfs:
        product["storage"] = {"sealed_binaries": "lfs"}
    product["flow"].pop("frozen", None)
    if frozen is not None:
        product["flow"]["frozen"] = frozen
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


def seal_version(
    layout: ProjectLayout, store: FilesystemObjectStore, label: str, build_digest: str = BUILD_A
) -> str:
    """Publish `label` with one binary `build/part.step`; returns the version digest (the sha256 of its manifest)."""
    source = layout.root.parent / f"source-{label}"
    source.write_bytes(STEP + label.encode())
    staged = assemble_bundle(
        layout,
        store,
        path=f"{SEALED}/{label}",
        kind=BundleKind.versions,
        files={"record/product.yaml": b"id: lamp\n"},
        binaries={"build/part.step": store.put(source)},
        fields={"version": label, "build_digest": build_digest},
    )
    folder = publish_bundle(layout, staged)
    return sha((folder / "manifest.json").read_bytes())


def stage_build(layout: ProjectLayout, job_id: str = "job-1") -> None:
    """A completed staged build, as the build writer leaves it; the test asserts the staging reader finds it."""
    writer = BuildWriter.start(layout, job_id)
    writer.write_output("metrics/report.json", b"{}\n")
    writer.complete(snapshot(layout.root))
    found = latest_staged_build(layout)
    assert found is not None
    assert found.job_id == job_id


def test_a_product_record_whose_frozen_names_v2_gives_the_baseline_v2(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, "v1")
    digest = seal_version(layout, store, "v2", BUILD_B)
    write_product(layout, frozen={"version": "v2", "manifest_sha256": digest, "decision": "DR-001"})

    resolution = resolve_baseline(layout)

    assert frozen_marker(layout) == ("v2", digest)
    assert resolution.findings == ()
    assert resolution.baseline is not None
    assert (resolution.baseline.version, resolution.baseline.path, resolution.baseline.manifest_sha256) == (
        "v2",
        ".benchhand/sealed/versions/v2",
        digest,
    )


def test_with_no_frozen_the_comparison_gives_no_freeze_and_no_baseline_even_with_sealed_versions(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, "v1")
    stage_build(layout)

    resolution = resolve_baseline(layout)

    assert frozen_marker(layout) is None
    assert resolution.baseline is None
    [finding] = resolution.findings
    assert (finding.code, finding.severity.value, finding.subject) == ("version.no_freeze", "info", "freeze")


def test_since_version_compares_with_the_sealed_version_it_names(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    first = seal_version(layout, store, "v1")
    seal_version(layout, store, "v2", BUILD_B)
    write_product(layout, frozen={"version": "v2", "manifest_sha256": "9" * 64, "decision": "DR-001"})

    resolution = resolve_baseline(layout, "v1")

    assert resolution.findings == ()
    assert resolution.baseline is not None
    assert (resolution.baseline.version, resolution.baseline.manifest_sha256) == ("v1", first)


def test_since_version_refuses_a_label_that_is_not_sealed_even_when_a_staged_build_stands(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, "v1")
    stage_build(layout)

    with pytest.raises(BaselineRefusedError) as refused:
        resolve_baseline(layout, "v2")

    [finding] = refused.value.findings
    assert (finding.code, finding.subject) == ("version.not_sealed", "v2")


def test_a_freeze_whose_digest_is_not_the_sealed_manifests_is_refused_not_compared(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    digest = seal_version(layout, store, "v1")
    write_product(layout, frozen={"version": "v1", "manifest_sha256": "9" * 64, "decision": "DR-001"})

    with pytest.raises(BaselineRefusedError) as refused:
        resolve_baseline(layout)

    [finding] = refused.value.findings
    assert finding.code == "version.file_changed"
    assert finding.path == ".benchhand/sealed/versions/v1/manifest.json"
    assert digest in finding.message


def rewrite_manifest(layout: ProjectLayout, label: str, **changes: object) -> None:
    manifest = layout.sealed_version(label) / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    manifest.write_text(json.dumps({**data, **changes}), encoding="utf-8")


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "checks", "path": ".benchhand/sealed/checks/v2/LMP-0001"},
        {"kind": "checks"},
        {"kind": "versions", "path": ".benchhand/sealed/versions/v1"},
    ],
    ids=["a check bundle", "a check kind", "another version's path"],
)
def test_a_bundle_placed_as_a_version_is_refused_as_a_baseline(
    layout: ProjectLayout, store: FilesystemObjectStore, changes: dict[str, str]
) -> None:
    seal_version(layout, store, "v2")
    rewrite_manifest(layout, "v2", **changes)

    with pytest.raises(BaselineRefusedError) as refused:
        resolve_baseline(layout, "v2")

    [finding] = refused.value.findings
    assert (finding.code, finding.path) == (
        "version.file_changed",
        ".benchhand/sealed/versions/v2/manifest.json",
    )


def test_a_product_record_that_cannot_be_read_refuses_instead_of_giving_no_freeze(
    layout: ProjectLayout,
) -> None:
    (layout.design / "product.yaml").write_text("flow: [unclosed\n", encoding="utf-8")

    with pytest.raises(BaselineRefusedError) as refused:
        resolve_baseline(layout)

    assert [finding.code for finding in refused.value.findings] == ["record.unreadable"]


def test_the_presence_check_names_the_binary_that_is_absent(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, "v1")
    seal_version(layout, store, "v2", BUILD_B)
    assert check_presence(layout, "v2") == ()
    (layout.sealed_version("v2") / "build/part.step").unlink()

    [finding] = check_presence(layout, "v2")

    assert (finding.code, finding.severity.value, finding.subject) == ("objects.absent", "error", "v2")
    assert finding.path == ".benchhand/sealed/versions/v2/build/part.step"
    assert ".benchhand/sealed/versions/v2/build/part.step" in finding.message
    assert check_presence(layout, "v1") == ()


def test_a_binary_held_only_as_an_lfs_pointer_is_absent_under_the_recorded_lfs_choice(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    write_product(layout, lfs=True)
    seal_version(layout, store, "v1")
    binary = layout.sealed_version("v1") / "build/part.step"
    object_sha = sha(STEP + b"v1")
    binary.unlink()
    binary.write_text(f"version https://git-lfs.github.com/spec/v1\noid sha256:{object_sha}\nsize 18\n")

    [finding] = check_presence(layout, "v1")

    assert (finding.code, finding.path) == ("objects.absent", ".benchhand/sealed/versions/v1/build/part.step")


def test_the_freeze_precondition_refuses_a_version_with_an_absent_binary(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, "v1")
    assert check_freeze_precondition(layout, "v1") == ()
    (layout.sealed_version("v1") / "build/part.step").unlink()

    [finding] = check_freeze_precondition(layout, "v1")

    assert finding.code == "objects.absent"
    assert finding.path == ".benchhand/sealed/versions/v1/build/part.step"


def test_the_freeze_precondition_refuses_a_version_that_is_not_sealed(layout: ProjectLayout) -> None:
    [finding] = check_freeze_precondition(layout, "v3")

    assert (finding.code, finding.subject) == ("version.not_sealed", "v3")


def test_the_freeze_precondition_refuses_a_collided_label(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, "v1")
    seal_version(layout, store, "v4", BUILD_A)
    assert check_freeze_precondition(layout, "v1") == ()
    other = {"version": "v4", "manifest_sha256": "c" * 64, "build_digest": BUILD_B}
    claim = layout.sealed(BundleKind.versions) / f"v4.{'c' * 12}.claim.json"
    claim.write_text(json.dumps(other), encoding="utf-8")

    [finding] = check_freeze_precondition(layout, "v1")

    assert (finding.code, finding.subject) == ("version.label_collision", "v4")
    assert "c" * 64 in finding.message
    assert BUILD_B in finding.message


def test_a_pointer_to_another_oid_refuses_the_freeze_as_file_changed_under_lfs(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    write_product(layout, lfs=True)
    seal_version(layout, store, "v1")
    binary = layout.sealed_version("v1") / "build/part.step"
    binary.unlink()
    binary.write_text(f"version https://git-lfs.github.com/spec/v1\noid sha256:{'0' * 64}\nsize 18\n")

    [finding] = check_freeze_precondition(layout, "v1")

    assert (finding.code, finding.path) == (
        "version.file_changed",
        ".benchhand/sealed/versions/v1/build/part.step",
    )


def test_a_changed_binary_refuses_the_freeze_with_the_verification_finding(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, "v1")
    binary = layout.sealed_version("v1") / "build/part.step"
    binary.unlink()
    binary.write_bytes(b"other bytes")

    [finding] = check_freeze_precondition(layout, "v1")

    assert (finding.code, finding.path) == (
        "version.file_changed",
        ".benchhand/sealed/versions/v1/build/part.step",
    )


def test_an_unlisted_file_and_a_link_each_refuse_the_freeze(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, "v1")
    folder = layout.sealed_version("v1")
    (folder / "stray.txt").write_text("x", encoding="utf-8")
    (folder / "link").symlink_to("stray.txt")

    findings = check_freeze_precondition(layout, "v1")

    assert sorted((finding.code, finding.path) for finding in findings) == [
        ("version.file_unlisted", ".benchhand/sealed/versions/v1/stray.txt"),
        ("version.symlink", ".benchhand/sealed/versions/v1/link"),
    ]


def test_a_manifest_that_does_not_read_refuses_the_freeze_and_the_presence_check(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, "v1")
    (layout.sealed_version("v1") / "manifest.json").write_text("{", encoding="utf-8")

    [finding] = check_freeze_precondition(layout, "v1")

    assert (finding.code, finding.path) == (
        "version.file_changed",
        ".benchhand/sealed/versions/v1/manifest.json",
    )
    with pytest.raises(BaselineRefusedError):
        check_presence(layout, "v1")
