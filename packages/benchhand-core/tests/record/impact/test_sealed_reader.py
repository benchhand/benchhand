# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A change-impact side reads a sealed version through spec 003's sealed-version reader (spec 013, B4 swap,
bhn-bhx6m; spec 003 FR-016, FR-059).

A version is published the way the seal publishes one, through `assemble_bundle` and `publish_bundle`, under
`.benchhand/sealed/versions/<V>/`. A staged build under `.benchhand/staging/` is no version.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core.record import documents
from benchhand_core.record.evidence.reader import read_sealed_folder
from benchhand_core.record.finding import error
from benchhand_core.record.impact import sides
from benchhand_core.record.impact.sides import NoSide, Since, current_side, record_input, version_side
from benchhand_core.record.store import load_record
from benchhand_core.storage.bundles import assemble_bundle, bundles_naming, publish_bundle
from benchhand_core.storage.hashing import snapshot as record_snapshot
from benchhand_core.storage.labels import write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.staging import BuildWriter

from ..evidence.conftest import build_legacy as build
from ..evidence.conftest import snapshot as copy_snapshot
from ..evidence.test_version_rehash import VERSION_LINKS
from .test_guideline_staleness import guideline, put
from .test_sides import RING, codes, no_side, read_only, side, tree

BUILD_DIGEST = "c" * 64
PUBLISHED = ".benchhand/sealed/versions/v1"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def publish(root: Path, version: str = "v1") -> str:
    """Publish `version` of the lamp-arm record at `root` under `.benchhand/sealed/versions/`, as the seal does:
    the record snapshot under `record/`, each part's model hash in `parts`. Returns the version digest."""
    design = root / "design"
    scratch = root.parent / "scratch"
    record = copy_snapshot(design, scratch, version)
    files = {
        f"record/{path.relative_to(record).as_posix()}": path.read_bytes()
        for path in sorted(record.rglob("*"))
        if path.is_file()
    }
    parts = {
        path.parent.name: {"source_sha256": sha256(path)} for path in sorted(design.glob("parts/*/model.py"))
    }
    layout = ProjectLayout(root.resolve())
    staged = assemble_bundle(
        layout,
        FilesystemObjectStore(layout, bundles_naming(layout)),
        path=f".benchhand/sealed/versions/{version}",
        kind=BundleKind.versions,
        files=files,
        fields={"version": version, "build_digest": BUILD_DIGEST, "parts": parts},
    )
    shutil.rmtree(scratch)
    return sha256(publish_bundle(layout, staged) / "manifest.json")


def stage_only(root: Path) -> None:
    """A completed staged build and nothing sealed, as a build leaves it before the seal."""
    layout = ProjectLayout(root.resolve())
    writer = BuildWriter.start(layout, "job-1")
    writer.write_output("metrics/report.json", b"{}\n")
    writer.complete(record_snapshot(root))


def test_a_version_published_only_under_the_sealed_versions_folder_is_a_side(lamp_arm: Path) -> None:
    digest = publish(lamp_arm)
    assert not (lamp_arm / "hw").exists()
    record = load_record(lamp_arm)

    found = side(read_only(lambda root, current: version_side(root, current, "v1"), lamp_arm, record))
    now = side(current_side(lamp_arm, record))

    assert found.since == Since("v1", digest)
    assert found.snapshot == f"{PUBLISHED}/record"
    assert set(found.geometry) >= {"LMP-0001", RING}
    assert found.geometry == now.geometry
    assert found.fingerprints() == now.fingerprints()

    for source in (found, now):
        path = source.located(error("record.invalid", "design/product.yaml", "x")).path
        assert path is not None
        assert record_input(path) == ("product.yaml",)
    assert (
        found.located(error("record.invalid", "design/product.yaml", "x")).path
        == f"{PUBLISHED}/record/product.yaml"
    )


def test_a_published_version_passed_as_a_checked_folder_is_the_same_side_and_is_not_hashed_again(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """validate() hashes the frozen version once and hands the folder to each rule that reads it."""
    publish(lamp_arm)
    record = load_record(lamp_arm)
    by_label = side(read_only(lambda root, current: version_side(root, current, "v1"), lamp_arm, record))
    folder = read_sealed_folder(lamp_arm, "v1")
    verified: list[object] = []
    original = sides.confirm_version_folder

    def spy(*args: Any, **kwargs: Any) -> Any:
        verified.append(args[1])
        return original(*args, **kwargs)

    monkeypatch.setattr(sides, "confirm_version_folder", spy)
    by_folder = side(read_only(lambda root, current: version_side(root, current, folder), lamp_arm, record))
    assert (by_folder.since, by_folder.snapshot) == (by_label.since, by_label.snapshot)
    assert by_folder.fingerprints() == by_label.fingerprints()
    assert verified == []


def test_a_staged_only_version_is_refused_with_version_unknown(lamp_arm: Path) -> None:
    stage_only(lamp_arm)
    record = load_record(lamp_arm)

    for legacy_record in (False, True):
        found = no_side(
            read_only(
                lambda root, current, flag=legacy_record: version_side(
                    root, current, "v1", legacy_record=flag
                ),
                lamp_arm,
                record,
            )
        )
        assert found.refused
        assert codes(found) == [("impact.version_unknown", "hw/versions/v1/manifest.json")]
        assert "none is published under .benchhand/sealed/versions/" in found.findings[0].message


def test_a_published_version_wins_over_the_prototype_folder_of_its_label(lamp_arm: Path) -> None:
    build(lamp_arm)
    digest = publish(lamp_arm)
    legacy_digest = sha256(lamp_arm / "hw/versions/v1/manifest.json")
    assert legacy_digest != digest

    found = side(version_side(lamp_arm, load_record(lamp_arm), "v1", legacy_record=True))

    assert found.since == Since("v1", digest)


def test_a_published_manifest_that_is_no_version_manifest_is_no_side_and_no_refusal(lamp_arm: Path) -> None:
    publish(lamp_arm)
    manifest = lamp_arm / PUBLISHED / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["version"] = "v2"
    manifest.write_text(json.dumps(data), encoding="utf-8")
    before = tree(lamp_arm)

    found = version_side(lamp_arm, load_record(lamp_arm), "v1", legacy_record=True)

    assert isinstance(found, NoSide)
    assert not found.refused
    assert codes(found) == [("version.file_changed", f"{PUBLISHED}/manifest.json")]
    assert tree(lamp_arm) == before


def test_a_published_version_without_its_record_snapshot_names_the_version(lamp_arm: Path) -> None:
    """The folder is re-hashed against its manifest first, so the first listed snapshot file is named missing
    (ADR-0026, amendment of 2026-12-16)."""
    digest = publish(lamp_arm)
    shutil.rmtree(lamp_arm / PUBLISHED / "record")

    found = version_side(lamp_arm, load_record(lamp_arm), "v1")

    assert isinstance(found, NoSide)
    assert found.since == Since("v1", digest)
    assert codes(found) == [("version.file_changed", f"{PUBLISHED}/record/assembly.yaml")]


@pytest.mark.parametrize("version", ["v2", "v1.0"])
def test_a_label_published_nowhere_is_unknown(lamp_arm: Path, version: str) -> None:
    publish(lamp_arm)

    found = version_side(lamp_arm, load_record(lamp_arm), version)

    assert isinstance(found, NoSide)
    assert found.refused
    assert found.findings[0].code == "impact.version_unknown"


@pytest.mark.parametrize("legacy_record", [False, True])
def test_a_surviving_claim_of_a_lost_published_folder_hides_no_collision_behind_hw(
    lamp_arm: Path, legacy_record: bool
) -> None:
    build(lamp_arm)
    publish(lamp_arm)
    write_label_claim(ProjectLayout(lamp_arm.resolve()), "v1")
    shutil.rmtree(lamp_arm / PUBLISHED)

    found = no_side(
        read_only(
            lambda root, current: version_side(root, current, "v1", legacy_record=legacy_record),
            lamp_arm,
            load_record(lamp_arm),
        )
    )

    assert found.findings
    assert found.findings[0].code == "version.label_collision"
    assert found.findings[0].subject == "v1"


def test_a_regular_file_where_the_prototype_version_folder_belongs_is_no_side(lamp_arm: Path) -> None:
    build(lamp_arm)
    legacy = lamp_arm / "hw/versions/v1"
    shutil.rmtree(legacy)
    legacy.write_text("not a folder", encoding="utf-8")

    found = version_side(lamp_arm, load_record(lamp_arm), "v1", legacy_record=True)

    assert isinstance(found, NoSide)
    assert found.findings


def test_a_published_guideline_copy_replaced_by_a_link_to_identical_bytes_is_no_side(lamp_arm: Path) -> None:
    """The link keeps the copy's hash, but a seal writes regular files only: the check refuses it before the loader
    reads the copy through the verified bytes, which hold no link (ADR-0026, amendment of 2026-12-16)."""
    put(lamp_arm / documents.GUIDELINES_DIR, "fdm-extra", guideline("fdm.extra"))
    digest = publish(lamp_arm)
    copy = next((lamp_arm / PUBLISHED / "record").rglob("fdm-extra.yaml"))
    elsewhere = lamp_arm / ".benchhand/fdm-extra.yaml"
    shutil.copyfile(copy, elsewhere)
    copy.unlink()
    copy.symlink_to(elsewhere)

    found = version_side(lamp_arm, load_record(lamp_arm), "v1")

    assert isinstance(found, NoSide)
    assert found.since == Since("v1", digest)
    assert codes(found) == [("version.file_changed", copy.relative_to(lamp_arm).as_posix())]


@pytest.mark.parametrize("link", VERSION_LINKS, ids=lambda link: link.__name__)
def test_a_linked_published_version_folder_or_manifest_is_no_side_before_its_baseline_is_resolved(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch, link: Callable[[Path], Path]
) -> None:
    """The link is refused by lstat before baseline discovery opens the manifest, and the prototype's folder of the
    label is no fallback (ADR-0026, amendment of 2026-12-16). Baseline resolution, the next step after the link
    check, is never reached."""
    publish(lamp_arm)
    rel = link(lamp_arm / PUBLISHED).relative_to(lamp_arm).as_posix()
    record = load_record(lamp_arm)
    resolved: list[str] = []
    original = sides.resolve_baseline

    def spy(layout: ProjectLayout, version: str) -> Any:
        resolved.append(version)
        return original(layout, version)

    monkeypatch.setattr(sides, "resolve_baseline", spy)

    found = version_side(lamp_arm, record, "v1", legacy_record=True)

    assert isinstance(found, NoSide)
    assert (found.since, codes(found)) == (None, [("version.file_changed", rel)])
    assert resolved == []
