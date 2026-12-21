# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The parts of a sealed version (spec 003, FR-050, FR-051, FR-054; plan-review C3), read from versions sealed through
`assemble_bundle` and `publish_bundle`. The prototype case copies the real `hw/versions/v1` of the cad-recheck
fixture project, a manifest that the prototype wrote."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_core.storage import parts as parts_module
from benchhand_core.storage.bundles import assemble_bundle, bundles_naming, publish_bundle
from benchhand_core.storage.labels import write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.parts import PartsRefusedError, read_version_parts

PARTS_PAYLOAD = (
    "https://benchhand.github.io/benchhand/contracts/version/parts.schema.json#/$defs/VersionPartsPayload"
)
PROTOTYPE_PROJECT = Path(__file__).parents[4] / "reference/skills/cad-recheck/tests/fixtures/verify-project"
STEP = b"ISO-10303-21;\n"
GLB = b"glTF\n"
METRICS = b'{"mass_g": 12}\n'
PRODUCT = b"id: lamp\nrecord_version: 3\n"  # the version the seal of a current record carries
BUILD_DIGEST = "6" * 64
SOURCE_SHA = "3" * 64


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    root = tmp_path / "project"
    (root / "design").mkdir(parents=True)
    return ProjectLayout(root.resolve())


@pytest.fixture
def store(layout: ProjectLayout) -> FilesystemObjectStore:
    return FilesystemObjectStore(layout, bundles_naming(layout))


def put(store: FilesystemObjectStore, layout: ProjectLayout, data: bytes) -> str:
    source = layout.root.parent / f"source-{sha(data)[:8]}"
    source.write_bytes(data)
    return store.put(source)


def seal_version(
    layout: ProjectLayout,
    store: FilesystemObjectStore,
    label: str = "v4",
    *,
    parts: dict[str, Any] | None = None,
    build_digest: str = BUILD_DIGEST,
) -> Path:
    """A version with two part outputs (LMP-0001's STEP and GLB, both binaries), one assembly-wide text output
    and one assembly-wide binary."""
    parts = (
        {
            "LMP-0001": {
                "rev": "X2",
                "source_sha256": SOURCE_SHA,
                "outputs": ["parts/LMP-0001.step", "parts/LMP-0001.glb"],
            }
        }
        if parts is None
        else parts
    )
    staged = assemble_bundle(
        layout,
        store,
        path=f".benchhand/sealed/versions/{label}",
        kind=BundleKind.versions,
        files={"record/product.yaml": PRODUCT, "build/metrics.json": METRICS},
        binaries={
            "build/parts/LMP-0001.step": put(store, layout, STEP),
            "build/parts/LMP-0001.glb": put(store, layout, GLB),
            "build/assembly.step": put(store, layout, STEP + b"assembly"),
        },
        fields={"version": label, "build_digest": build_digest, "parts": parts},
    )
    return publish_bundle(layout, staged)


def dumped(parts: Any) -> dict[str, Any]:
    return parts.payload.model_dump(mode="json", exclude_none=True)


def test_a_version_lists_each_part_with_its_outputs_and_the_assembly_outputs_apart(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal_version(layout, store)
    manifest_sha = sha((folder / "manifest.json").read_bytes())

    payload = dumped(read_version_parts(layout, version="v4"))

    assert payload == {
        "version": "v4",
        "path": ".benchhand/sealed/versions/v4",
        "manifest_sha256": manifest_sha,
        "build_digest": BUILD_DIGEST,
        "parts": [
            {
                "pn": "LMP-0001",
                "rev": "X2",
                "source_sha256": SOURCE_SHA,
                "outputs": [
                    {"path": "build/parts/LMP-0001.step", "sha256": sha(STEP), "present": True},
                    {"path": "build/parts/LMP-0001.glb", "sha256": sha(GLB), "present": True},
                ],
            }
        ],
        "assembly_outputs": [
            {"path": "build/assembly.step", "sha256": sha(STEP + b"assembly"), "present": True},
            {"path": "build/metrics.json", "sha256": sha(METRICS), "present": True},
        ],
    }
    assert list(violations(PARTS_PAYLOAD, payload)) == []


def test_an_absent_binary_is_present_false_and_its_text_stays_present(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal_version(layout, store)
    (folder / "build/parts/LMP-0001.glb").unlink()
    (folder / "build/assembly.step").unlink()

    payload = dumped(read_version_parts(layout, version="v4", sealed_binaries=SealedBinaries.ignored))

    assert [(o["path"], o["present"]) for o in payload["parts"][0]["outputs"]] == [
        ("build/parts/LMP-0001.step", True),
        ("build/parts/LMP-0001.glb", False),
    ]
    assert [(o["path"], o["present"]) for o in payload["assembly_outputs"]] == [
        ("build/assembly.step", False),
        ("build/metrics.json", True),
    ]
    assert list(violations(PARTS_PAYLOAD, payload)) == []


def test_a_missing_or_changed_text_output_refuses_instead_of_reading_present(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal_version(layout, store)
    (folder / "build/metrics.json").write_bytes(b'{"mass_g": 99}\n')

    with pytest.raises(PartsRefusedError) as refused:
        read_version_parts(layout, version="v4")

    assert [(f.code, f.path) for f in refused.value.findings] == [
        ("version.file_changed", ".benchhand/sealed/versions/v4/build/metrics.json")
    ]


def test_a_prototype_version_lists_its_parts_with_no_outputs(tmp_path: Path) -> None:
    root = tmp_path / "project"
    shutil.copytree(PROTOTYPE_PROJECT / "hw", root / "hw")
    layout = ProjectLayout(root.resolve(), legacy_record=True)
    manifest = root / "hw/versions/v1/manifest.json"

    parts = read_version_parts(layout)

    assert dumped(parts) == {
        "version": "v1",
        "path": "hw/versions/v1",
        "manifest_sha256": sha(manifest.read_bytes()),
        "parts": [
            {
                "pn": "FXT-0001",
                "source_sha256": "cdda71fb311fab18190e46c1d74c529ac60e9aa21224302ee7f59be783a64fa9",
                "outputs": [],
            }
        ],
        "assembly_outputs": [],
    }
    assert list(violations(PARTS_PAYLOAD, dumped(parts))) == []


def test_a_prototype_version_is_not_read_with_the_record_migration_flag_off(tmp_path: Path) -> None:
    root = tmp_path / "project"
    shutil.copytree(PROTOTYPE_PROJECT / "hw", root / "hw")

    with pytest.raises(PartsRefusedError) as refused:
        read_version_parts(ProjectLayout(root.resolve()), version="v1")

    assert [f.code for f in refused.value.findings] == ["version.not_sealed"]


def test_a_version_sealed_without_outputs_lists_its_parts_with_none(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, parts={"LMP-0001": {"source_sha256": SOURCE_SHA}})

    payload = dumped(read_version_parts(layout, version="v4"))

    assert payload["parts"] == [{"pn": "LMP-0001", "source_sha256": SOURCE_SHA, "outputs": []}]
    assert [o["path"] for o in payload["assembly_outputs"]] == [
        "build/assembly.step",
        "build/metrics.json",
        "build/parts/LMP-0001.glb",
        "build/parts/LMP-0001.step",
    ]


def test_the_latest_version_is_read_when_none_is_named(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, "v2")
    seal_version(layout, store, "v10")

    assert read_version_parts(layout).payload.version == "v10"


def test_the_latest_version_refuses_while_its_label_is_collided(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, "v1")
    seal_version(layout, store, "v2")
    write_label_claim(layout, "v2")
    other = {"version": "v2", "manifest_sha256": "c" * 64, "build_digest": "b" * 64}
    (layout.sealed(BundleKind.versions) / f"v2.{'c' * 12}.claim.json").write_text(
        json.dumps(other), encoding="utf-8"
    )

    with pytest.raises(PartsRefusedError) as refused:
        read_version_parts(layout)

    assert [(f.code, f.subject) for f in refused.value.findings] == [("version.label_collision", "v2")]
    assert read_version_parts(layout, version="v1").payload.version == "v1"


def test_the_files_read_are_every_input_the_read_took_in_with_their_sha256(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal_version(layout, store)
    claim = write_label_claim(layout, "v4")
    (folder / "build/parts/LMP-0001.glb").unlink()

    parts = read_version_parts(layout, version="v4")

    base = ".benchhand/sealed/versions/v4"
    assert parts.files_read == {
        f"{base}/manifest.json": sha((folder / "manifest.json").read_bytes()),
        f"{base}.{sha((folder / 'manifest.json').read_bytes())[:12]}.claim.json": sha(claim.read_bytes()),
        f"{base}/record/product.yaml": sha(PRODUCT),
        f"{base}/build/assembly.step": sha(STEP + b"assembly"),
        f"{base}/build/metrics.json": sha(METRICS),
        f"{base}/build/parts/LMP-0001.step": sha(STEP),
    }


def test_a_missing_text_output_refuses_with_file_missing_and_its_path(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal_version(layout, store)
    (folder / "build/metrics.json").unlink()

    with pytest.raises(PartsRefusedError) as refused:
        read_version_parts(layout, version="v4")

    assert [(f.code, f.path) for f in refused.value.findings] == [
        ("version.file_missing", ".benchhand/sealed/versions/v4/build/metrics.json")
    ]


def test_the_latest_version_is_the_highest_claim_even_when_its_folder_is_gone(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, "v6")
    folder = seal_version(layout, store, "v7")
    write_label_claim(layout, "v7")
    shutil.rmtree(folder)

    with pytest.raises(PartsRefusedError) as refused:
        read_version_parts(layout)

    assert [(f.code, f.subject) for f in refused.value.findings] == [("version.label_collision", "v7")]


def _change_manifest_before_verification(monkeypatch: pytest.MonkeyPatch, folder: Path, change: Any) -> None:
    """Make the manifest change between the read of it and the verification of the version."""
    real = parts_module.verify_bundle_hashing

    def verify(*args: Any, **kwargs: Any) -> Any:
        change(folder / "manifest.json")
        return real(*args, **kwargs)

    monkeypatch.setattr(parts_module, "verify_bundle_hashing", verify)


def test_a_manifest_that_is_missing_at_verification_refuses_instead_of_reading_present(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _change_manifest_before_verification(monkeypatch, seal_version(layout, store), Path.unlink)

    with pytest.raises(PartsRefusedError) as refused:
        read_version_parts(layout, version="v4")

    assert [(f.code, f.path) for f in refused.value.findings] == [
        ("version.file_missing", ".benchhand/sealed/versions/v4/manifest.json")
    ]


def test_a_manifest_that_changed_at_verification_refuses_instead_of_reading_present(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def reformat(path: Path) -> None:
        path.chmod(0o644)
        path.write_text(json.dumps(json.loads(path.read_text()), indent=1), encoding="utf-8")

    _change_manifest_before_verification(monkeypatch, seal_version(layout, store), reformat)

    with pytest.raises(PartsRefusedError) as refused:
        read_version_parts(layout, version="v4")

    assert [(f.code, f.path) for f in refused.value.findings] == [
        ("version.file_changed", ".benchhand/sealed/versions/v4/manifest.json")
    ]


@pytest.mark.parametrize(
    "parts",
    [None, {"LMP-0001": {"rev": "X2", "source_sha256": SOURCE_SHA}}],
    ids=["outputs-verified", "no-outputs-to-verify"],
)
def test_a_manifest_replaced_after_the_collision_check_refuses_instead_of_listing_unclaimed_parts(
    layout: ProjectLayout,
    store: FilesystemObjectStore,
    monkeypatch: pytest.MonkeyPatch,
    parts: dict[str, Any] | None,
) -> None:
    folder = seal_version(layout, store, parts=parts)
    write_label_claim(layout, "v4")
    manifest = folder / "manifest.json"
    checked = parts_module.check_label_collisions_reading

    def checked_out_after(*args: Any, **kwargs: Any) -> Any:
        """The collision check, then a checkout that replaces the manifest with another of the same version."""
        found = checked(*args, **kwargs)
        manifest.chmod(0o644)
        manifest.write_text(json.dumps(json.loads(manifest.read_text()), indent=1), encoding="utf-8")
        return found

    monkeypatch.setattr(parts_module, "check_label_collisions_reading", checked_out_after)

    with pytest.raises(PartsRefusedError) as refused:
        read_version_parts(layout, version="v4")

    assert [(f.code, f.path) for f in refused.value.findings] == [
        ("version.file_changed", ".benchhand/sealed/versions/v4/manifest.json")
    ]


def test_a_pn_reads_that_one_part_and_leaves_the_assembly_outputs_out(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(
        layout,
        store,
        parts={
            "LMP-0001": {"outputs": ["parts/LMP-0001.step"]},
            "LMP-0002": {"outputs": ["parts/LMP-0001.glb"]},
        },
    )

    payload = dumped(read_version_parts(layout, version="v4", pn="LMP-0002"))

    assert payload["parts"] == [
        {
            "pn": "LMP-0002",
            "outputs": [{"path": "build/parts/LMP-0001.glb", "sha256": sha(GLB), "present": True}],
        }
    ]
    assert "assembly_outputs" not in payload
    with pytest.raises(PartsRefusedError) as refused:
        read_version_parts(layout, version="v4", pn="LMP-0009")
    assert [f.code for f in refused.value.findings] == ["version.part_unknown"]


def test_a_version_that_is_not_sealed_refuses(layout: ProjectLayout) -> None:
    for version in (None, "v3"):
        with pytest.raises(PartsRefusedError) as refused:
            read_version_parts(layout, version=version)
        assert [f.code for f in refused.value.findings] == ["version.not_sealed"]


def test_an_output_that_is_not_a_file_of_the_version_refuses(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    seal_version(layout, store, parts={"LMP-0001": {"outputs": ["parts/nowhere.step"]}})

    with pytest.raises(PartsRefusedError) as refused:
        read_version_parts(layout, version="v4")

    assert [f.code for f in refused.value.findings] == ["version.file_changed"]


def test_a_version_folder_with_no_manifest_refuses(layout: ProjectLayout) -> None:
    (layout.sealed(BundleKind.versions) / "v1").mkdir(parents=True)

    with pytest.raises(PartsRefusedError) as refused:
        read_version_parts(layout)

    assert [(f.code, f.path) for f in refused.value.findings] == [
        ("version.file_missing", ".benchhand/sealed/versions/v1/manifest.json")
    ]
