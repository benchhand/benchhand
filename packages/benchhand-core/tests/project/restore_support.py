# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The restore fixture and its kill helpers (design-v8.7 §5 Restore, §14 M2.10; bead bhn-gp6tx.11).

The fixture is the named-save bracket (``save_support``) with a version T saved holding Ta and Tb at
``parts/P-0001/model.py`` (a) and ``spec.md`` (b), then Ea and Eb written over them on disk, so a restore to T has a
two-path plan: a, then b. A module builds it once and each test works on its own copy, git dir included. A kill
runs the restore in a forked child (``plan_support.Child``) and stops it with ``SIGKILL`` at a pause point."""

from __future__ import annotations

import hashlib
import os
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.project.plan import Replayed
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.restore import restore_version
from benchhand_core.project.ulid import new_ulid
from git_support import git, plain_git_env

from .plan_support import Child, slots
from .save_support import World, saved, world

A = "parts/P-0001/model.py"
B = "spec.md"
TA, TB = b"# the bracket's model, as saved\n", b"A bracket, as saved.\n"
EA, EB = b"# the bracket's model, edited\n", b"A bracket, edited.\n"
NA = b"# the bracket's model, as an editor saved it\n"


def restore_slots(folder: Path) -> list[tuple[str, bytes]]:
    """Each slot of a restore's plan, its path and its bytes; an open's own one-path write has slots too."""
    return [
        (slot.record.path, slot.file.read_bytes())
        for slot in slots(folder)
        if slot.record.plan_kind.value == "restore"
    ]


@dataclass(frozen=True)
class Restorable:
    """A project with a saved version: its world, the version's name and its commit T, and the draft-free bytes
    on disk that the next restore starts from."""

    world: World
    version: str
    t: str

    @property
    def folder(self) -> Path:
        return self.world.folder

    def open(self) -> Opened:
        return self.world.open()

    def restore(self, op_id: str | None = None) -> Replayed | Finding:
        return restore_version(self.open(), self.version, op_id or new_ulid())


def build(
    root: Path, edit: Callable[[Path], None] | None = None, *, subfolder: str | None = None
) -> Restorable:
    """The bracket at ``root/repo``, or at ``subfolder`` in it, saved with Ta and Tb as T, then Ea and Eb on disk;
    ``edit`` changes the folder further before the save."""
    project = world(root, subfolder=subfolder)
    _write(project.folder, {A: TA, B: TB})
    if edit is not None:
        edit(project.folder)
    version = saved(project.save("the version to restore"))
    _write(project.folder, {A: EA, B: EB})
    return Restorable(project, version.version, str(version.version_commit))


def clone(template: Restorable, root: Path) -> Restorable:
    """A copy of ``template``'s repository and machine library under ``root``."""
    shutil.copytree(template.world.root.parent, root, symlinks=True)
    folder = root / "repo" / template.folder.relative_to(template.world.root)
    world_copy = World(root / "repo", folder, root / "config" / "benchhand")
    return Restorable(world_copy, template.version, template.t)


def copy_of(project: Restorable, name: str) -> Restorable:
    """A copy of the project's repository beside its own, for a replay in one copy and another in a second."""
    return clone(project, project.world.root.parent.parent / name)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Restorable]:
    with pytest.MonkeyPatch.context() as patch:
        plain_git_env(patch)
        yield build(tmp_path_factory.mktemp("template"))


@pytest.fixture
def project(template: Restorable, tmp_path: Path) -> Restorable:
    return clone(template, tmp_path / "project")


def _write(folder: Path, contents: dict[str, bytes]) -> None:
    for path, data in contents.items():
        (folder / path).write_bytes(data)


def files(folder: Path, paths: tuple[str, ...] = (A, B)) -> dict[str, bytes | None]:
    return {path: (folder / path).read_bytes() if (folder / path).exists() else None for path in paths}


def inodes(folder: Path, paths: tuple[str, ...] = (A, B)) -> dict[str, int | None]:
    return {path: (folder / path).stat().st_ino if (folder / path).exists() else None for path in paths}


def checkout(root: Path) -> tuple[bytes, str, str]:
    """Git's ``HEAD`` file, the commit it resolves to, and the sha256 of the index file."""
    git_dir = root / ".git"
    return (
        (git_dir / "HEAD").read_bytes(),
        git(root, "rev-parse", "HEAD").strip(),
        hashlib.sha256((git_dir / "index").read_bytes()).hexdigest(),
    )


def restoring(version: str, op_id: str) -> Callable[[PlanSite], Replayed | Finding]:
    """A child's action: ``version.restore`` of ``version`` under ``op_id``, on the folder the child opens."""

    def action(site: PlanSite) -> Replayed | Finding:
        opened = inspect_project(site.folder)
        assert isinstance(opened, Opened), opened
        return restore_version(opened, version, op_id)

    return action


def killed_at(project: Restorable, point: str, op_id: str | None = None) -> str:
    """Run the restore in a child, kill it at ``point``, and give its ``op_id``."""
    op_id = op_id or new_ulid()
    child = Child(project.folder, restoring(project.version, op_id), [point])
    child.wait_for(point)
    child.kill()
    return op_id


def ulid_at(ms: int) -> str:
    """A ULID made at the time ``ms``, with a fixed random part."""
    crockford = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    value = ms << 80 | 0x1234
    return "".join(crockford[(value >> shift) & 31] for shift in range(125, -1, -5))


def umask() -> int:
    current = os.umask(0o077)
    os.umask(current)
    return current
