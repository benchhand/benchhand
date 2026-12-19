# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record tree's snapshot and tree hash (spec 003, FR-009, FR-017, FR-018, FR-063). Oracles: `reference/skills/cad-model/tests/test_store.py:277`, junk is never a build
input, and `reference/skills/cad-record/tests/test_layout.py:544`, junk and strays."""

from __future__ import annotations

import os
import shutil
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path

import pytest
from benchhand_core.record.ignore import JUNK_PATTERNS
from benchhand_core.storage.hashing import TreeRefusedError, record_paths, snapshot, tree_sha256

RECORD = {
    "product.yaml": b"record_version: 3\n",
    "parts/TST-0001/model.py": b"PARAMS = {}\n",
    "parts/TST-0001/sources/vendor.step": b"v",
}
SNAPSHOT = {
    "parts/TST-0001/model.py": "427c52490f3b99b0279b7fb0a53acf0eae34e80426e309eb97aabf062772b7de",
    "parts/TST-0001/sources/vendor.step": "4c94485e0c21ae6c41ce1dfe7b6bfaceea5ab68e40a2476f50208e526f506080",
    "product.yaml": "65ec37f69f1ead3ec1b6daef1b038c362eee49dddb553cfacee619e220767d15",
}
TREE_SHA256 = "51338b9d421c85bad6be1bd4c69037ab5a9cf796ee04ce36ee83f9058166e131"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    for relative, data in RECORD.items():
        (root / "design" / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / "design" / relative).write_bytes(data)
    (tmp_path / "outside.yaml").write_bytes(b"outside: true\n")
    return root


def _git(project: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(project), *arguments], capture_output=True, text=True, check=False
    )


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_tree_hashes_the_same_in_and_outside_git_with_global_excludes(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = (snapshot(project), tree_sha256(project))
    excludes = tmp_path / "global-excludes"
    excludes.write_text("*.step\nmodel.py\nproduct.yaml\n", encoding="utf-8")
    config = tmp_path / "gitconfig"
    config.write_text(f"[core]\n\texcludesFile = {excludes}\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    assert _git(project, "init", "-q").returncode == 0
    # git itself ignores every record file, so a walk that asked git would find none
    assert _git(project, "check-ignore", "-q", "design/parts/TST-0001/sources/vendor.step").returncode == 0
    assert _git(project, "check-ignore", "-q", "design/product.yaml").returncode == 0

    assert outside == (SNAPSHOT, TREE_SHA256)
    assert (snapshot(project), tree_sha256(project)) == (SNAPSHOT, TREE_SHA256)


@pytest.mark.parametrize("pattern", JUNK_PATTERNS)
def test_junk_of_every_pattern_enters_no_snapshot_and_changes_no_tree_hash(
    project: Path, pattern: str
) -> None:
    name = pattern.replace("*", "x")
    assert fnmatchcase(name, pattern)
    design = project / "design"
    (design / name).write_bytes(b"junk file")
    (design / "parts" / "TST-0001" / "sources" / name).mkdir()
    (design / "parts" / "TST-0001" / "sources" / name / "model.py").write_bytes(b"inside a junk folder")

    assert snapshot(project) == SNAPSHOT
    assert tree_sha256(project) == TREE_SHA256


@pytest.mark.parametrize(
    ("link", "target", "refused"),
    [
        ("design/alias.yaml", "design/product.yaml", "design/alias.yaml"),
        ("design/parts/out.yaml", "../outside.yaml", "design/parts/out.yaml"),
        ("design/parts/TST-0002", "design/parts/TST-0001", "design/parts/TST-0002"),
        ("design/parts/TST-0001/dangling.py", "design/gone.py", "design/parts/TST-0001/dangling.py"),
        ("design/.DS_Store", "design/product.yaml", "design/.DS_Store"),
    ],
)
def test_a_link_in_the_record_tree_is_refused(project: Path, link: str, target: str, refused: str) -> None:
    (project / link).symlink_to(project / target)

    for walk in (snapshot, tree_sha256, record_paths):
        with pytest.raises(TreeRefusedError) as caught:
            walk(project)
        assert (caught.value.finding.code, caught.value.finding.path) == ("storage.path_refused", refused)


@pytest.mark.parametrize("real", ["project/real-design", "real-design"])
def test_a_record_tree_that_is_itself_a_link_is_refused(project: Path, tmp_path: Path, real: str) -> None:
    (project / "design").rename(tmp_path / real)
    (project / "design").symlink_to(tmp_path / real)

    with pytest.raises(TreeRefusedError) as caught:
        snapshot(project)

    assert (caught.value.finding.code, caught.value.finding.path) == ("storage.path_refused", "design")


def test_a_same_size_edit_with_the_old_mtime_and_inode_changes_the_hash(project: Path) -> None:
    model = project / "design" / "parts" / "TST-0001" / "model.py"
    assert tree_sha256(project) == TREE_SHA256
    before = model.stat()
    with model.open("r+b") as stream:  # in place: same inode, same size
        stream.write(b"PARAMS = []\n")
    os.utime(model, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = model.stat()
    assert (after.st_ino, after.st_size, after.st_mtime_ns) == (
        before.st_ino,
        before.st_size,
        before.st_mtime_ns,
    )

    changed = snapshot(project)

    assert (
        changed["parts/TST-0001/model.py"]
        == "5774ad655c5ce23041e68879e3d9d6a65faa19aff12d94cb100a240e1044070a"
    )
    assert tree_sha256(project) != TREE_SHA256


def test_the_record_paths_are_the_snapshot_s_keys_with_junk_skipped_and_no_file_read(project: Path) -> None:
    """bhn-ze7o9: the seal lists the record without hashing it; the list is the snapshot's own."""
    (project / "design/.DS_Store").write_bytes(b"junk")
    (project / "design/product.yaml").chmod(0)  # unreadable: a listing that read it would raise

    try:
        assert record_paths(project) == (
            "parts/TST-0001/model.py",
            "parts/TST-0001/sources/vendor.step",
            "product.yaml",
        )
    finally:
        (project / "design/product.yaml").chmod(0o644)
    assert record_paths(project) == tuple(snapshot(project))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")
def test_the_record_paths_refuse_a_fifo_as_the_snapshot_does(project: Path) -> None:
    os.mkfifo(project / "design/pipe")

    with pytest.raises(TreeRefusedError) as caught:
        record_paths(project)

    assert (caught.value.finding.code, caught.value.finding.path) == ("storage.path_refused", "design/pipe")
