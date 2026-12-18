# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Recheck's Git reads run real git in temporary repositories (spec 013 B6: FR-060, FR-061, FR-072, FR-073,
FR-077, FR-079; security SEC-001, SEC-003)."""

from __future__ import annotations

import os
import stat
import subprocess
from collections.abc import Callable, Iterator, Sequence
from contextlib import suppress
from pathlib import Path

import pytest
from benchhand_core.env.probe import ProbeLimits, ProbeOutcome, ProbeResult
from benchhand_core.env.probe import run_probe as real_run_probe
from benchhand_core.recheck import git as recheck_git
from benchhand_core.recheck import limits
from benchhand_core.recheck.git import (
    GIT_UNAVAILABLE,
    READ_LIMIT,
    SNAPSHOT_MOVED,
    SNAPSHOT_UNAVAILABLE,
    GitRefusal,
    RecheckGit,
    Snapshot,
    TrackedFile,
)
from job_support import wait_until

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")
_GIT_SECONDS = 60


@pytest.fixture(autouse=True)
def _plain_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Git reads its repository from the environment first; a developer's own settings must not leak in."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


def _git(folder: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(folder), *_IDENTITY, *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=_GIT_SECONDS,
    )
    return done.stdout.strip()


def _write(root: Path, name: str, content: bytes | str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())


def _commit(root: Path, message: str = "commit") -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


def _project(tmp_path: Path) -> Path:
    """A repository on branch main, with one commit holding design/product.yaml and design/notes.md."""
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _write(root, "design/product.yaml", "version: committed\n")
    _write(root, "design/notes.md", "notes\n")
    _commit(root, "first")
    return root


def _snapshot(result: Snapshot | GitRefusal) -> Snapshot:
    assert isinstance(result, Snapshot), result
    return result


def _refusal(result: object) -> GitRefusal:
    assert isinstance(result, GitRefusal), result
    return result


def _content(reader: RecheckGit, snapshot: Snapshot) -> dict[str, bytes]:
    contents = {}
    for file in snapshot.files:
        data = reader.read(file)
        assert isinstance(data, bytes), data
        contents[file.path] = data
    return contents


class Calls:
    """The Git calls of a test, recorded as they run through the probe runner, with an optional hook."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []
        self.results: list[ProbeResult] = []
        self.limits: list[ProbeLimits] = []
        self.after: Callable[[list[str]], None] | None = None

    def subcommands(self) -> list[str]:
        known = {"rev-parse", "write-tree", "ls-tree", "ls-files", "cat-file", "symbolic-ref"}
        return [next(word for word in command if word in known) for command in self.commands]

    def run(
        self, command: Sequence[str], probe_limits: ProbeLimits, environment: dict[str, str]
    ) -> ProbeResult:
        result = real_run_probe(command, probe_limits, environment)
        self.commands.append(list(command))
        self.limits.append(probe_limits)
        self.results.append(result)
        if self.after is not None:
            self.after(list(command))
        return result


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    recorded = Calls()
    monkeypatch.setattr(recheck_git, "run_probe", recorded.run)
    return recorded


def test_a_staged_snapshot_holds_the_index_bytes_not_head_or_the_working_tree(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _write(root, "design/product.yaml", "version: staged\n")
    _git(root, "add", "design/product.yaml")
    _write(root, "design/product.yaml", "version: working tree\n")
    _write(root, "design/only-in-working-tree.md", "never staged\n")
    reader = RecheckGit(root)

    snapshot = _snapshot(reader.capture_staged("design"))

    assert _content(reader, snapshot) == {
        "design/product.yaml": b"version: staged\n",
        "design/notes.md": b"notes\n",
    }
    assert snapshot.commit == _git(root, "rev-parse", "HEAD")
    assert snapshot.baseline_commit == snapshot.commit
    assert snapshot.tree == _git(root, "write-tree")
    assert snapshot.stray_files == ("design/only-in-working-tree.md",)


def test_a_committed_snapshot_holds_the_head_bytes_not_the_index_or_the_working_tree(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _write(root, "design/product.yaml", "version: staged\n")
    _git(root, "add", "design/product.yaml")
    _write(root, "design/product.yaml", "version: working tree\n")
    _write(root, "design/only-in-working-tree.md", "never staged\n")
    reader = RecheckGit(root)

    snapshot = _snapshot(reader.capture_committed("design"))

    assert _content(reader, snapshot) == {
        "design/product.yaml": b"version: committed\n",
        "design/notes.md": b"notes\n",
    }
    assert snapshot.tree == _git(root, "rev-parse", "HEAD^{tree}")
    assert snapshot.stray_files == ()


def test_a_record_folder_spelled_with_a_trailing_slash_keeps_its_files_out_of_the_sealed_files(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    _write(root, "hw/versions/v1/manifest.json", "{}\n")
    _commit(root, "v1 built")
    reader = RecheckGit(root)
    committed = _snapshot(reader.capture_committed("design/"))
    staged = _snapshot(reader.capture_staged("design/", sealed_folders=("hw/",)))

    record = ["design/notes.md", "design/product.yaml"]
    assert ([file.path for file in committed.files], committed.sealed_files) == (record, ())
    assert [file.path for file in staged.files] == record
    assert [file.path for file in staged.sealed_files] == ["hw/versions/v1/manifest.json"]
    pinned = reader.pinned_files(staged.tree or "", "design/", ("hw/",))
    assert not isinstance(pinned, GitRefusal)
    assert [[file.path for file in files] for files in pinned] == [record, ["hw/versions/v1/manifest.json"]]


def test_a_staged_snapshot_stays_on_its_captured_tree_when_the_index_and_head_move_before_the_read(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    _write(root, "design/product.yaml", "version: staged one\n")
    _git(root, "add", "design/product.yaml")
    reader = RecheckGit(root)
    snapshot = _snapshot(reader.capture_staged("design"))

    _write(root, "design/product.yaml", "version: staged two\n")
    _git(root, "add", "design/product.yaml")
    _git(root, "commit", "-q", "-m", "moves HEAD")
    _write(root, "design/product.yaml", "version: staged three\n")
    _git(root, "add", "design/product.yaml")

    assert _content(reader, snapshot)["design/product.yaml"] == b"version: staged one\n"


def test_a_committed_snapshot_stays_on_its_captured_commit_when_head_moves_before_the_read(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    reader = RecheckGit(root)
    snapshot = _snapshot(reader.capture_committed("design"))

    _write(root, "design/product.yaml", "version: next\n")
    _commit(root, "moves HEAD")

    assert _content(reader, snapshot)["design/product.yaml"] == b"version: committed\n"


def test_the_record_files_leave_out_the_benchhand_folder_other_folders_and_ignored_files(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    _write(root, ".gitignore", "design/ignored.md\n.benchhand/\n")
    _write(root, ".benchhand/recheck.json", "{}")
    _write(root, "hw/part.step", "outside the record folder")
    _git(root, "add", ".gitignore", "hw/part.step")
    _git(root, "add", "-f", ".benchhand/recheck.json")
    _git(root, "commit", "-q", "-m", "more")
    _write(root, "design/ignored.md", "ignored")
    _write(root, "design/stray.md", "untracked")
    reader = RecheckGit(root)

    staged = _snapshot(reader.capture_staged("design"))
    committed = _snapshot(reader.capture_committed("design"))

    assert [file.path for file in staged.files] == ["design/notes.md", "design/product.yaml"]
    assert [file.path for file in committed.files] == ["design/notes.md", "design/product.yaml"]
    assert staged.stray_files == ("design/stray.md",)


def test_paths_are_relative_to_a_project_folder_below_the_repository_root(tmp_path: Path) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _write(root, "device/design/product.yaml", "inside\n")
    _write(root, "design/product.yaml", "another project\n")
    _commit(root)
    reader = RecheckGit(root / "device")

    snapshot = _snapshot(reader.capture_staged("design"))

    assert _content(reader, snapshot) == {"design/product.yaml": b"inside\n"}


def test_each_file_carries_the_blob_id_git_reports_in_a_sha1_repository(tmp_path: Path) -> None:
    root = _project(tmp_path)
    reader = RecheckGit(root)

    snapshot = _snapshot(reader.capture_committed("design"))

    blobs = {file.path: file.blob for file in snapshot.files}
    assert blobs["design/notes.md"] == _git(root, "rev-parse", "HEAD:design/notes.md")
    assert len(blobs["design/notes.md"]) == 40


def test_each_file_carries_the_blob_id_git_reports_in_a_sha256_repository(tmp_path: Path) -> None:
    root = tmp_path / "sha256"
    root.mkdir()
    made = subprocess.run(
        ["git", "-C", str(root), "init", "-q", "-b", "main", "--object-format=sha256"],
        capture_output=True,
        check=False,
        timeout=_GIT_SECONDS,
    )
    if made.returncode != 0:
        pytest.skip("the installed git can't make a SHA-256 repository")
    _write(root, "design/notes.md", "notes\n")
    _commit(root)
    reader = RecheckGit(root)

    staged = _snapshot(reader.capture_staged("design"))
    committed = _snapshot(reader.capture_committed("design"))

    expected = _git(root, "rev-parse", "HEAD:design/notes.md")
    assert len(expected) == 64
    assert [file.blob for file in staged.files] == [expected]
    assert [file.blob for file in committed.files] == [expected]
    assert _content(reader, staged) == {"design/notes.md": b"notes\n"}


def test_an_unborn_head_gives_no_baseline_and_in_committed_mode_no_tree(tmp_path: Path) -> None:
    root = tmp_path / "unborn"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _write(root, "design/product.yaml", "staged only\n")
    _git(root, "add", "design/product.yaml")
    reader = RecheckGit(root)

    staged = _snapshot(reader.capture_staged("design"))
    committed = _snapshot(reader.capture_committed("design"))

    assert (staged.commit, staged.baseline_commit) == (None, None)
    assert _content(reader, staged) == {"design/product.yaml": b"staged only\n"}
    assert committed == Snapshot(None, None, None, (), ())


def test_a_first_commit_has_a_tree_and_no_baseline_in_committed_mode(tmp_path: Path) -> None:
    root = _project(tmp_path)
    first = _git(root, "rev-parse", "HEAD")
    reader = RecheckGit(root)
    only = _snapshot(reader.capture_committed("design"))
    _write(root, "design/notes.md", "second\n")
    _commit(root, "second")

    second = _snapshot(RecheckGit(root).capture_committed("design"))

    assert (only.commit, only.baseline_commit) == (first, None)
    assert only.tree is not None
    assert (second.commit, second.baseline_commit) == (_git(root, "rev-parse", "HEAD"), first)


def test_a_merge_commit_s_baseline_is_its_first_parent(tmp_path: Path) -> None:
    root = _project(tmp_path)
    main = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    _git(root, "checkout", "-q", "-b", "side")
    _write(root, "design/side.md", "side\n")
    _commit(root, "side")
    _git(root, "checkout", "-q", main)
    _write(root, "design/main.md", "main\n")
    _commit(root, "main")
    first_parent = _git(root, "rev-parse", "HEAD")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge", "side")

    merged = _snapshot(RecheckGit(root).capture_committed("design"))

    assert merged.baseline_commit == first_parent


def test_a_long_commit_message_still_gives_the_baseline(tmp_path: Path) -> None:
    root = _project(tmp_path)
    first = _git(root, "rev-parse", "HEAD")
    _write(root, "design/notes.md", "second\n")
    _commit(root, "squash\n\n" + "a long squash message line\n" * 4000)

    snapshot = _snapshot(RecheckGit(root).capture_committed("design"))

    assert snapshot.baseline_commit == first


def test_a_blobless_clone_gives_snapshot_unavailable_and_fetches_nothing(tmp_path: Path) -> None:
    (tmp_path / "origin").mkdir()
    origin = _project(tmp_path / "origin")
    _git(origin, "config", "uploadpack.allowFilter", "true")
    _git(origin, "config", "uploadpack.allowAnySHA1InWant", "true")
    clone = tmp_path / "clone"
    subprocess.run(
        ["git", "clone", "-q", "--no-checkout", "--filter=blob:none", f"file://{origin}", str(clone)],
        check=True,
        capture_output=True,
    )
    blob = _git(clone, "rev-parse", "HEAD:design/product.yaml")

    refusal = _refusal(RecheckGit(clone).capture_committed("design"))
    local = _git(clone, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").split()

    assert refusal.code == SNAPSHOT_UNAVAILABLE
    assert blob not in local


def test_a_ref_that_exists_and_doesnt_resolve_gives_snapshot_unavailable(tmp_path: Path) -> None:
    root = _project(tmp_path)
    (root / ".git/refs/heads/main").write_text("1" * 40 + "\n")
    reader = RecheckGit(root)

    staged = _refusal(reader.capture_staged("design"))
    committed = _refusal(reader.capture_committed("design"))

    assert staged.code == committed.code == SNAPSHOT_UNAVAILABLE


def test_a_folder_that_is_no_repository_gives_snapshot_unavailable(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()

    refusal = _refusal(RecheckGit(tmp_path / "plain").capture_staged("design"))

    assert refusal.code == SNAPSHOT_UNAVAILABLE


def test_an_unmerged_index_gives_snapshot_unavailable_in_staged_mode_only(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _git(root, "checkout", "-q", "-b", "other")
    _write(root, "design/notes.md", "other\n")
    _commit(root, "other")
    _git(root, "checkout", "-q", "main")
    _write(root, "design/notes.md", "main\n")
    _commit(root, "main")
    merged = subprocess.run(
        ["git", "-C", str(root), *_IDENTITY, "merge", "other"],
        capture_output=True,
        check=False,
        timeout=_GIT_SECONDS,
    )
    assert merged.returncode != 0
    reader = RecheckGit(root)

    staged = _refusal(reader.capture_staged("design"))

    assert staged.code == SNAPSHOT_UNAVAILABLE
    assert isinstance(reader.capture_committed("design"), Snapshot)


def test_a_branch_switch_between_the_two_head_reads_gives_snapshot_moved(
    tmp_path: Path, calls: Calls
) -> None:
    root = _project(tmp_path)
    _git(root, "checkout", "-q", "-b", "other")
    _write(root, "design/notes.md", "other\n")
    _commit(root, "other")
    _git(root, "checkout", "-q", "main")

    def switch_after_the_index_tree(command: list[str]) -> None:
        if "write-tree" in command:
            _git(root, "checkout", "-q", "other")

    calls.after = switch_after_the_index_tree

    refusal = _refusal(RecheckGit(root).capture_staged("design"))

    assert refusal.code == SNAPSHOT_MOVED
    assert calls.subcommands().count("ls-tree") == 0


def test_staged_capture_reads_head_then_the_index_then_head(tmp_path: Path, calls: Calls) -> None:
    root = _project(tmp_path)

    _snapshot(RecheckGit(root).capture_staged("design"))

    assert calls.subcommands()[:3] == ["rev-parse", "write-tree", "rev-parse"]


def test_a_file_over_the_file_bound_gives_read_limit_before_any_read(
    tmp_path: Path, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    _write(root, "design/big.bin", b"x" * 11)
    _commit(root)
    monkeypatch.setattr(limits, "RECHECK_MAX_FILE_BYTES", 10)

    refusal = _refusal(RecheckGit(root).capture_committed("design"))

    assert refusal.code == READ_LIMIT
    assert "RECHECK_MAX_FILE_BYTES" in refusal.message
    assert not any("blob" in command for command in calls.commands)


def test_files_that_together_pass_the_snapshot_read_bound_give_read_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    monkeypatch.setattr(limits, "RECHECK_MAX_READ_BYTES", 10)

    refusal = _refusal(RecheckGit(root).capture_committed("design"))

    assert refusal.code == READ_LIMIT
    assert "RECHECK_MAX_READ_BYTES" in refusal.message


def test_a_tree_over_the_entry_bound_gives_read_limit_and_the_bound_itself_does_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    monkeypatch.setattr(limits, "RECHECK_MAX_MANIFEST_ENTRIES", 2)
    reader = RecheckGit(root)
    assert isinstance(reader.capture_committed("design"), Snapshot)
    _write(root, "design/third.md", "third")
    _commit(root)

    refusal = _refusal(RecheckGit(root).capture_committed("design"))

    assert refusal.code == READ_LIMIT
    assert "RECHECK_MAX_MANIFEST_ENTRIES" in refusal.message


def test_a_listing_is_cut_by_an_output_cap_of_the_entry_bound_not_read_whole(
    tmp_path: Path, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    for number in range(150):
        _write(root, f"design/{'long-name-' * 10}{number:03}.md", "x")
    _commit(root)
    monkeypatch.setattr(limits, "RECHECK_MAX_MANIFEST_ENTRIES", 3)

    refusal = _refusal(RecheckGit(root).capture_committed("design"))

    listing = calls.subcommands().index("ls-tree")
    assert refusal.code == READ_LIMIT
    assert calls.limits[listing].max_output_bytes == (3 + 1) * recheck_git._MAX_ENTRY_BYTES
    assert calls.results[listing].outcome is ProbeOutcome.output


def test_the_stray_file_scan_stops_at_the_entry_bound(
    tmp_path: Path, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    for number in range(150):
        _write(root, f"design/{'stray-name-' * 10}{number:03}.md", "x")
    monkeypatch.setattr(limits, "RECHECK_MAX_MANIFEST_ENTRIES", 3)

    refusal = _refusal(RecheckGit(root).capture_staged("design"))

    scan = calls.subcommands().index("ls-files")
    assert refusal.code == READ_LIMIT
    assert calls.limits[scan].max_output_bytes == (3 + 1) * recheck_git._MAX_ENTRY_BYTES
    assert calls.results[scan].outcome is ProbeOutcome.output


def test_a_blob_listed_with_size_zero_is_empty_with_no_git_call(tmp_path: Path, calls: Calls) -> None:
    root = _project(tmp_path)
    _write(root, "design/empty.md", b"")
    _commit(root)
    reader = RecheckGit(root)
    snapshot = _snapshot(reader.capture_committed("design"))
    before = len(calls.commands)

    contents = _content(reader, snapshot)

    empty = next(file for file in snapshot.files if file.path == "design/empty.md")
    assert empty.size == 0
    assert contents["design/empty.md"] == b""
    assert [command[-3:-1] for command in calls.commands[before:]] == [["cat-file", "blob"]] * 2
    assert all(probe.max_output_bytes > 0 for probe in calls.limits)


def test_a_read_is_capped_at_the_listed_size_and_a_larger_blob_gives_read_limit(
    tmp_path: Path, calls: Calls
) -> None:
    root = _project(tmp_path)
    reader = RecheckGit(root)
    snapshot = _snapshot(reader.capture_committed("design"))
    notes = next(file for file in snapshot.files if file.path == "design/notes.md")
    smaller = TrackedFile(notes.path, notes.blob, notes.size - 1)

    refusal = _refusal(reader.read(smaller))

    assert refusal.code == READ_LIMIT
    assert calls.limits[-1].max_output_bytes == notes.size - 1


def _fake_git(tmp_path: Path, script: str) -> dict[str, str]:
    """An environment whose `git` is a shell script, with `sleep` and `cat` still on the path."""
    folder = tmp_path / "fake-bin"
    folder.mkdir()
    program = folder / "git"
    program.write_text(f"#!/bin/sh\n{script}\n")
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    return {"PATH": f"{folder}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(tmp_path)}


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def pids_to_end() -> Iterator[list[int]]:
    pids: list[int] = []
    yield pids
    for pid in pids:
        with suppress(ProcessLookupError):
            os.kill(pid, 9)


def _sleeper_pids(folder: Path) -> list[int]:
    return [int(word) for word in (folder / "pids").read_text().split()]


def test_a_git_call_past_the_deadline_gives_read_limit_and_leaves_no_git_child(
    tmp_path: Path, pids_to_end: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    environ = _fake_git(
        tmp_path, f'echo $$ >> "{tmp_path}/pids"\nsleep 300 &\necho $! >> "{tmp_path}/pids"\nwait'
    )
    monkeypatch.setattr(limits, "RECHECK_DEADLINE_S", 0.5)

    refusal = _refusal(RecheckGit(root, environ=environ).capture_staged("design"))

    pids = _sleeper_pids(tmp_path)
    pids_to_end.extend(pids)
    assert refusal.code == READ_LIMIT
    assert "RECHECK_DEADLINE_S" in refusal.message
    assert len(pids) == 2
    assert wait_until(lambda: not any(_alive(pid) for pid in pids), 10)


def test_a_read_past_the_deadline_gives_read_limit_and_leaves_no_git_child(
    tmp_path: Path, pids_to_end: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    snapshot = _snapshot(RecheckGit(root).capture_committed("design"))
    environ = _fake_git(
        tmp_path, f'echo $$ >> "{tmp_path}/pids"\nsleep 300 &\necho $! >> "{tmp_path}/pids"\nwait'
    )
    monkeypatch.setattr(limits, "RECHECK_DEADLINE_S", 0.5)

    refusal = _refusal(RecheckGit(root, environ=environ).read(snapshot.files[0]))

    pids = _sleeper_pids(tmp_path)
    pids_to_end.extend(pids)
    assert refusal.code == READ_LIMIT
    assert wait_until(lambda: not any(_alive(pid) for pid in pids), 10)


def test_a_reader_whose_deadline_has_passed_refuses_every_call_without_running_git(
    tmp_path: Path, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    snapshot = _snapshot(RecheckGit(root).capture_committed("design"))
    monkeypatch.setattr(limits, "RECHECK_DEADLINE_S", 0.001)
    late = RecheckGit(root)
    before = len(calls.commands)
    assert wait_until(lambda: False, 0.05) is False

    refusal = _refusal(late.read(snapshot.files[0]))

    assert refusal.code == READ_LIMIT
    assert "RECHECK_DEADLINE_S" in refusal.message
    assert len(calls.commands) == before


def test_with_git_off_the_path_every_call_gives_git_unavailable_and_no_exception(tmp_path: Path) -> None:
    root = _project(tmp_path)
    snapshot = _snapshot(RecheckGit(root).capture_committed("design"))
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    reader = RecheckGit(root, environ={"PATH": str(empty), "HOME": str(tmp_path)})

    results = [
        reader.capture_staged("design"),
        reader.capture_committed("design"),
        reader.read(snapshot.files[0]),
    ]

    assert [_refusal(result).code for result in results] == [GIT_UNAVAILABLE] * 3


def test_git_that_can_not_be_started_gives_git_unavailable(tmp_path: Path) -> None:
    root = _project(tmp_path)
    environ = _fake_git(tmp_path, "exit 0")
    (tmp_path / "fake-bin" / "git").write_bytes(b"\x00not a program")
    (tmp_path / "fake-bin" / "git").chmod(0o755)

    refusal = _refusal(RecheckGit(root, environ=environ).capture_staged("design"))

    assert refusal.code == GIT_UNAVAILABLE


def test_a_refusal_is_a_finding_with_a_fixed_message(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()

    finding = _refusal(RecheckGit(tmp_path / "plain").capture_staged("design")).finding()

    assert (finding.code, finding.severity.value, finding.subject) == (
        SNAPSHOT_UNAVAILABLE,
        "error",
        "recheck",
    )
    assert str(tmp_path) not in finding.message


def _ends_at_the_entry_cap(calls: Calls, subcommand: str) -> None:
    index = calls.subcommands().index(subcommand)
    assert calls.limits[index].max_stdout_entries == 3 + 1
    assert calls.results[index].outcome is ProbeOutcome.output


def test_a_listing_of_short_names_ends_its_git_child_at_the_entry_past_the_bound(
    tmp_path: Path, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    for name in "abcdefghij":
        _write(root, f"design/{name}", "x")
    _commit(root)
    monkeypatch.setattr(limits, "RECHECK_MAX_MANIFEST_ENTRIES", 3)

    refusal = _refusal(RecheckGit(root).capture_committed("design"))

    assert refusal.code == READ_LIMIT
    assert "RECHECK_MAX_MANIFEST_ENTRIES" in refusal.message
    _ends_at_the_entry_cap(calls, "ls-tree")


def test_the_stray_scan_of_short_names_ends_its_git_child_at_the_entry_past_the_bound(
    tmp_path: Path, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    for name in "abcdefghij":
        _write(root, f"design/{name}", "x")
    monkeypatch.setattr(limits, "RECHECK_MAX_MANIFEST_ENTRIES", 3)

    refusal = _refusal(RecheckGit(root).capture_staged("design"))

    assert refusal.code == READ_LIMIT
    assert "RECHECK_MAX_MANIFEST_ENTRIES" in refusal.message
    _ends_at_the_entry_cap(calls, "ls-files")


def test_a_depth_one_clone_has_an_unknown_baseline_not_none(tmp_path: Path) -> None:
    origin = _project(tmp_path)
    _write(origin, "design/notes.md", "second\n")
    _commit(origin, "second")
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", "--depth", "1", f"file://{origin}", str(clone))

    refusal = _refusal(RecheckGit(clone).capture_committed("design"))

    assert refusal.code == SNAPSHOT_UNAVAILABLE
    assert "the baseline commit is not in this clone (shallow)" in refusal.message
    staged = _snapshot(RecheckGit(clone).capture_staged("design"))
    assert staged.baseline_commit == staged.commit


def test_a_full_clone_of_a_one_commit_repository_still_has_no_baseline(tmp_path: Path) -> None:
    origin = _project(tmp_path)
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", f"file://{origin}", str(clone))

    snapshot = _snapshot(RecheckGit(clone).capture_committed("design"))

    assert snapshot.baseline_commit is None


def test_an_empty_blob_read_without_git_gives_git_unavailable(tmp_path: Path) -> None:
    root = _project(tmp_path)
    reader = RecheckGit(root, environ={"PATH": str(tmp_path / "no-git-here")})

    refusal = _refusal(reader.read(TrackedFile("design/empty.md", "0" * 40, 0)))

    assert refusal.code == GIT_UNAVAILABLE


def test_an_empty_blob_read_past_the_deadline_gives_read_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    monkeypatch.setattr(limits, "RECHECK_DEADLINE_S", 1e-9)
    reader = RecheckGit(root)

    refusal = _refusal(reader.read(TrackedFile("design/empty.md", "0" * 40, 0)))

    assert refusal.code == READ_LIMIT


def test_a_replacement_ref_cannot_change_the_bytes_behind_a_captured_blob(tmp_path: Path) -> None:
    root = _project(tmp_path)
    reader = RecheckGit(root)
    snapshot = _snapshot(reader.capture_committed("design"))
    notes = next(file for file in snapshot.files if file.path == "design/notes.md")
    swapped = (
        subprocess.run(
            ["git", "-C", str(root), "hash-object", "-w", "--stdin"],
            input=b"other\n",
            capture_output=True,
            check=True,
            timeout=_GIT_SECONDS,
        )
        .stdout.decode()
        .strip()
    )
    _git(root, "replace", notes.blob, swapped)

    assert reader.read(notes) == b"notes\n"
