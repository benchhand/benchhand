# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""WB19: a restore that adds, deletes and replaces a file, killed at each of them (design-v8.7 §5 Write plans, §14
second table; bead bhn-gp6tx.11) [FI-3].

D holds d (Ed, mode 0600) and e (Ee, mode 0600) and no c; T holds an executable c (Tc), no d, and e as Te. The
plan runs d, e, then c. A deletion ends after its checked displacement, an addition installs by ``link()`` at the
mode the plan recorded, and a name an editor creates during a replay, before the install, is ``write.conflict``."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay
from git_support import plain_git_env

from .plan_support import Child, site_at
from .restore_support import Restorable, build, clone, copy_of, killed_at, restore_slots, umask

_D, _E, _C = "lib/a_deleted.py", "lib/b_replaced.py", "lib/c_added.py"
_ED, _EE = b"# d as the user has it\n", b"# e as the user has it\n"
_TE, _TC = b"# e as saved\n", b"# c as saved\n"
_MADE_C, _MADE_D = b"# c as an editor made it\n", b"# d as an editor made it\n"


def _saved_state(folder: Path) -> None:
    (folder / "lib").mkdir()
    (folder / _C).write_bytes(_TC)
    os.chmod(folder / _C, 0o755)
    (folder / _E).write_bytes(_TE)


@pytest.fixture(scope="module")
def additions(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Restorable]:
    with pytest.MonkeyPatch.context() as patch:
        plain_git_env(patch)
        project = build(tmp_path_factory.mktemp("additions"), _saved_state)
    folder = project.folder
    (folder / _C).unlink()
    for path, data in ((_D, _ED), (_E, _EE)):
        (folder / path).write_bytes(data)
        os.chmod(folder / path, 0o600)
    yield project


@pytest.fixture
def project(additions: Restorable, tmp_path: Path) -> Restorable:
    return clone(additions, tmp_path / "project")


def _mode(folder: Path, path: str) -> int:
    return stat.S_IMODE((folder / path).stat().st_mode)


def _finished(outcome: object) -> None:
    assert isinstance(outcome, Replayed) and outcome.finished, outcome


def test_wb19_killed_after_the_deletion_resume_leaves_it_absent_and_abort_puts_it_back(
    project: Restorable,
) -> None:
    killed_at(project, f"displaced({_D})")
    aborted = copy_of(project, "aborted")

    _finished(replay(site_at(project.folder), RESUME))
    _finished(replay(site_at(aborted.folder), ABORT))

    assert not os.path.lexists(project.folder / _D)
    assert (_D, _ED) in restore_slots(project.folder)
    assert ((aborted.folder / _D).read_bytes(), _mode(aborted.folder, _D)) == (_ED, 0o600)


def test_wb19_killed_after_the_replacement_is_displaced_resume_installs_te_at_the_captured_mode(
    project: Restorable,
) -> None:
    killed_at(project, f"displaced({_E})")

    _finished(replay(site_at(project.folder), RESUME))

    assert ((project.folder / _E).read_bytes(), _mode(project.folder, _E)) == (_TE, 0o600)


def test_wb19_killed_after_the_addition_resume_keeps_it_executable_and_abort_moves_it_to_a_slot(
    project: Restorable,
) -> None:
    killed_at(project, f"installed({_C})")
    aborted = copy_of(project, "aborted")

    _finished(replay(site_at(project.folder), RESUME))
    _finished(replay(site_at(aborted.folder), ABORT))

    assert ((project.folder / _C).read_bytes(), _mode(project.folder, _C)) == (_TC, 0o755 & ~umask())
    assert not os.path.lexists(aborted.folder / _C)
    assert (_C, _TC) in restore_slots(aborted.folder)


@pytest.mark.parametrize(
    ("direction", "path", "made"),
    [(RESUME, _C, _MADE_C), (ABORT, _D, _MADE_D)],
    ids=["resume-adds", "abort-restores"],
)
def test_wb19_a_name_an_editor_creates_during_a_replay_is_a_conflict_and_keeps_the_editors_bytes(
    project: Restorable, direction: str, path: str, made: bytes
) -> None:
    killed_at(project, f"displaced({_D})")
    point = f"classified({path})"
    child = Child(project.folder, lambda site: replay(site, direction), [point])
    child.wait_for(point)
    (project.folder / path).write_bytes(made)
    child.release(point)

    outcome = child.finish()

    assert outcome == {"codes": [["write.conflict", path]], "finished": False}
    assert (project.folder / path).read_bytes() == made
