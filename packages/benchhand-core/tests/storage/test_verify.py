# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Bundle verification (spec 003, FR-009 to FR-011, FR-018, FR-020; SC-004). Ports the oracles
`test_a_bundle_with_a_changed_member_is_stale_and_its_producer_reruns` (`reference/skills/cad-record/tests/
test_layout.py:339`) and `test_a_bundle_with_a_missing_member_is_stale`, and sealed-folder junk from
`TreeAudit`. Every bundle is sealed through `assemble_bundle` and `publish_bundle`."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_core.record import ignore
from benchhand_core.storage.bundles import assemble_bundle, bundles_naming, publish_bundle
from benchhand_core.storage.ignores import restore_managed_files
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.strict_read import Indeterminate
from benchhand_core.storage.verify import verify_bundle, verify_bundle_strict

PNG = b"png\n"
STEP = b"ISO-10303-21;\n"
STEP_SHA = hashlib.sha256(STEP).hexdigest()
VERSION = ".benchhand/sealed/versions/v1"
OTHER = ".benchhand/sealed/renders/v1/assembly"
CHANGED = "version.file_changed"
MISSING = "version.file_missing"
UNLISTED = "version.file_unlisted"
ABSENT = "version.bytes_absent"
SYMLINK = "version.symlink"

# One planted name for each pattern of `record.ignore.JUNK_PATTERNS`.
JUNK_PLANTED = {
    ".DS_Store": ".DS_Store",
    "._*": "._iso.png",
    "Thumbs.db": "Thumbs.db",
    "desktop.ini": "desktop.ini",
    "__pycache__": "__pycache__/x.pyc",
    "*.swp": ".iso.png.swp",
    "*.swo": ".iso.png.swo",
    "*.swx": ".iso.png.swx",
    "*~": "iso.png~",
    ".#*": ".#iso.png",
    "#*#": "#iso.png#",
}


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    root = tmp_path / "project"
    (root / "design").mkdir(parents=True)
    return ProjectLayout(root.resolve())


@pytest.fixture
def store(layout: ProjectLayout) -> FilesystemObjectStore:
    return FilesystemObjectStore(layout, bundles_naming(layout))


def put(store: FilesystemObjectStore, layout: ProjectLayout, data: bytes) -> str:
    source = layout.root.parent / f"source-{hashlib.sha256(data).hexdigest()[:8]}"
    source.write_bytes(data)
    return store.put(source)


def seal(
    layout: ProjectLayout,
    store: FilesystemObjectStore,
    path: str = VERSION,
    files: dict[str, bytes] | None = None,
    binaries: dict[str, str] | None = None,
) -> Path:
    kind = BundleKind(path.split("/")[2])
    files = {"result.json": b"{}", "record/part.yaml": b"pn: LMP-0001\n"} if files is None else files
    return publish_bundle(
        layout, assemble_bundle(layout, store, path=path, kind=kind, files=files, binaries=binaries)
    )


def sealed_with_step(layout: ProjectLayout, store: FilesystemObjectStore) -> Path:
    return seal(layout, store, binaries={"build/arm.step": put(store, layout, STEP)})


def codes(findings: tuple[Finding, ...]) -> list[tuple[str, str | None]]:
    return [(finding.code, finding.path) for finding in findings]


def rewrite(path: Path, data: bytes) -> None:
    path.chmod(0o644)
    path.write_bytes(data)


def test_a_sealed_bundle_verifies_with_no_finding(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    sealed_with_step(layout, store)
    assert verify_bundle(layout, VERSION) == ()


def test_a_strict_verification_passes_only_the_manifest_whose_sha256_it_is_given(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    """bhn-r6qay: a coherent bundle whose manifest isn't the one the caller read is file_changed on the manifest."""
    folder = seal(layout, store)
    read = hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()
    rewrite(
        folder / "manifest.json",
        json.dumps(json.loads((folder / "manifest.json").read_bytes()), indent=1).encode(),
    )

    assert verify_bundle(layout, VERSION) == ()
    assert codes(verify_bundle_strict(layout, VERSION, read)) == [(CHANGED, f"{VERSION}/manifest.json")]


def test_a_strict_verification_of_a_replaced_manifest_reads_none_of_its_files_so_an_eio_there_is_file_changed(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    """Review of #852: the manifest read is compared with the sha256 given before any listed file is read, so an EIO
    on a member of the replacement never turns a known mismatch into an indeterminate read."""
    folder = seal(layout, store)
    read = hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()
    member = folder / "result.json"
    real_open = os.open

    def failing(path: Any, *args: Any, **kwargs: Any) -> int:
        if Path(os.fsdecode(path)) == member:
            raise OSError(errno.EIO, "I/O error", os.fsdecode(path))
        return real_open(path, *args, **kwargs)

    with mock.patch.object(os, "open", failing):
        with pytest.raises(
            Indeterminate
        ):  # the bundle its caller read: the EIO on its member is indeterminate
            verify_bundle_strict(layout, VERSION, read)
        rewrite(
            folder / "manifest.json",
            json.dumps(json.loads((folder / "manifest.json").read_bytes()), indent=1).encode(),
        )
        found = verify_bundle_strict(layout, VERSION, read)

    assert codes(found) == [(CHANGED, f"{VERSION}/manifest.json")]


def test_a_changed_member_names_the_file(layout: ProjectLayout, store: FilesystemObjectStore) -> None:
    """Oracle test_layout.py:339: `iso.png` edited after it was sealed is named."""
    seal(layout, store, OTHER, files={"iso.png": PNG})
    (layout.root / OTHER / "iso.png").write_bytes(b"edited\n")
    findings = verify_bundle(layout, OTHER)
    assert codes(findings) == [(CHANGED, f"{OTHER}/iso.png")]
    assert findings[0].message == "iso.png changed after it was sealed."


def test_a_missing_member_is_file_missing(layout: ProjectLayout, store: FilesystemObjectStore) -> None:
    """Oracle test_layout.py:345."""
    seal(layout, store, OTHER, files={"iso.png": PNG})
    (layout.root / OTHER / "iso.png").unlink()
    assert codes(verify_bundle(layout, OTHER)) == [(MISSING, f"{OTHER}/iso.png")]


def test_a_stray_file_is_unlisted_and_a_changed_one_alongside_it_still_reports(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal(layout, store, OTHER, files={"iso.png": PNG})
    (folder / "extra.png").write_bytes(b"x")
    (folder / "sub").mkdir()
    (folder / "sub" / "deep.png").write_bytes(b"x")
    (folder / "iso.png").write_bytes(b"edited")
    assert codes(verify_bundle(layout, OTHER)) == [
        (CHANGED, f"{OTHER}/iso.png"),
        (UNLISTED, f"{OTHER}/extra.png"),
        (UNLISTED, f"{OTHER}/sub/deep.png"),
    ]


def test_every_junk_pattern_has_a_planted_name() -> None:
    assert set(JUNK_PLANTED) == set(ignore.JUNK_PATTERNS)


@pytest.mark.parametrize("planted", sorted(JUNK_PLANTED.values()))
def test_junk_planted_after_sealing_stales_nothing(
    layout: ProjectLayout, store: FilesystemObjectStore, planted: str
) -> None:
    """SC-004, FR-018: at the top, in a sub-folder and inside a junk folder."""
    folder = sealed_with_step(layout, store)
    for where in (planted, f"build/{planted}"):
        (folder / where).parent.mkdir(parents=True, exist_ok=True)
        (folder / where).write_bytes(b"junk")
    assert ignore.is_junk(Path(planted))
    assert verify_bundle(layout, VERSION) == ()


def test_a_file_in_a_junk_folder_is_hidden_with_it(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = sealed_with_step(layout, store)
    (folder / "__pycache__" / "deeper").mkdir(parents=True)
    (folder / "__pycache__" / "deeper" / "stray.json").write_bytes(b"{}")
    assert verify_bundle(layout, VERSION) == ()


def test_a_listed_file_that_a_later_junk_rule_matches_still_verifies_by_its_bytes(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-018, FR-010: sealed before `*.png` became junk, the version verifies, and its bytes still count."""
    folder = seal(layout, store, OTHER, files={"iso.png": PNG, "result.json": b"{}"})
    monkeypatch.setattr(ignore, "JUNK_PATTERNS", (*ignore.JUNK_PATTERNS, "*.png"))
    assert verify_bundle(layout, OTHER) == ()
    (folder / "iso.png").write_bytes(b"edited")
    assert codes(verify_bundle(layout, OTHER)) == [(CHANGED, f"{OTHER}/iso.png")]


def test_a_version_verifies_after_the_record_and_the_rules_change(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-020: the record is edited and removed, the managed ignore rules move to `lfs`, a junk rule is added."""
    sealed_with_step(layout, store)
    (layout.root / "design" / "part.yaml").write_text("pn: LMP-0002\n", encoding="utf-8")
    restore_managed_files(layout, SealedBinaries.lfs)
    monkeypatch.setattr(ignore, "JUNK_PATTERNS", (*ignore.JUNK_PATTERNS, "*.json", "*.yaml", "*.step"))
    (layout.root / "design" / "part.yaml").unlink()
    assert verify_bundle(layout, VERSION, SealedBinaries.git) == ()


def test_a_missing_binary_under_ignored_is_bytes_absent_and_never_a_pass(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    sealed_with_step(layout, store)
    (layout.root / VERSION / "build/arm.step").unlink()
    for choice in (None, SealedBinaries.ignored):
        findings = verify_bundle(layout, VERSION, choice)
        assert codes(findings) == [(ABSENT, f"{VERSION}/build/arm.step")]
        assert findings[0].severity.value == "info"


def test_the_text_of_a_bundle_still_verifies_beside_an_absent_binary(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = sealed_with_step(layout, store)
    (folder / "build/arm.step").unlink()
    (folder / "result.json").write_bytes(b'{"edited": 1}')
    assert codes(verify_bundle(layout, VERSION)) == [
        (ABSENT, f"{VERSION}/build/arm.step"),
        (CHANGED, f"{VERSION}/result.json"),
    ]


@pytest.mark.parametrize("choice", [SealedBinaries.git, SealedBinaries.lfs])
def test_a_missing_binary_is_missing_where_the_choice_tracks_it(
    layout: ProjectLayout, store: FilesystemObjectStore, choice: SealedBinaries
) -> None:
    sealed_with_step(layout, store)
    (layout.root / VERSION / "build/arm.step").unlink()
    assert codes(verify_bundle(layout, VERSION, choice)) == [(MISSING, f"{VERSION}/build/arm.step")]


def test_a_missing_record_file_is_never_absent(layout: ProjectLayout, store: FilesystemObjectStore) -> None:
    """A manifest that lists a record file as a binary can't excuse its absence."""
    folder = seal(layout, store, files={"record/model.step": STEP, "result.json": b"{}"})
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest["binaries"] = ["record/model.step"]
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "record/model.step").unlink()
    assert codes(verify_bundle(layout, VERSION)) == [(MISSING, f"{VERSION}/record/model.step")]


def pointer(oid: str) -> bytes:
    return f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize 14\n".encode()


def test_a_valid_lfs_pointer_with_the_manifests_oid_is_absent(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = sealed_with_step(layout, store)
    rewrite(folder / "build/arm.step", pointer(STEP_SHA))
    assert codes(verify_bundle(layout, VERSION, SealedBinaries.lfs)) == [
        (ABSENT, f"{VERSION}/build/arm.step")
    ]


@pytest.mark.parametrize(
    "content",
    [
        pointer("0" * 64),
        pointer(STEP_SHA.upper()),
        pointer(STEP_SHA)[:-1] + b"x",
        b"version https://git-lfs.github.com/spec/v1\noid sha256:" + STEP_SHA.encode() + b"\n",
        pointer(STEP_SHA) + b"x" * 1024,
        b"edited bytes",
    ],
    ids=["other-oid", "uppercase-oid", "no-size-number", "no-size-line", "over-1KiB", "not-a-pointer"],
)
def test_an_lfs_pointer_that_is_malformed_or_has_another_oid_is_file_changed(
    layout: ProjectLayout, store: FilesystemObjectStore, content: bytes
) -> None:
    folder = sealed_with_step(layout, store)
    rewrite(folder / "build/arm.step", content)
    assert codes(verify_bundle(layout, VERSION, SealedBinaries.lfs)) == [
        (CHANGED, f"{VERSION}/build/arm.step")
    ]


@pytest.mark.parametrize("choice", [None, SealedBinaries.ignored, SealedBinaries.git])
def test_a_pointer_is_absent_only_under_lfs(
    layout: ProjectLayout, store: FilesystemObjectStore, choice: SealedBinaries | None
) -> None:
    folder = sealed_with_step(layout, store)
    rewrite(folder / "build/arm.step", pointer(STEP_SHA))
    assert codes(verify_bundle(layout, VERSION, choice)) == [(CHANGED, f"{VERSION}/build/arm.step")]


def test_an_object_changed_in_place_is_reported_with_every_bundle_that_names_it(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    sha256 = put(store, layout, STEP)
    seal(layout, store, VERSION, binaries={"build/arm.step": sha256})
    seal(layout, store, OTHER, files={"result.json": b"{}"}, binaries={"arm.step": sha256})
    rewrite(layout.object_file(sha256), b"edited in place")
    findings = verify_bundle(layout, OTHER)
    assert codes(findings) == [(CHANGED, f"{OTHER}/arm.step")]
    assert findings[0].message == (
        f"arm.step changed after it was sealed. Its object {sha256} is named by {OTHER}, {VERSION}."
    )


def test_a_link_in_a_bundle_is_version_symlink_and_is_never_followed(
    layout: ProjectLayout, store: FilesystemObjectStore, tmp_path: Path
) -> None:
    folder = sealed_with_step(layout, store)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("s", encoding="utf-8")
    (folder / "file-link").symlink_to(outside / "secret.txt")
    (folder / "folder-link").symlink_to(outside)
    (folder / "broken-link").symlink_to(outside / "nothing")
    assert codes(verify_bundle(layout, VERSION)) == [
        (SYMLINK, f"{VERSION}/broken-link"),
        (SYMLINK, f"{VERSION}/file-link"),
        (SYMLINK, f"{VERSION}/folder-link"),
    ]


def test_a_listed_file_that_became_a_link_is_one_symlink_finding(
    layout: ProjectLayout, store: FilesystemObjectStore, tmp_path: Path
) -> None:
    folder = seal(layout, store, OTHER, files={"iso.png": PNG, "a/b.png": PNG})
    (folder / "iso.png").unlink()
    (folder / "iso.png").symlink_to(tmp_path / "elsewhere.png")
    (tmp_path / "elsewhere.png").write_bytes(PNG)  # same bytes: following the link would pass
    (folder / "a" / "b.png").unlink()
    (folder / "a").rmdir()
    (folder / "a").symlink_to(tmp_path)
    assert codes(verify_bundle(layout, OTHER)) == [(SYMLINK, f"{OTHER}/a"), (SYMLINK, f"{OTHER}/iso.png")]


def test_a_junk_named_unlisted_link_is_junk(
    layout: ProjectLayout, store: FilesystemObjectStore, tmp_path: Path
) -> None:
    folder = sealed_with_step(layout, store)
    (folder / ".DS_Store").symlink_to(tmp_path)
    assert verify_bundle(layout, VERSION) == ()


def test_a_missing_or_unreadable_manifest_is_reported_not_passed(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = sealed_with_step(layout, store)
    (folder / "manifest.json").write_text("{not json", encoding="utf-8")
    assert codes(verify_bundle(layout, VERSION)) == [(CHANGED, f"{VERSION}/manifest.json")]
    (folder / "manifest.json").unlink()
    assert codes(verify_bundle(layout, VERSION)) == [(MISSING, f"{VERSION}/manifest.json")]
    (layout.root / ".benchhand/sealed/versions/v2").mkdir()
    assert codes(verify_bundle(layout, ".benchhand/sealed/versions/v2")) == [
        (MISSING, ".benchhand/sealed/versions/v2/manifest.json")
    ]


def test_a_key_that_leaves_its_bundle_and_a_bundle_that_leaves_the_project_are_path_refused(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = sealed_with_step(layout, store)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest["files"]["../../escape.json"] = "0" * 64
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert codes(verify_bundle(layout, VERSION)) == [("storage.path_refused", VERSION)]
    assert [f.code for f in verify_bundle(layout, "../outside")] == ["storage.path_refused"]


def test_a_name_with_a_control_character_is_escaped_in_the_finding(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = sealed_with_step(layout, store)
    (folder / "bad\nname.json").write_bytes(b"{}")
    (finding,) = verify_bundle(layout, VERSION)
    assert finding.code == UNLISTED
    assert finding.message == "bad\\x0aname.json stands in the bundle but the manifest doesn't list it."


def test_a_listed_file_that_is_a_folder_is_file_changed(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal(layout, store, OTHER, files={"iso.png": PNG})
    (folder / "iso.png").unlink()
    os.mkdir(folder / "iso.png")
    assert codes(verify_bundle(layout, OTHER)) == [(CHANGED, f"{OTHER}/iso.png")]


def test_a_bundle_copied_to_another_label_is_file_changed_on_its_manifest(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    """ADR-0023: moving a bundle breaks its seal, so a copy of `v1` at `v2` doesn't pass as `v2`."""
    folder = sealed_with_step(layout, store)
    shutil.copytree(folder, layout.root / ".benchhand/sealed/versions/v2", symlinks=True)
    assert verify_bundle(layout, VERSION) == ()
    moved = verify_bundle(layout, ".benchhand/sealed/versions/v2")
    assert codes(moved) == [(CHANGED, ".benchhand/sealed/versions/v2/manifest.json")]
    assert "names the bundle .benchhand/sealed/versions/v1" in moved[0].message


def test_a_manifest_without_a_path_is_not_checked_against_one(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = sealed_with_step(layout, store)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    del manifest["path"], manifest["kind"]
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert verify_bundle(layout, VERSION) == ()


@pytest.mark.skipif(os.geteuid() == 0, reason="root lists any folder")
def test_a_folder_that_cannot_be_listed_is_never_a_pass(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = sealed_with_step(layout, store)
    (folder / "hidden").mkdir()
    (folder / "hidden" / "stray.json").write_bytes(b"{}")
    (folder / "hidden").chmod(0)
    try:
        with pytest.raises(PermissionError):
            verify_bundle(layout, VERSION)
    finally:
        (folder / "hidden").chmod(0o755)


def test_a_listed_file_replaced_by_a_folder_reports_what_is_inside_it(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    folder = seal(layout, store, OTHER, files={"iso.png": PNG})
    (folder / "iso.png").unlink()
    (folder / "iso.png").mkdir()
    (folder / "iso.png" / "extra.txt").write_bytes(b"x")
    assert codes(verify_bundle(layout, OTHER)) == [
        (CHANGED, f"{OTHER}/iso.png"),
        (UNLISTED, f"{OTHER}/iso.png/extra.txt"),
    ]
