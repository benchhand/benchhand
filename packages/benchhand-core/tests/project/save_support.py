# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Projects, saves and git hooks for the named-save tests (design-v8.7 §5 Named save; bead bhn-gp6tx.9)."""

from __future__ import annotations

import json
import os
import shutil
import signal
import stat
import subprocess
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import pygit2
from benchhand_core.project import named_save
from benchhand_core.project.named_save import Saved, SaveRequest, SaveStopped, save_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.refs import WorktreeState
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import new_ulid
from git_support import LAMP_FDM, git, snapshot
from pause_support import wait_until_ready

H2D_TOML = b"""[h2d]
process = "fdm"
build_volume_mm = [325, 320, 325]
nozzle_mm = [0.4]
hotend_max_c = 350
bed_max_c = 120

[h2d.calibrated]
min_feature_mm = 0.45
"""
BRACKET = {
    "benchhand.toml": '[project]\ntitle = "Bracket"\nunits = "mm"\n\n[machines]\nfdm = "h2d"\n',
    "materials.toml": '[petg]\nname = "PETG"\ndensity_g_cm3 = 1.27\n',
    "spec.md": "A bracket.\n",
    "parts/P-0001/part.toml": (
        'title = "Bracket"\nsupply = "make"\nmaterial = "petg"\nprocess = "fdm"\nmodel = "model.py"\n\n'
        "[parameters]\nwidth = 20.0\n"
    ),
    "parts/P-0001/model.py": "# the bracket's model\n",
}
"""A one-part project, small enough that a save writes few objects."""


@contextmanager
def saving_failed_checks() -> Iterator[None]:
    """Saves as benchhand made them before bead bhn-v9chz: a failed save check is recorded in the version, which is
    made. A project keeps the versions an older benchhand saved so, and every reader of a version must still take
    them."""
    with mock.patch.object(named_save, "_checks_failed", return_value=None):
        yield


@dataclass(frozen=True)
class World:
    """A repository holding the lamp project, committed, and a machine library with the lamp's printer."""

    root: Path
    folder: Path
    library: Path

    def open(self) -> Opened:
        opened = open_project(self.folder)
        assert isinstance(opened, Opened), opened
        return opened

    def save(
        self, message: str = "a save", *, op_id: str | None = None, version: str | None = None
    ) -> Saved | SaveStopped:
        request = SaveRequest(message, op_id or new_ulid(), version=version, library=self.library)
        return save_version(self.open(), request)

    def git(self, *args: str) -> str:
        return git(self.root, *args)

    def site(self, opened: Opened | None = None) -> PlanSite:
        """The plan site of the project, as ``opened`` (or a fresh open) names it."""
        opened = opened or self.open()
        store = find_store(opened.folder)
        assert isinstance(store, Store)
        state = WorktreeState(opened.project_id, opened.worktree_id)
        return PlanSite(store, state, opened.folder, opened.project_path)


def world(
    tmp_path: Path, *, subfolder: str | None = None, lamp: bool = False, source: Path | None = None
) -> World:
    """A repository at ``tmp_path/repo`` with a README outside the project and the bracket project (or the lamp,
    with ``lamp``, or a copy of the project folder ``source``) at its root, or at ``subfolder``, opened once and
    committed on ``main``."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "README.txt").write_text("outside the project\n")
    folder = root if subfolder is None else root / subfolder
    if lamp or source is not None:
        shutil.copytree(
            source or LAMP_FDM, folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__")
        )
    else:
        for path, text in BRACKET.items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_text(text)
    opened = open_project(folder, init=True, adopt_repository=True)
    assert isinstance(opened, Opened), opened
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "first")
    library = tmp_path / "config" / "benchhand"
    library.mkdir(parents=True)
    (library / "machines.toml").write_bytes(H2D_TOML)
    return World(root, folder, library)


def branched(tmp_path: Path, *, lamp: bool = False, subfolder: str | None = None) -> World:
    """:func:`world` with ``[git] branch = "always"`` committed, so a save moves the branch (design-v8.7 §12)."""
    found = world(tmp_path, lamp=lamp, subfolder=subfolder)
    config = found.folder / "benchhand.toml"
    config.write_text(config.read_text() + '\n[git]\nbranch = "always"\n')
    found.git("commit", "-qam", "branch always")
    return found


def index_entries(root: Path, git_dir: Path | None = None) -> dict[str, tuple[str, int]]:
    """Every stage-0 entry of the worktree ``root``'s index (``git_dir``'s for a linked worktree): blob id and
    mode by path."""
    index = pygit2.Index(str((git_dir or root / ".git") / "index"))
    return {str(entry.path): (str(entry.id), entry.mode) for entry in index}


def changed_entries(root: Path, old: str, new: str) -> dict[str, tuple[str, int] | None]:
    """Each path whose entry differs between the commits ``old`` and ``new``, with its entry in ``new`` or None."""
    repo = pygit2.Repository(str(root))
    diff = (
        repo.revparse_single(old).peel(pygit2.Tree).diff_to_tree(repo.revparse_single(new).peel(pygit2.Tree))
    )
    found: dict[str, tuple[str, int] | None] = {}
    for delta in diff.deltas:
        found.setdefault(delta.old_file.path, None)
        if delta.status != pygit2.enums.DeltaStatus.DELETED:
            found[delta.new_file.path] = (str(delta.new_file.id), int(delta.new_file.mode))
    return found


def two_projects(tmp_path: Path, prefix: str) -> tuple[World, World]:
    """Two projects in one repository: A at ``hw/a``, saved from the main worktree under the default prefix, and B
    at ``hw/b`` with ``[git] tag_prefix = prefix``, saved from a linked worktree, so neither save waits on the
    other's project lock or ``HEAD.lock``. Each is opened once in the worktree it saves from."""
    a = world(tmp_path, subfolder="hw/a")
    folder = a.root / "hw" / "b"
    for path, text in BRACKET.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text)
    assert isinstance(open_project(folder, init=True, adopt_repository=True), Opened)
    config = folder / "benchhand.toml"
    config.write_text(config.read_text() + f'\n[git]\ntag_prefix = "{prefix}"\n')
    a.git("add", "-A")
    a.git("commit", "-qm", "b")
    linked = tmp_path / "linked"
    a.git("worktree", "add", "-q", "-b", "side", str(linked))
    b = World(linked, linked / "hw" / "b", a.library)
    assert isinstance(open_project(b.folder, adopt_repository=True), Opened)
    return a, b


def saved(outcome: Saved | SaveStopped) -> Saved:
    assert isinstance(outcome, Saved), outcome
    return outcome


def stopped(outcome: Saved | SaveStopped) -> SaveStopped:
    assert isinstance(outcome, SaveStopped), outcome
    return outcome


def codes(outcome: Saved | SaveStopped) -> list[str]:
    """The code of the refusal, then of each finding of the reply."""
    head = [outcome.finding.code] if isinstance(outcome, SaveStopped) else []
    return [*head, *(finding.code for finding in outcome.findings)]


def tags(root: Path) -> list[str]:
    """Every tag of the repository, by name."""
    return sorted(git(root, "tag", "--list").split())


def locks(root: Path) -> list[str]:
    return [name for name in ("HEAD.lock", "index.lock") if (root / ".git" / name).exists()]


def tokens(root: Path) -> list[str]:
    """Each git lock of the main worktree that holds a benchhand token."""
    return [
        name
        for name in ("HEAD.lock", "index.lock")
        if (root / ".git" / name).is_file() and (root / ".git" / name).read_bytes().startswith(b"benchhand ")
    ]


def worktree_files(root: Path) -> dict[str, str]:
    """Every entry under ``root`` but the git dir, ``.gitignore`` included, by path."""
    return {
        path: digest
        for path, digest in snapshot(root).items()
        if path != ".git" and not path.startswith(".git/")
    }


def usable(root: Path) -> bool:
    """Whether ``git add`` and ``git commit`` succeed at once in ``root``."""
    return (
        run_git(root, "add", "-A").returncode == 0
        and run_git(root, "commit", "--allow-empty", "-qm", "probe").returncode == 0
    )


def pending(root: Path) -> list[str]:
    refs = git(root, "for-each-ref", "--format=%(refname)", "refs/benchhand/").splitlines()
    return [ref for ref in refs if ref.endswith("/pending-save")]


def run_git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git in ``root`` with the test identity; the outcome, which may be a failure."""
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")
    return subprocess.run(
        ["git", "-C", str(root), *identity, *args], capture_output=True, text=True, check=False
    )


class HeldGit:
    """A git command started in the background whose hook ``hook`` blocks until :meth:`release`; :meth:`wait_held`
    returns once the hook runs."""

    def __init__(self, root: Path, hook: str, *args: str) -> None:
        self.signals = root.parent / f"hook-{new_ulid()}"
        self.signals.mkdir()
        hooks = root / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        script = hooks / hook
        ready, go = self.signals / "ready", self.signals / "go"
        body = f'#!/bin/sh\n[ -e "{ready}" ] && exit 0\n: > "{ready}"\nwhile [ ! -e "{go}" ]; do sleep 0.01; done\n'
        if hook == "reference-transaction":
            body = f'#!/bin/sh\n[ "$1" = prepared ] || exit 0\n{body.split(chr(10), 1)[1]}'
        script.write_text(body)
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        identity = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")
        self.process = subprocess.Popen(
            ["git", "-C", str(root), *identity, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.script = script

    def wait_held(self) -> None:
        wait_until_ready(
            self.signals / "ready",
            lambda: self.process.poll() is not None,
            lambda: str(self.process.communicate()),
        )

    def release(self) -> tuple[int, str]:
        """Let the hook end; the command's exit status and stderr."""
        (self.signals / "go").write_bytes(b"")
        _, err = self.process.communicate()
        self.script.unlink()
        shutil.rmtree(self.signals)
        return self.process.returncode, err


class Child:
    """A forked process that runs ``action`` with the pause points ``points`` armed, killed or let finish."""

    def __init__(self, scratch: Path, action: Callable[[], Saved | SaveStopped], points: list[str]) -> None:
        self.pauses = scratch / f"pauses-{new_ulid()}"
        self.pauses.mkdir()
        self._outcome = self.pauses / "outcome.json"
        pid = os.fork()
        if pid == 0:  # the child: run, write the outcome, and leave without any of pytest's cleanup
            status = 0
            try:
                os.environ[PAUSE_DIR] = str(self.pauses)
                os.environ[PAUSE_AT] = ",".join(points)
                self._outcome.write_text(json.dumps({"codes": codes(action())}))
            except BaseException:
                self._outcome.write_text(json.dumps({"error": traceback.format_exc()}))
                status = 1
            finally:
                os._exit(status)
        self.pid = pid

    def wait_for(self, point: str) -> None:
        wait_until_ready(
            signal_file(self.pauses, point, "ready"),
            lambda: bool(os.waitpid(self.pid, os.WNOHANG)[0]),
            lambda: f"the child left before {point}: {self._read()}",
        )

    def release(self, point: str) -> None:
        signal_file(self.pauses, point, "go").write_bytes(b"")

    def kill(self) -> None:
        os.kill(self.pid, signal.SIGKILL)
        os.waitpid(self.pid, 0)
        shutil.rmtree(self.pauses)

    def finish(self) -> dict[str, object]:
        os.waitpid(self.pid, 0)
        outcome = self._read()
        shutil.rmtree(self.pauses)
        assert "error" not in outcome, outcome["error"]
        return outcome

    def _read(self) -> dict[str, object]:
        return json.loads(self._outcome.read_text()) if self._outcome.exists() else {}


def killed_at(scratch: Path, action: Callable[[], Saved | SaveStopped], point: str) -> None:
    """Run ``action`` in a child and kill it at ``point``."""
    child = Child(scratch, action, [point])
    child.wait_for(point)
    child.kill()


def drop_from_version(root: Path, tag: str, path: str) -> None:
    """Point the version tag ``tag`` at a copy of its version commit whose tree lacks ``path``, by a tag object that
    is the old one's bytes with only its target changed, so the tag message and the manifest stay as the save wrote
    them: a version damaged as an ordinary git rewrite could leave it."""
    repo = pygit2.Repository(str(root))
    name = f"refs/tags/{tag}"
    old = repo.references[name].target
    commit = repo[old].peel(pygit2.Commit)
    index = pygit2.Index()
    index.read_tree(commit.tree)
    index.remove(path)
    tree = index.write_tree(repo)
    copy = repo.create_commit(None, commit.author, commit.committer, commit.message, tree, commit.parent_ids)
    kind, data = repo.odb.read(old)
    assert kind == pygit2.enums.ObjectType.TAG
    retagged = repo.odb.write(
        kind, data.replace(f"object {commit.id}\n".encode(), f"object {copy}\n".encode(), 1)
    )
    repo.references.create(name, retagged, force=True)


def tree_entry(repo: pygit2.Repository, commit: str, path: str) -> tuple[str, int] | None:
    """The blob id and mode at ``path`` in ``commit``'s tree, or None."""
    tree = repo.revparse_single(commit).peel(pygit2.Tree)
    try:
        entry = tree[path]
    except KeyError:
        return None
    return str(entry.id), entry.filemode
