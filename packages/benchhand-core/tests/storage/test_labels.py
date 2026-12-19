# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Labels and label claims (spec 003, FR-016, FR-024, FR-059, FR-060; research R8 and R9; owner answer 003-Q1),
through real git. Ports the oracle `test_versions_latest_and_next_version` of
`reference/skills/cad-record/tests/test_layout.py`."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core.storage import labels
from benchhand_core.storage.bundles import assemble_bundle, publish_bundle
from benchhand_core.storage.labels import (
    LabelClaimUnavailableError,
    check_label_collisions,
    next_label,
    version_folders_strictly,
    write_label_claim,
)
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")
BUILD_A = "a" * 64
BUILD_B = "b" * 64


@pytest.fixture(autouse=True)
def _plain_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Git reads its repository from the environment first; a developer's own settings must not leak in."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


def _git(folder: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(folder), *_IDENTITY, *args], capture_output=True, text=True, check=check
    )


def publish_version(layout: ProjectLayout, label: str, build_digest: str, content: bytes = b"x") -> Path:
    """Publish a version folder the way a seal does: assembled in staging, renamed into place."""
    staged = assemble_bundle(
        layout,
        FilesystemObjectStore(layout),
        path=f".benchhand/sealed/versions/{label}",
        kind=BundleKind.versions,
        files={"record.txt": content},
        fields={"version": label, "build_digest": build_digest},
    )
    return publish_bundle(layout, staged)


def seal(layout: ProjectLayout, label: str, build_digest: str, content: bytes = b"x") -> Path:
    """Publish `label`, then write its claim; returns the claim path."""
    publish_version(layout, label, build_digest, content)
    return write_label_claim(layout, label)


def claim_files(layout: ProjectLayout) -> list[str]:
    return sorted(path.name for path in layout.sealed(BundleKind.versions).glob("*.claim.json"))


def test_the_next_label_of_an_empty_project_is_v1(tmp_path: Path) -> None:
    assert next_label(ProjectLayout(tmp_path.resolve())) == "v1"


def test_the_oracle_next_label_counts_a_bare_folder_and_ignores_the_rest(tmp_path: Path) -> None:
    """test_layout.py:211: v2 and v10 are sealed, `.v11.partial-7` is skipped, a bare `v11` still takes its label
    and `latest.json` names nothing."""
    layout = ProjectLayout(tmp_path.resolve())
    seal(layout, "v2", BUILD_A)
    seal(layout, "v10", BUILD_B)
    versions = layout.sealed(BundleKind.versions)
    (versions / ".v11.partial-7").mkdir()
    (versions / "v11").mkdir()
    (versions / "latest.json").write_text(json.dumps({"label": "v10"}), encoding="utf-8")
    assert next_label(layout) == "v12"


def test_the_next_label_after_v3_is_v4(tmp_path: Path) -> None:
    layout = ProjectLayout(tmp_path.resolve())
    for label in ("v1", "v2", "v3"):
        seal(layout, label, BUILD_A)
    assert next_label(layout) == "v4"


def test_a_claim_whose_folder_is_gone_still_holds_its_label(tmp_path: Path) -> None:
    layout = ProjectLayout(tmp_path.resolve())
    seal(layout, "v7", BUILD_A)
    (layout.sealed_version("v7") / "manifest.json").unlink()
    (layout.sealed_version("v7") / "record.txt").unlink()
    layout.sealed_version("v7").rmdir()
    assert next_label(layout) == "v8"


def test_a_prototype_version_counts_only_with_legacy_record(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    seal(ProjectLayout(root), "v3", BUILD_A)
    (root / "hw" / "versions" / "v5").mkdir(parents=True)
    assert next_label(ProjectLayout(root)) == "v4"
    assert next_label(ProjectLayout(root, legacy_record=True)) == "v6"


def test_the_claim_is_written_from_the_generated_shape_with_the_version_digest(tmp_path: Path) -> None:
    layout = ProjectLayout(tmp_path.resolve())
    path = seal(layout, "v4", BUILD_A)
    version_digest = hashlib.sha256((layout.sealed_version("v4") / "manifest.json").read_bytes()).hexdigest()
    assert path == layout.sealed(BundleKind.versions) / f"v4.{version_digest[:12]}.claim.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "version": "v4",
        "manifest_sha256": version_digest,
        "build_digest": BUILD_A,
    }
    assert version_digest != BUILD_A


def test_a_version_folder_removed_between_the_listing_and_its_lstat_is_passed_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of #598 (P3): the seal's recovery lists `sealed/versions/` strictly, and a folder that git or the
    user removes between that listing and its look is confirmed gone, so it is no version folder and no failure."""
    layout = ProjectLayout(tmp_path.resolve())
    seal(layout, "v1", BUILD_A)
    publish_version(layout, "v2", BUILD_B)
    real = labels.lstat_strict

    def removed_first(path: Path) -> object:
        if path.name == "v2":
            shutil.rmtree(path)
        return real(path)

    monkeypatch.setattr(labels, "lstat_strict", removed_first)

    assert version_folders_strictly(layout) == ["v1"]


def test_a_claim_is_refused_for_a_folder_with_no_usable_manifest(tmp_path: Path) -> None:
    layout = ProjectLayout(tmp_path.resolve())
    layout.sealed_version("v4").mkdir(parents=True)
    with pytest.raises(LabelClaimUnavailableError):
        write_label_claim(layout, "v4")
    assert claim_files(layout) == []


def test_one_seal_of_a_label_is_no_collision(tmp_path: Path) -> None:
    layout = ProjectLayout(tmp_path.resolve())
    seal(layout, "v4", BUILD_A)
    assert check_label_collisions(layout) == []


def test_a_version_folder_with_no_claim_counts_with_a_claim_computed_from_its_manifest(
    tmp_path: Path,
) -> None:
    """The folder alone is one seal, no collision; a claim of another seal of the label then collides with the
    seal computed from the folder, which the finding names by the path its claim would stand at."""
    layout = ProjectLayout(tmp_path.resolve())
    publish_version(layout, "v4", BUILD_A)
    assert check_label_collisions(layout) == []
    folder_digest = hashlib.sha256((layout.sealed_version("v4") / "manifest.json").read_bytes()).hexdigest()
    other = {"version": "v4", "manifest_sha256": "c" * 64, "build_digest": BUILD_B}
    other_path = layout.sealed(BundleKind.versions) / f"v4.{'c' * 12}.claim.json"
    other_path.write_text(json.dumps(other), encoding="utf-8")
    (finding,) = check_label_collisions(layout)
    assert finding.code == "version.label_collision"
    for expected in (
        folder_digest,
        BUILD_A,
        f".benchhand/sealed/versions/v4.{folder_digest[:12]}.claim.json",
        "c" * 64,
        BUILD_B,
        f".benchhand/sealed/versions/v4.{'c' * 12}.claim.json",
    ):
        assert expected in finding.message


def test_a_malformed_claim_is_no_seal_but_its_name_holds_its_label(tmp_path: Path) -> None:
    layout = ProjectLayout(tmp_path.resolve())
    seal(layout, "v4", BUILD_A)
    (layout.sealed(BundleKind.versions) / f"v5.{'d' * 12}.claim.json").write_text("{", encoding="utf-8")
    assert check_label_collisions(layout) == []
    assert next_label(layout) == "v6"


def _merged_seals(tmp_path: Path, *, resolved: bool = True) -> tuple[ProjectLayout, Path, Path]:
    """Two clones of a project at v3 each seal v4, and the second merges the first. The merge conflicts on `v4/`;
    when `resolved` the second keeps its own v4 folder, otherwise the conflict is left in the folder. Both claims
    stand. Returns the merged layout, the second clone's claim and the first's."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    seal(ProjectLayout(origin.resolve()), "v3", BUILD_A)
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "v3")
    second = tmp_path / "second"
    _git(tmp_path, "clone", "-q", str(origin), str(second))
    first_claim = seal(ProjectLayout(origin.resolve()), "v4", BUILD_A, b"first")
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "first v4")
    second_layout = ProjectLayout(second.resolve())
    second_claim = seal(second_layout, "v4", BUILD_B, b"second")
    _git(second, "add", "-A")
    _git(second, "commit", "-q", "-m", "second v4")
    merge = _git(second, "pull", "-q", "--no-rebase", "--no-edit", str(origin), "main", check=False)
    assert merge.returncode != 0, "two seals of v4 must conflict on the version folder"
    if resolved:
        _git(second, "checkout", "--ours", "--", ".benchhand/sealed/versions/v4")
        _git(second, "add", "-A")
        _git(second, "commit", "-q", "-m", "merge")
    return second_layout, second_claim, second.resolve() / first_claim.relative_to(origin.resolve())


def test_two_clones_that_each_sealed_v4_collide_and_the_check_names_both_every_time(tmp_path: Path) -> None:
    layout, second_claim, first_claim = _merged_seals(tmp_path)
    v3_before = (layout.sealed_version("v3") / "manifest.json").read_bytes()
    v4_before = (layout.sealed_version("v4") / "manifest.json").read_bytes()
    claims = {path: path.read_bytes() for path in (first_claim, second_claim)}
    for _ in range(2):
        (finding,) = check_label_collisions(layout)
        assert finding.code == "version.label_collision"
        for claim in (first_claim, second_claim):
            record = json.loads(claim.read_text(encoding="utf-8"))
            assert record["manifest_sha256"] in finding.message
            assert record["build_digest"] in finding.message
            assert claim.relative_to(layout.root).as_posix() in finding.message
    assert (layout.sealed_version("v3") / "manifest.json").read_bytes() == v3_before
    assert (layout.sealed_version("v4") / "manifest.json").read_bytes() == v4_before
    assert {path: path.read_bytes() for path in claims} == claims


def test_deleting_the_losing_claim_resolves_the_collision(tmp_path: Path) -> None:
    layout, second_claim, first_claim = _merged_seals(tmp_path)
    assert len(check_label_collisions(layout)) == 1
    first_claim.unlink()
    assert second_claim.exists()
    assert check_label_collisions(layout) == []


def test_deleting_the_claim_the_folder_verifies_against_leaves_the_collision(tmp_path: Path) -> None:
    """`v4/` is the second seal's; the claim left must be the one it verifies against."""
    layout, second_claim, first_claim = _merged_seals(tmp_path)
    second_claim.unlink()
    (finding,) = check_label_collisions(layout)
    assert first_claim.relative_to(layout.root).as_posix() in finding.message


def _the_one_finding(layout: ProjectLayout, claim: Path) -> str:
    (finding,) = check_label_collisions(layout)
    assert finding.code == "version.label_collision"
    assert finding.path == claim.relative_to(layout.root).as_posix()
    return finding.message


def test_a_claim_deleted_from_an_unresolved_merge_does_not_clear_the_collision(tmp_path: Path) -> None:
    """The folder still holds git's conflict markers, so it verifies against neither claim."""
    layout, second_claim, first_claim = _merged_seals(tmp_path, resolved=False)
    manifest = layout.sealed_version("v4") / "manifest.json"
    assert b"<<<<<<<" in manifest.read_bytes()
    first_claim.unlink()
    message = _the_one_finding(layout, second_claim)
    assert hashlib.sha256(manifest.read_bytes()).hexdigest() in message


def test_a_claim_deleted_while_the_manifest_is_missing_does_not_clear_the_collision(tmp_path: Path) -> None:
    layout, second_claim, first_claim = _merged_seals(tmp_path)
    (layout.sealed_version("v4") / "manifest.json").unlink()
    first_claim.unlink()
    assert "missing or unreadable" in _the_one_finding(layout, second_claim)


def test_a_claim_deleted_while_the_manifest_has_another_digest_does_not_clear_the_collision(
    tmp_path: Path,
) -> None:
    layout, second_claim, first_claim = _merged_seals(tmp_path)
    manifest = layout.sealed_version("v4") / "manifest.json"
    manifest.write_bytes(b"{}")  # not a manifest, so the folder gives no claim of its own
    first_claim.unlink()
    assert hashlib.sha256(manifest.read_bytes()).hexdigest() in _the_one_finding(layout, second_claim)


def test_a_claim_deleted_while_the_manifest_has_the_digest_of_the_claim_left_is_clean(tmp_path: Path) -> None:
    layout, second_claim, first_claim = _merged_seals(tmp_path)
    first_claim.unlink()
    digest = hashlib.sha256((layout.sealed_version("v4") / "manifest.json").read_bytes()).hexdigest()
    assert json.loads(second_claim.read_text(encoding="utf-8"))["manifest_sha256"] == digest
    assert check_label_collisions(layout) == []
