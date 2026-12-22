# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Open and init a project folder (design-v8.7 §§1, 5 Open; bead bhn-yxm1r.6).

:func:`open_project` runs Open's first two steps and, of step 3, the report of ``<W>/intent``: an interrupted write
plan is ``write.interrupted``, a warning of the open, and an intent whose format this benchhand doesn't read refuses
the open with ``store.format_unknown``, before anything is written (bead bhn-gp6tx.2) [C-40]. The rest of step 3
lands with the beads that write what it recovers (M2.2b, M2.8, M2.10). Each step below runs under the folder lock
(:func:`~benchhand_core.storage.lock.hold_folder_lock`), a ``flock`` on the folder itself that writes nothing, so two
opens of one folder that start before it has an id or a repository settle on one id.

1. **Refusals before any write.** A folder that holds the prototype's layout, a ``design/`` tree or
   ``.benchhand/sealed/``, is ``project.old_layout``, with or without ``init`` and whether or not it also holds a
   v8 project [C-33]. A repository libgit2 can't open, and a bare one, is ``git.unsupported_repo``. A folder path
   the ``store/location`` contract can't record is ``project.location_invalid``, and a folder whose tracked paths
   sparse checkout keeps out of the worktree is ``git.sparse_checkout`` (design-v8.7 §1).
2. **The project id.** ``[project] id`` in ``benchhand.toml``. When the file is absent, this worktree's location
   ref that names the folder gives it [C-14]: Open then takes that project's lock, when its file exists, and
   ``init`` is refused with ``project.pending_recovery``, so an init never writes a new id over a pending
   recovery. Two such refs are ``project.location_ambiguous``, before any lock. With no id from either, ``init``
   makes one and anything else is ``project.not_found``. A project this worktree records in another folder is
   ``project.moved``, naming both, before any write.
3. **The repository.** With no repository holding the folder, Open creates one with an unborn ``main`` and sets
   ``[git] branch = "always"``. A repository whose root lies above the folder is adopted only once the user says
   so (design-v8.7 §1; ADR-0032, decision 5): the first open of the folder in a worktree without
   ``adopt_repository`` is ``git.enclosing_repo``, naming the root, before any write. The answer is worktree state,
   recorded by the open it lets through: ``<W>/location``, which that open creates, so a later open in the same
   worktree goes on without asking, and another worktree or clone asks once for itself.
4. **Under the store lock** (:func:`~benchhand_core.storage.lock.hold_store_lock`): the worktree id, written on the
   first open, then ``<W>/location``, checked again for ``project.moved``. Only then does ``init`` write
   ``benchhand.toml``, and the first open create the location.

:func:`inspect_project` runs the same checks and writes nothing, for a reader such as ``flow.guide``.

STUB(M2.2b): the ``benchhand.toml`` edits use ``write_new`` and ``write_atomic`` until M2.2b's one-path write."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.project import store as stores
from benchhand_core.project.edit import set_key
from benchhand_core.project.plan import interrupted
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.read import read_text
from benchhand_core.project.refs import WorktreeState
from benchhand_core.project.settings import CONFIG_FILE, load_project_settings
from benchhand_core.project.store import Store
from benchhand_core.storage.atomic import write_atomic, write_new
from benchhand_core.storage.lock import (
    StorageBusyError,
    hold_existing_store_lock,
    hold_folder_lock,
    hold_store_lock,
)

__all__ = [
    "ENCLOSING_REPO",
    "FOLDER_MISSING",
    "LOCATION_AMBIGUOUS",
    "MOVED",
    "NOT_FOUND",
    "NOT_OPENED",
    "OLD_LAYOUT",
    "PENDING_RECOVERY",
    "SPARSE_CHECKOUT",
    "Opened",
    "Refused",
    "inspect_project",
    "open_project",
]

OLD_LAYOUT = "project.old_layout"
MOVED = "project.moved"
PENDING_RECOVERY = "project.pending_recovery"
NOT_FOUND = "project.not_found"
NOT_OPENED = "project.not_opened"
FOLDER_MISSING = "project.folder_missing"
LOCATION_AMBIGUOUS = "project.location_ambiguous"
SPARSE_CHECKOUT = "git.sparse_checkout"
ENCLOSING_REPO = "git.enclosing_repo"

OLD_LAYOUT_MARKERS = ("design", ".benchhand/sealed")
"""The prototype's layout: its record tree and its sealed store (``docs/adr/0032-git-store-and-project-format.md``)."""
BRANCH_ALWAYS = "always"
ROOT_PATH = "."


@dataclass(frozen=True)
class Opened:
    """An open project: its folder, resolved, its id, this worktree's id, and the folder's path relative to the
    worktree root as ``<W>/location`` records it. ``created_repo`` and ``initialised`` say what this open wrote
    besides the worktree id and the location."""

    folder: Path
    project_id: str
    worktree_id: str
    project_path: str
    stage: str | None = None
    created_repo: bool = False
    initialised: bool = False
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class Refused:
    """An open that stopped, with its finding. ``next_arguments`` is the ``project.open`` call that goes on from
    here, when one does; with none, nothing a tool call does fixes it."""

    finding: Finding
    next_arguments: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class _Examined:
    """What the checks before any write found: the store, or None with no repository; the project id, or None for
    an init that makes one; the folder's path in the worktree; and whether ``benchhand.toml`` is there."""

    folder: Path
    store: Store | None
    project_id: str | None
    project_path: str
    settings_present: bool
    stage: str | None


def _finding(code: str, message: str, *, path: str | None = None, subject: str = "project") -> Finding:
    if path is None:
        return Finding(code=code, severity=Severity.error, message=message, subject=subject)
    return Finding(code=code, severity=Severity.error, message=message, path=path, subject=subject)


def _old_layout(folder: Path) -> Refused | None:
    found = [marker for marker in OLD_LAYOUT_MARKERS if os.path.lexists(folder / marker)]
    if not found:
        return None
    names = " and ".join(f"{name}/" for name in found)
    message = (
        f"this folder holds the prototype's layout ({names}), which benchhand no longer opens; "
        "there is no importer, so start a new project in another folder"
    )
    return Refused(_finding(OLD_LAYOUT, message, path=found[0]))


def _project_path(folder: Path, store: Store) -> str | Refused:
    try:
        relative = folder.relative_to(store.workdir)
    except ValueError:
        message = "this folder isn't inside the worktree of the git repository that holds it"
        return Refused(_finding(stores.UNSUPPORTED_REPO, message, subject="repository"))
    return relative.as_posix() if relative.parts else ROOT_PATH


def _examine(folder: Path) -> _Examined | Refused:
    """The checks before any write: the folder, the layout, the repository, the location, sparse checkout and the
    settings."""
    if not folder.is_dir():
        return Refused(_finding(FOLDER_MISSING, "the project folder doesn't exist or isn't a folder"))
    if (old := _old_layout(folder)) is not None:
        return old
    store = stores.find_store(folder)
    if isinstance(store, Finding):
        return Refused(store)
    project_path = ROOT_PATH if store is None else _project_path(folder, store)
    if isinstance(project_path, Refused):
        return project_path
    if (refused := _unrecordable(store, project_path)) is not None:
        return refused
    present = os.path.lexists(folder / CONFIG_FILE)
    loaded = load_project_settings(folder)
    if loaded.findings:
        return Refused(loaded.findings[0])
    model = loaded.model
    project_id = None if model is None or model.project is None else model.project.id
    stage = None if model is None or model.flow is None else model.flow.stage
    return _Examined(folder, store, project_id, project_path, present, stage)


def _unrecordable(store: Store | None, project_path: str) -> Refused | None:
    """A folder whose location the ``store/location`` contract can't record, or whose tracked files sparse checkout
    keeps out of this worktree (design-v8.7 §1), refused before anything is written."""
    if (invalid := stores.check_location(project_path)) is not None:
        return Refused(invalid)
    hidden = [] if store is None else stores.sparse_hidden(store, project_path)
    if not hidden:
        return None
    message = (
        f"sparse checkout keeps {len(hidden)} of this folder's tracked paths, such as {hidden[0]}, out of this "
        "worktree, so benchhand would see the project's source as deleted; widen the sparse checkout to the whole "
        "folder, or turn it off"
    )
    return Refused(_finding(SPARSE_CHECKOUT, message, subject="repository"))


def _displaced(examined: _Examined, *, init: bool) -> str | Refused | None:
    """With ``benchhand.toml`` absent, the project id that this worktree's location ref of the folder gives
    [C-14]; ``init`` there is ``project.pending_recovery``, and two refs that name the folder are
    ``project.location_ambiguous``. None when no ref names the folder."""
    store = examined.store
    if examined.settings_present or store is None:
        return None
    worktree_id = stores.read_worktree_id(store)
    if not isinstance(worktree_id, str):
        return None if worktree_id is None else Refused(worktree_id)
    found = stores.find_locations(store, worktree_id, examined.project_path)
    if len(found) > 1:
        message = (
            f"benchhand.toml is missing, and this worktree records projects {', '.join(found)} in this folder, so "
            "which one to recover is unknown; put back the benchhand.toml of the one this folder holds"
        )
        return Refused(_finding(LOCATION_AMBIGUOUS, message))
    project_id = found[0] if found else None
    if project_id is not None and init:
        message = (
            f"benchhand.toml is missing while this worktree's record of project {project_id} names this folder, "
            "so a write that replaces it is pending; open the folder without init to recover it"
        )
        return Refused(_finding(PENDING_RECOVERY, message), {"folder": str(examined.folder)})
    return project_id


NO_PROJECT_ID = "benchhand.toml has no [project] id, so this folder isn't a project yet"
"""``project.not_found`` of a folder whose ``benchhand.toml`` is there but names no project id."""
NO_PROJECT_FILE = "this folder has no benchhand.toml, so it holds no project"
"""``project.not_found`` of a folder with no ``benchhand.toml``."""


def _not_found(folder: Path, *, settings_present: bool) -> Refused:
    """``project.not_found``, its text telling a ``benchhand.toml`` with no ``[project] id`` from no file at all,
    with the ``init`` call that makes the project as its next action."""
    message = NO_PROJECT_ID if settings_present else NO_PROJECT_FILE
    return Refused(_finding(NOT_FOUND, message, path=CONFIG_FILE), {"folder": str(folder), "init": True})


def _resolved(folder: Path) -> Path:
    return Path(os.path.realpath(folder))


def open_project(folder: Path, *, init: bool = False, adopt_repository: bool = False) -> Opened | Refused:
    """Open the project in ``folder``, an absolute path, and with ``init`` create it when the folder holds none.
    ``adopt_repository`` is the user's confirmation that a repository whose root lies above the folder holds the
    project. A refusal writes nothing.

    Every open of one folder runs under the folder lock (:func:`~benchhand_core.storage.lock.hold_folder_lock`),
    from reading ``benchhand.toml`` to publishing the location, so two first inits agree on one id: the second
    reads the id the first wrote and opens it. Two location refs that name the folder are refused before that lock
    too, so the refusal never waits on another open."""
    folder = _resolved(folder)
    if not folder.is_dir():
        return Refused(_finding(FOLDER_MISSING, "the project folder doesn't exist or isn't a folder"))
    if (ambiguous := _ambiguous(folder)) is not None:
        return ambiguous
    try:
        with hold_folder_lock(folder):
            return _open_examined(folder, init=init, adopt_repository=adopt_repository)
    except StorageBusyError as busy:
        return Refused(busy.finding())


def _ambiguous(folder: Path) -> Refused | None:
    """``project.location_ambiguous``, read before the folder lock: the refs come from earlier opens, so no open
    running now makes it. Anything else the read finds is left to the checks under the lock, which a first open
    running now can change."""
    examined = _examine(folder)
    if isinstance(examined, Refused) or examined.project_id is not None:
        return None
    displaced = _displaced(examined, init=False)
    if isinstance(displaced, Refused) and displaced.finding.code == LOCATION_AMBIGUOUS:
        return displaced
    return None


def _open_examined(folder: Path, *, init: bool, adopt_repository: bool) -> Opened | Refused:
    examined = _examine(folder)
    if isinstance(examined, Refused):
        return examined
    location = _checked(examined, init=init)
    if isinstance(location, Refused):
        return location
    if location is None and not adopt_repository and (asked := _enclosing(examined, init=init)) is not None:
        return asked
    return _open(examined, init=init)


def _checked(examined: _Examined, *, init: bool) -> str | Refused | None:
    """The folder this worktree's location ref of the project records, None when there is none yet, or the
    refusal that comes before any write: a pending recovery, no project, or a copy."""
    if examined.project_id is None:
        displaced = _displaced(examined, init=init)
        if isinstance(displaced, Refused):
            return displaced
        if displaced is not None:
            return _pending_recovery(examined, displaced)
        return None if init else _not_found(examined.folder, settings_present=examined.settings_present)
    if examined.store is None:
        return None
    # A copy is refused before anything is written, the store lock's file included; _open checks again under the
    # lock.
    seen = _recorded(examined.store, examined.project_id)
    if isinstance(seen, Refused):
        return seen
    if seen.location is not None and seen.location != examined.project_path:
        return _moved(examined.store, seen.location, examined.folder)
    return seen.location


def _enclosing(examined: _Examined, *, init: bool) -> Refused | None:
    """``git.enclosing_repo`` when the repository that holds the folder has its root above it, with the call that
    confirms it as the next one (design-v8.7 §1; ADR-0032, decision 5); None for a folder at the root, or with no
    repository yet."""
    store = examined.store
    if store is None or examined.project_path == ROOT_PATH:
        return None
    message = (
        f"the git repository that holds this folder has its root at {store.workdir}, above this folder; benchhand "
        "keeps the project's history in it, so confirm that this repository is the one to use: open the folder "
        "again with adopt_repository"
    )
    finding = Finding(
        code=ENCLOSING_REPO,
        severity=Severity.error,
        message=message,
        host_path=str(store.workdir),
        subject="repository",
    )
    arguments: dict[str, Any] = {"folder": str(examined.folder), "adopt_repository": True}
    if init:
        arguments["init"] = True
    return Refused(finding, arguments)


@dataclass(frozen=True)
class _Recorded:
    """This worktree's id and the folder its location ref of a project records, each None while absent."""

    worktree_id: str | None
    location: str | None


def _recorded(store: Store, project_id: str) -> _Recorded | Refused:
    """What this worktree records of project ``project_id``, read without writing."""
    worktree_id = stores.read_worktree_id(store)
    if isinstance(worktree_id, Finding):
        return Refused(worktree_id)
    if worktree_id is None:
        return _Recorded(None, None)
    location = stores.read_location(store, stores.location_ref(project_id, worktree_id))
    if isinstance(location, Finding):
        return Refused(location)
    return _Recorded(worktree_id, location)


def _pending_recovery(examined: _Examined, project_id: str) -> Refused:
    """Take the lock of the project that the location ref names, as recovery does, only when its file exists, so
    the refusal creates nothing. STUB(M2.2b): M2.2b's recovery puts ``benchhand.toml`` back under it, taking the
    lock as every write does; until then the open stops here, having written nothing."""
    assert examined.store is not None
    with hold_existing_store_lock(examined.store.common_dir, project_id):
        pass
    message = (
        f"benchhand.toml is missing while this worktree's record of project {project_id} names this folder, "
        "so a write that replaces it is pending, and this benchhand can't recover it yet; put benchhand.toml back"
    )
    return Refused(_finding(PENDING_RECOVERY, message))


def _open(examined: _Examined, *, init: bool) -> Opened | Refused:
    store = examined.store
    created_repo = store is None
    if store is None:
        store = stores.create_store(examined.folder)
    project_id = examined.project_id or stores.new_ulid()
    with hold_store_lock(store.common_dir, project_id):
        worktree_id = stores.ensure_worktree_id(store)
        if isinstance(worktree_id, Finding):
            return Refused(worktree_id)
        ref = stores.location_ref(project_id, worktree_id)
        recorded = stores.read_location(store, ref)
        if isinstance(recorded, Finding):
            return Refused(recorded)
        if recorded is not None and recorded != examined.project_path:
            return _moved(store, recorded, examined.folder)
        site = PlanSite(store, WorktreeState(project_id, worktree_id), examined.folder, examined.project_path)
        pending = interrupted(site)
        if pending is not None and pending.severity == Severity.error:
            return Refused(pending)
        edited = _write_settings(examined, project_id if examined.project_id is None else None, created_repo)
        if isinstance(edited, Finding):
            return Refused(edited)
        if recorded is None:
            stores.create_location(store, ref, examined.project_path)
    return Opened(
        examined.folder,
        project_id,
        worktree_id,
        examined.project_path,
        examined.stage,
        created_repo=created_repo,
        initialised=examined.project_id is None,
        findings=() if pending is None else (pending,),
    )


def _moved(store: Store, recorded: str, folder: Path) -> Refused:
    original = store.workdir if recorded == ROOT_PATH else store.workdir / recorded
    message = (
        f"this worktree's project lives in {original}, and this folder, {folder}, holds a copy of it; open the "
        "original folder, or give this copy its own project id"
    )
    return Refused(_finding(MOVED, message))


def _write_settings(examined: _Examined, new_id: str | None, created_repo: bool) -> None | Finding:
    """Write ``[project] id`` for an init and ``[git] branch = "always"`` in a repository this open created, each
    an edit that leaves every other byte of ``benchhand.toml`` as it was."""
    edits: list[tuple[list[str | int], str]] = []
    if new_id is not None:
        edits.append((["project", "id"], new_id))
    if created_repo:
        edits.append((["git", "branch"], BRANCH_ALWAYS))
    if not edits:
        return None
    text = read_text(examined.folder, CONFIG_FILE) if examined.settings_present else ""
    if isinstance(text, Finding):
        return text
    for keys, value in edits:
        edited = set_key(CONFIG_FILE, text, keys, value)
        if isinstance(edited, Finding):
            return edited
        text = edited
    path = examined.folder / CONFIG_FILE
    if examined.settings_present:
        write_atomic(path, text.encode())
    else:
        write_new(path, text.encode())
    return None


def inspect_project(folder: Path) -> Opened | Refused:
    """What :func:`open_project` would open in ``folder``, written by an earlier open, with nothing written: a
    folder no open has recorded in this worktree yet is ``project.not_opened``, with the open call that records it.
    """
    folder = _resolved(folder)
    examined = _examine(folder)
    if isinstance(examined, Refused):
        return examined
    store = examined.store
    if examined.project_id is None:
        displaced = _displaced(examined, init=False)
        if isinstance(displaced, str):
            return _pending_recovery_unlocked(displaced)
        return displaced or _not_found(folder, settings_present=examined.settings_present)
    seen = _Recorded(None, None) if store is None else _recorded(store, examined.project_id)
    if isinstance(seen, Refused):
        return seen
    if store is None or seen.worktree_id is None or seen.location is None:
        if store is not None and (asked := _enclosing(examined, init=False)) is not None:
            return asked
        message = "this folder's project isn't opened in this worktree yet"
        return Refused(_finding(NOT_OPENED, message), {"folder": str(folder)})
    if seen.location != examined.project_path:
        return _moved(store, seen.location, folder)
    return Opened(folder, examined.project_id, seen.worktree_id, examined.project_path, examined.stage)


def _pending_recovery_unlocked(project_id: str) -> Refused:
    message = (
        f"benchhand.toml is missing while this worktree's record of project {project_id} names this folder, "
        "so a write that replaces it is pending"
    )
    return Refused(_finding(PENDING_RECOVERY, message))
