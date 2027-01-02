# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A draft of a folder that no longer holds what was opened (design-v8.7 §5 Draft; M5.1, bead bhn-dvcjf.1).

Linked worktree A is opened, then moved, and worktree B is added at A's old folder, opened and edited. The
barrier cases make that move at one point of :func:`~benchhand_core.project.drafts.take_draft`: while it waits for
the project lock, or once it holds the lock and checked the folder, before its capture. Either way the draft
refuses with ``project.stale_open``, and no ref changes."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_core.project import drafts
from benchhand_core.project.capture import Captured
from benchhand_core.project.drafts import Drafted, take_draft
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from git_support import git, plain_git, refs, repository

__all__ = ["plain_git"]  # the autouse fixture, imported so pytest finds it


@dataclass
class _Linked:
    """A repository whose linked worktree A at ``folder`` is opened as ``opened``; ``before`` is every ref once B
    replaced A, set by :meth:`replace`."""

    tmp_path: Path
    primary: Path
    folder: Path
    opened: Opened
    before: list[str] | None = None

    def replace(self, *, open_b: bool = True) -> None:
        """Move A away and add worktree B at its folder, edited and, when ``open_b``, opened: an open waits for
        the project lock, which a draft's capture holds."""
        git(self.primary, "worktree", "move", str(self.folder), str(self.tmp_path / "a-moved"))
        git(self.primary, "worktree", "add", "-q", "--detach", str(self.folder))
        if open_b:
            other = open_project(self.folder)
            assert isinstance(other, Opened), other
            assert other.worktree_id != self.opened.worktree_id
        (self.folder / "spec.md").write_bytes(b"# B, not A\n")
        self.before = refs(self.primary)


def _linked(tmp_path: Path) -> _Linked:
    """A project committed on main, and linked worktree A opened and drafted once."""
    primary = repository(tmp_path / "project")
    assert isinstance(open_project(primary, init=True), Opened)
    git(primary, "add", "-A")
    git(primary, "commit", "-q", "-m", "project")
    folder = tmp_path / "a"
    git(primary, "worktree", "add", "-q", "--detach", str(folder))
    opened = open_project(folder)
    assert isinstance(opened, Opened), opened
    (folder / "spec.md").write_bytes(b"# A\n")
    drafted = take_draft(opened)
    assert isinstance(drafted, Drafted) and drafted.draft is not None, drafted
    (folder / "spec.md").write_bytes(b"# A, edited\n")
    return _Linked(tmp_path, primary, folder, opened)


def _assert_stale(linked: _Linked, outcome: Drafted | Finding) -> None:
    assert isinstance(outcome, Finding) and outcome.code == "project.stale_open", outcome
    assert linked.before is not None
    assert refs(linked.primary) == linked.before


def test_a_worktree_replaced_while_the_draft_waits_for_the_lock_drafts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    linked = _linked(tmp_path)
    locked = drafts.hold_store_lock

    @contextlib.contextmanager
    def replaced_then_locked(common_dir: Path, project_id: str) -> Iterator[None]:
        linked.replace()
        with locked(common_dir, project_id):
            yield

    monkeypatch.setattr(drafts, "hold_store_lock", replaced_then_locked)

    _assert_stale(linked, take_draft(linked.opened))


def test_a_worktree_replaced_once_the_draft_holds_the_lock_drafts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The move comes after the draft's checks under the lock and before its capture, which reads B's files: the
    check right before it publishes the head refuses them."""
    linked = _linked(tmp_path)
    captured = drafts.capture

    def replace_then_capture(*args: object, **named: object) -> Captured | Finding:
        linked.replace(open_b=False)
        return captured(*args, **named)  # type: ignore[arg-type]

    monkeypatch.setattr(drafts, "capture", replace_then_capture)

    _assert_stale(linked, take_draft(linked.opened))


def _project(tmp_path: Path) -> tuple[Path, Opened]:
    folder = repository(tmp_path / "project")
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened), opened
    return folder, opened


def test_a_config_that_names_another_project_drafts_nothing_whatever_else_it_holds(tmp_path: Path) -> None:
    """The config names another valid project id, and a ``[source]`` table the contract refuses: the settings as
    a whole don't load, and the id still makes it another project."""
    folder, opened = _project(tmp_path)
    (folder / "benchhand.toml").write_text(f'[project]\nid = "{new_ulid()}"\n\n[source]\nextra = 5\n')
    before = refs(folder)

    outcome = take_draft(opened)

    assert isinstance(outcome, Finding) and outcome.code == "project.stale_open", outcome
    assert refs(folder) == before


def test_a_config_that_isn_t_toml_is_drafted_as_it_is(tmp_path: Path) -> None:
    folder, opened = _project(tmp_path)
    data = f'[project]\nid = "{new_ulid()}"\n[unclosed\n'.encode()
    (folder / "benchhand.toml").write_bytes(data)

    drafted = take_draft(opened)

    assert isinstance(drafted, Drafted) and drafted.draft is not None, drafted
    assert git(folder, "cat-file", "blob", f"{drafted.draft}:benchhand.toml") == data.decode().strip()
