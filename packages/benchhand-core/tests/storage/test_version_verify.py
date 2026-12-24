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
from repo_support import CHECKOUT

PROTOTYPE_PROJECT = CHECKOUT / "reference/skills/cad-recheck/tests/fixtures/verify-project"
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


def seal_version(
    layout: ProjectLayout, store: FilesystemObjectStore, label: str = "v1", *, claim: bool = True
) -> Path:
    """The version `label` published, and with `claim` its label claim written, as a completed seal leaves it."""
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
    folder = publish_bundle(layout, staged)
    if claim:
        write_label_claim(layout, label)
    return folder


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


def write_intent(layout: ProjectLayout, carried: list[dict[str, str]], job: str = "job-1") -> Path:
    intent = layout.seal_intent(job)
    intent.parent.mkdir(parents=True)
    body = {"version": "v1", "manifest_sha256": "a" * 64, "build_digest": BUILD_DIGEST, "carried": carried}
    intent.write_text(json.dumps(body), encoding="utf-8")
    return intent


LISTED = [{"kind": "checks", "subject": "lamp", "staged_manifest_sha256": "8" * 64}]


def test_a_carried_check_the_seal_intent_lists_is_verified_where_it_stands(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    check = seal_check(layout, store)
    write_intent(layout, LISTED)
    assert found(layout) == []

    (check / "result.json").write_bytes(b"{}")
    assert found(layout) == [("version.file_changed", "error", f"{CHECK}/result.json")]


def test_a_carried_check_whose_folder_was_removed_is_reported_never_passed(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    shutil.rmtree(seal_check(layout, store))
    write_intent(layout, LISTED)

    assert found(layout, version="v1") == [("version.file_missing", "error", f"{CHECK}/manifest.json")]
    assert found(layout) == [("version.file_missing", "error", f"{CHECK}/manifest.json")]


def test_a_carried_check_replaced_by_a_file_is_reported_never_passed(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    folder = seal_check(layout, store)
    shutil.rmtree(folder)
    folder.write_bytes(b"not a bundle")
    write_intent(layout, LISTED)

    assert found(layout, version="v1") == [("version.file_missing", "error", f"{CHECK}/manifest.json")]


def test_a_seal_intent_that_cannot_be_read_is_a_finding_never_a_pass(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    seal_check(layout, store)
    write_intent(layout, LISTED).write_text("{not json", encoding="utf-8")

    assert found(layout, version="v1") == [
        ("version.file_changed", "error", ".benchhand/staging/job-1/seal.json")
    ]


def test_a_seal_intent_of_another_label_asks_nothing_of_this_one(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store)
    intent = write_intent(layout, LISTED)
    intent.write_text(intent.read_text(encoding="utf-8").replace('"v1"', '"v2"'), encoding="utf-8")

    assert found(layout, version="v1") == []


def seal_version_listing(
    layout: ProjectLayout, store: FilesystemObjectStore, carried: list[dict[str, str]], *, claim: bool = True
) -> None:
    staged = assemble_bundle(
        layout,
        store,
        path=V1,
        kind=BundleKind.versions,
        files={"record/product.yaml": b"id: lamp\n"},
        fields={"version": "v1", "build_digest": BUILD_DIGEST, "carried": carried},
    )
    publish_bundle(layout, staged)
    if claim:
        write_label_claim(layout, "v1")


def test_a_check_the_version_manifest_lists_is_reported_when_its_folder_is_gone_with_no_seal_intent(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version_listing(
        layout, store, [{"kind": "checks", "subject": "lamp"}, {"kind": "analysis", "subject": "lamp"}]
    )
    seal_check(layout, store)

    assert not list(layout.staging.glob("*/seal.json"))
    assert found(layout, version="v1") == [
        ("version.file_missing", "error", ".benchhand/sealed/analysis/v1/lamp/manifest.json")
    ]


def test_a_check_folder_replaced_by_a_file_is_reported_from_the_version_manifest(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version_listing(layout, store, [{"kind": "checks", "subject": "lamp"}])
    folder = layout.sealed(BundleKind.checks) / "v1/lamp"
    folder.parent.mkdir(parents=True)
    folder.write_bytes(b"not a bundle")

    assert found(layout) == [("version.file_missing", "error", f"{CHECK}/manifest.json")]


def test_a_version_manifest_that_lists_none_asks_nothing_and_a_check_added_later_still_verifies(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version_listing(layout, store, [])
    assert found(layout) == []

    check = seal_check(layout, store)
    (check / "result.json").write_bytes(b"{}")
    assert found(layout) == [("version.file_changed", "error", f"{CHECK}/result.json")]


def rewrite_carried(layout: ProjectLayout, carried: object) -> None:
    manifest = layout.sealed_version("v1") / "manifest.json"
    body = json.loads(manifest.read_text(encoding="utf-8"))
    body["carried"] = carried
    manifest.write_text(json.dumps(body, indent=1), encoding="utf-8")


def test_a_manifest_rewritten_to_drop_a_carried_entry_never_passes(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version_listing(layout, store, [{"kind": "checks", "subject": "lamp"}])
    shutil.rmtree(seal_check(layout, store))
    rewrite_carried(layout, [])

    assert [code for code, _, _ in found(layout, version="v1")] == ["version.label_collision"]


def test_a_list_the_sealed_digest_does_not_vouch_for_is_not_used(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version_listing(layout, store, [{"kind": "checks", "subject": "lamp"}])
    rewrite_carried(layout, [{"kind": "checks", "subject": "lamp"}, {"kind": "analysis", "subject": "ghost"}])

    assert [code for code, _, _ in found(layout, version="v1")] == ["version.label_collision"]


def test_a_list_with_no_claim_or_intent_to_vouch_for_it_is_not_used(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version_listing(layout, store, [{"kind": "checks", "subject": "lamp"}], claim=False)

    assert found(layout, version="v1") == [
        ("version.seal_incomplete", "error", ".benchhand/sealed/versions/v1")
    ]


def test_a_list_the_seal_intent_digest_vouches_for_is_used_without_a_claim_file(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version_listing(layout, store, [{"kind": "checks", "subject": "lamp"}], claim=False)
    digest = hashlib.sha256((layout.sealed_version("v1") / "manifest.json").read_bytes()).hexdigest()
    intent = write_intent(layout, [])
    intent.write_text(intent.read_text(encoding="utf-8").replace("a" * 64, digest), encoding="utf-8")

    assert found(layout, version="v1") == [
        ("version.seal_incomplete", "error", ".benchhand/sealed/versions/v1"),
        ("version.file_missing", "error", f"{CHECK}/manifest.json"),
    ]


@pytest.mark.parametrize(
    "carried",
    [
        [{"kind": "versions", "subject": "lamp"}],
        [{"kind": "checks", "subject": ".."}],
        [{"kind": "checks", "subject": "."}],
        [{"kind": "checks", "subject": "lamp"}] * 2,
    ],
)
def test_a_carried_list_that_breaks_the_published_schema_is_file_changed(
    layout: ProjectLayout, store: FilesystemObjectStore, carried: list[dict[str, str]]
) -> None:
    # The claim is written over the manifest as it stands, so the digest vouches for the bytes with the bad list.
    staged = assemble_bundle(
        layout,
        store,
        path=V1,
        kind=BundleKind.versions,
        files={"record/product.yaml": b"id: lamp\n"},
        fields={"version": "v1", "build_digest": BUILD_DIGEST, "carried": []},
    )
    publish_bundle(layout, staged)
    rewrite_carried(layout, carried)
    write_label_claim(layout, "v1")

    assert found(layout, version="v1") == [("version.file_changed", "error", f"{V1}/manifest.json")]


def test_a_carried_check_folder_linked_to_another_intact_one_fails(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version_listing(layout, store, [{"kind": "checks", "subject": "lamp"}])
    other = seal_check(layout, store)
    shutil.rmtree(other)
    elsewhere = assemble_bundle(
        layout,
        store,
        path=".benchhand/sealed/checks/v1/other",
        kind=BundleKind.checks,
        files={"result.json": b'{"ok": true}\n'},
    )
    linked = publish_bundle(layout, elsewhere)
    other.symlink_to(linked)

    assert found(layout, version="v1") == [("version.symlink", "error", None)]


def seal_legacy_check(root: Path, label: str = "v1", subject: str = "lamp") -> Path:
    folder = root / "hw/checks" / label / subject
    folder.mkdir(parents=True)
    result = b'{"ok": true}\n'
    (folder / "result.json").write_bytes(result)
    manifest = {"files": {"result.json": hashlib.sha256(result).hexdigest()}}
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


def test_a_prototype_check_bundle_is_verified_with_the_flag_on_and_changed_bytes_are_found(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    shutil.copytree(PROTOTYPE_PROJECT / "hw", root / "hw")
    folder = seal_legacy_check(root)
    layout = ProjectLayout(root.resolve(), legacy_record=True)
    assert found(layout, version="v1") == []

    (folder / "result.json").write_bytes(b'{"ok": false}\n')

    assert found(layout, version="v1") == [("version.file_changed", "error", "hw/checks/v1/lamp/result.json")]
    assert found(ProjectLayout(root.resolve()), version="v1") == [("version.not_sealed", "error", None)]


def test_a_prototype_check_bundle_that_resolves_outside_hw_is_refused_not_verified(tmp_path: Path) -> None:
    root = tmp_path / "project"
    shutil.copytree(PROTOTYPE_PROJECT / "hw", root / "hw")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (root / "hw/checks/v1").mkdir(parents=True)
    (root / "hw/checks/v1/lamp").symlink_to(elsewhere)
    layout = ProjectLayout(root.resolve(), legacy_record=True)

    assert [code for code, _, _ in found(layout, version="v1")] == ["storage.path_refused"]
