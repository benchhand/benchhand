# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`version.verify`, the on-demand re-hash of sealed bundles (spec 003, FR-009 to FR-011; ADR-0026, cut 7). Every
bundle is sealed through `assemble_bundle` and `publish_bundle`; the prototype case copies the real `hw/versions/v1`
of the cad-recheck fixture project."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_core.storage.bundles import assemble_bundle, bundles_naming, publish_bundle
from benchhand_core.storage.labels import write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.version_verify import verify_versions

PROTOTYPE_PROJECT = Path(__file__).parents[4] / "reference/skills/cad-recheck/tests/fixtures/verify-project"
STEP = b"ISO-10303-21;\n"
BUILD_DIGEST = "6" * 64
V1 = ".benchhand/sealed/versions/v1"
V2 = ".benchhand/sealed/versions/v2"
CHECK = ".benchhand/sealed/checks/v1/lamp"


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    root = tmp_path / "project"
    (root / "design").mkdir(parents=True)
    return ProjectLayout(root.resolve())


@pytest.fixture
def store(layout: ProjectLayout) -> FilesystemObjectStore:
    return FilesystemObjectStore(layout, bundles_naming(layout))


def seal_version(layout: ProjectLayout, store: FilesystemObjectStore, label: str = "v1") -> Path:
    source = layout.root.parent / "step-source"
    source.write_bytes(STEP)
    staged = assemble_bundle(
        layout,
        store,
        path=f".benchhand/sealed/versions/{label}",
        kind=BundleKind.versions,
        files={"record/product.yaml": b"id: lamp\n", "build/metrics.json": b'{"mass_g": 12}\n'},
        binaries={"build/arm.step": store.put(source)},
        fields={"version": label, "build_digest": BUILD_DIGEST},
    )
    return publish_bundle(layout, staged)


def seal_check(layout: ProjectLayout, store: FilesystemObjectStore, label: str = "v1") -> Path:
    staged = assemble_bundle(
        layout,
        store,
        path=f".benchhand/sealed/checks/{label}/lamp",
        kind=BundleKind.checks,
        files={"result.json": b'{"ok": true}\n'},
    )
    return publish_bundle(layout, staged)


def found(layout: ProjectLayout, **kwargs: object) -> list[tuple[str, str, str | None]]:
    return [(f.code, f.severity.value, f.path) for f in verify_versions(layout, **kwargs)]  # type: ignore[arg-type]


def test_an_untouched_version_and_its_check_verify_with_no_finding(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    seal_check(layout, store)

    assert found(layout) == []
    assert found(layout, version="v1") == []


def test_a_sealed_file_changed_in_place_is_named_as_changed(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal_version(layout, store)
    (folder / "build/metrics.json").write_bytes(b'{"mass_g": 13}\n')

    assert found(layout, version="v1") == [("version.file_changed", "error", f"{V1}/build/metrics.json")]
    assert found(layout) == [("version.file_changed", "error", f"{V1}/build/metrics.json")]


def test_a_missing_sealed_file_is_named_as_missing(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal_version(layout, store)
    (folder / "record/product.yaml").unlink()

    assert found(layout) == [("version.file_missing", "error", f"{V1}/record/product.yaml")]


def test_a_changed_check_bundle_of_the_version_is_found(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    check = seal_check(layout, store)
    (check / "result.json").write_bytes(b'{"ok": false}\n')

    assert found(layout, version="v1") == [("version.file_changed", "error", f"{CHECK}/result.json")]


def test_a_changed_binary_is_found_and_an_absent_one_is_not_a_pass(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal_version(layout, store)
    link = folder / "build/arm.step"
    object_file = layout.object_file(hashlib.sha256(STEP).hexdigest())
    link.unlink()
    assert found(layout) == [("version.bytes_absent", "info", f"{V1}/build/arm.step")]

    link.write_bytes(b"rotten")
    assert found(layout, sealed_binaries=SealedBinaries.git) == [
        ("version.file_changed", "error", f"{V1}/build/arm.step")
    ]
    assert object_file.read_bytes() == STEP


def test_every_version_is_verified_when_none_is_named_and_only_the_named_one_otherwise(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    first = seal_version(layout, store, "v1")
    second = seal_version(layout, store, "v2")
    (first / "build/metrics.json").write_bytes(b"{}")
    (second / "build/metrics.json").write_bytes(b"{}")

    assert found(layout) == [
        ("version.file_changed", "error", f"{V1}/build/metrics.json"),
        ("version.file_changed", "error", f"{V2}/build/metrics.json"),
    ]
    assert found(layout, version="v2") == [("version.file_changed", "error", f"{V2}/build/metrics.json")]


def test_a_claimed_label_whose_folder_is_gone_is_missing_not_verified(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal_version(layout, store)
    write_label_claim(layout, "v1")
    shutil.rmtree(folder)

    assert found(layout, version="v1") == [
        ("version.label_collision", "error", f"{V1}.5a012cbbc861.claim.json"),
        ("version.file_missing", "error", f"{V1}/manifest.json"),
    ]


def test_a_collided_label_is_reported_with_its_bundle_findings(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    write_label_claim(layout, "v1")
    other = {"version": "v1", "manifest_sha256": "c" * 64, "build_digest": "b" * 64}
    (layout.sealed(BundleKind.versions) / f"v1.{'c' * 12}.claim.json").write_text(
        json.dumps(other), encoding="utf-8"
    )

    assert found(layout, version="v1") == [
        ("version.label_collision", "error", f"{V1}.5a012cbbc861.claim.json")
    ]


def test_a_version_that_is_not_sealed_is_refused_never_passed(layout: ProjectLayout) -> None:
    assert [(f.code, f.subject) for f in verify_versions(layout)] == [("version.not_sealed", "versions")]
    assert [(f.code, f.subject) for f in verify_versions(layout, version="v3")] == [
        ("version.not_sealed", "v3")
    ]


def test_a_version_named_with_a_path_is_not_sealed(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)

    assert [(f.code, f.subject) for f in verify_versions(layout, version="../v1")] == [
        ("version.not_sealed", "../v1")
    ]


def test_a_prototype_version_verifies_with_the_flag_on_and_changed_bytes_are_found(tmp_path: Path) -> None:
    root = tmp_path / "project"
    shutil.copytree(PROTOTYPE_PROJECT / "hw", root / "hw")
    layout = ProjectLayout(root.resolve(), legacy_record=True)
    assert found(layout, version="v1") == []

    manifest = json.loads((root / "hw/versions/v1/manifest.json").read_bytes())
    key = sorted(manifest["files"])[0]
    (root / "hw/versions/v1" / key).write_bytes(b"rotten")

    assert found(layout, version="v1") == [("version.file_changed", "error", f"hw/versions/v1/{key}")]
    assert [f.code for f in verify_versions(ProjectLayout(root.resolve()), version="v1")] == [
        "version.not_sealed"
    ]
