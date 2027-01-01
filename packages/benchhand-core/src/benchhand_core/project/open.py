# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Open and init a project folder (design-v8.7 §§1, 5 Open; bead bhn-yxm1r.6).

:func:`open_project` runs Open's first two steps and, of step 3, the report of ``<W>/intent``: an interrupted write
plan is ``write.interrupted``, a warning of the open, and an intent whose format this benchhand doesn't read refuses
the open with ``store.format_unknown``, before anything is written (bead bhn-gp6tx.2) [C-40]; then each one-path write
that a kill left is recovered (bead bhn-gp6tx.3), and then a named save that a kill interrupted is settled and each
stray benchhand token in this worktree's git locks unlinked (bead bhn-gp6tx.9). Under the same lock, once it has
checked again that the folder still holds the project it locked, it runs Open step 4: each
``.benchhand/tmp/job-<ulid>/`` whose owner process is gone is removed (:mod:`benchhand_core.jobs.staging`;
bead bhn-ni4ib.8). A pending-save record whose format
this benchhand doesn't read refuses the open the same way, before anything is written. The rest of step 3 lands with
the beads that write what it recovers (M2.10, M5). Each step below runs under the folder lock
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
   makes one, unless the folder's history holds versions or location refs of another project, which is
   ``project.identity_conflict`` until ``allow_new_identity`` confirms it (bead bhn-9us1z; it and
   ``git.enclosing_repo`` keep each confirmation already given in their next action, and report the recovery this
   open already did), and anything else is ``project.not_found``. A project this worktree records in another folder is
   ``project.moved``, naming both, before any write.
3. **The repository.** With no repository holding the folder, Open creates one with an unborn ``main`` and sets
   ``[git] branch = "always"``. A repository whose root lies above the folder is adopted only once the user says
   so (design-v8.7 §1; ADR-0032, decision 5): the first open of the folder in a worktree without
   ``adopt_repository`` is ``git.enclosing_repo``, naming the root, before any write. The answer is worktree state,
   recorded by the open it lets through: ``<W>/location``, which that open creates, so a later open in the same
   worktree goes on without asking, and another worktree or clone asks once for itself.
4. **Under the store lock** (:func:`~benchhand_core.storage.lock.hold_store_lock`): the worktree id, written on the
   first open, then ``<W>/location``, checked again for ``project.moved``. Only then does ``init`` write
   ``benchhand.toml``, then ``flow.toml`` with the shipped check lists when the folder holds none, a retried init of
   a project a kill left with no ``flow.toml`` included (design-v8.7 §2; beads bhn-uapln, bhn-xyvgk), and the first
   open create the location.

:func:`inspect_project` runs the same checks and writes nothing, for a reader such as ``flow.guide``.

**Recovery** (Open step 3; bead bhn-gp6tx.3). Under the store lock, after the ``project.moved`` check and before any
other write, :func:`~benchhand_core.project.onepath.recover_one_path_writes` finishes or rolls back each one-path write
that a kill left, and the open reports what it found as warnings. When ``benchhand.toml`` names no project id,
because it is absent, displaced by a write, or edited, and this worktree's location ref names the folder, that
recovery runs under the lock of the project the ref names, which waits for a live write of that project and puts
back a file a kill displaced; the open then reads it again [C-14]. Only with no such ref, so that no open of the
folder ever finished in this worktree and only an open can have written a pending ``plan.json``, does its recovery
run under the folder lock alone, which every open of the folder holds. Under the store lock the open reads
``benchhand.toml`` again, so it acts on what a write that finished meanwhile left: a project id that changed is
``project.changed``. Every ``benchhand.toml`` edit of an open is a one-path write, and its warnings are the open's.

**A displaced ``benchhand.toml`` of a write plan** [C-14]. A restore whose plan replaces ``benchhand.toml`` and that a
kill stopped between the file's displacement and its install leaves the folder with no file, and the plan's slot,
not a one-path write, holds it. When the location ref names the folder and this worktree's ``<W>/intent`` of that
project names the folder and plans ``benchhand.toml``, the open goes on as that project's, under its lock, and
reports the intent as ``write.interrupted``, so ``--resume`` or ``--abort`` can put a ``benchhand.toml`` back;
:func:`inspect_project` gives the same project. After a branch switch two location refs can name the folder: the one
project whose intent plans the file there is the project, and with none or more it stays
``project.location_ambiguous``. A restore killed once it installed a saved ``benchhand.toml`` that ordinary
validation refuses, such as one with a schema finding, is admitted the same way, for recovery only: the file's TOML
names the project, this worktree records it in the folder, and its intent there has those bytes as a side of
``benchhand.toml``. Nothing is replayed without the caller's choice.

**A copy or a move** (design-v8.7 §1, Project location; bead bhn-gp6tx.11) [V7-15]. ``new_id`` gives a folder that
holds a copy of a project its own fresh id, through the one-path write, and records it in this worktree as a new
project; the original's state, an interrupted restore included, is left alone. It takes the original project's lock
first and then the new id's, always in that order, and under them it is ``project.pending_work`` while
``<W>/intent`` or ``<W>/pending-save`` of the original exists, or a decision write a kill left in this folder with
its reply in its plan, and this worktree records the original in this folder or nowhere, so such a reply is only
ever stored under the original's id; and ``project.not_a_copy`` in the folder this worktree records the original in:
only a copy gets a new id, so no folder is ever recorded under two ids. Folders are told apart by identity, device
and inode once resolved, so a symlink left at the recorded path is the folder it points to, never another one that
holds the project. The bytes the one-path write starts from must name the id the open read, else
``project.changed``. ``relocate`` moves ``<W>/location`` to the folder by matching update, under the project's lock:
it is ``project.pending_work`` while ``<W>/intent`` or ``<W>/pending-save`` exists, or a decision write's plan in the
recorded folder, before any ref changes, and ``project.moved`` while the recorded folder, another folder than this
one, still holds a ``benchhand.toml`` with this id, a copy and not a move, or while it can't be told: a
``benchhand.toml`` there that can't be read as TOML, or a one-path write of that folder still pending. The move is
published last: once the pending save is settled, under the same lock, the folder's own
``benchhand.toml`` is read again and must still name the project, and the location check must give the same answer,
else ``project.changed``; a first open's new location is checked the same way."""

from __future__ import annotations

import contextlib
import os
import tomllib
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.flow.lists import shipped_lists
from benchhand_core.jobs.staging import remove_stale_staging
from benchhand_core.project import store as stores
from benchhand_core.project.build_queue import build_queue
from benchhand_core.project.checks.loaded import load_project
from benchhand_core.project.checks.unlisted import seeded_lists
from benchhand_core.project.decision_write import decision_recovery
from benchhand_core.project.edit import set_key
from benchhand_core.project.faults import fault_point
from benchhand_core.project.load import FLOW_FILE
from benchhand_core.project.onepath import (
    OnePathWrite,
    pending_paths,
    pending_reply,
    recover_one_path_writes,
    sha256_of,
    write_one_path,
)
from benchhand_core.project.pending_save import read_pending, settle_pending
from benchhand_core.project.plan import interrupted
from benchhand_core.project.plan_records import PlanSite, read_intent
from benchhand_core.project.prior_identity import prior_identities
from benchhand_core.project.read import read_bytes, read_text
from benchhand_core.project.refs import WorktreeState
from benchhand_core.project.settings import CONFIG_FILE, load_project_settings
from benchhand_core.project.store import Store
from benchhand_core.project.tombstones import settle_tombstones
from benchhand_core.project.ulid import is_project_id
from benchhand_core.release.pending import settle_releases
from benchhand_core.storage.lock import (
    StorageBusyError,
    hold_existing_store_lock,
    hold_folder_lock,
    hold_store_lock,
)

__all__ = [
    "CHANGED",
    "ENCLOSING_REPO",
    "FOLDER_MISSING",
    "IDENTITY_CONFLICT",
    "LOCATION_AMBIGUOUS",
    "MOVED",
    "NOT_A_COPY",
    "NOT_FOUND",
    "NOT_OPENED",
    "OLD_LAYOUT",
    "PENDING_RECOVERY",
    "PENDING_WORK",
    "SPARSE_CHECKOUT",
    "STALE_OPEN",
    "Opened",
    "Refused",
    "SettingsWrite",
    "SettingsWritten",
    "handle_site",
    "inspect_project",
    "old_layout_finding",
    "open_project",
    "recheck_handle",
    "recheck_site",
    "sparse_refusal",
]

OLD_LAYOUT = "project.old_layout"
CHANGED = "project.changed"
MOVED = "project.moved"
PENDING_RECOVERY = "project.pending_recovery"
PENDING_WORK = "project.pending_work"
NOT_A_COPY = "project.not_a_copy"
IDENTITY_CONFLICT = "project.identity_conflict"
NOT_FOUND = "project.not_found"
NOT_OPENED = "project.not_opened"
FOLDER_MISSING = "project.folder_missing"
LOCATION_AMBIGUOUS = "project.location_ambiguous"
SPARSE_CHECKOUT = "git.sparse_checkout"
STALE_OPEN = "project.stale_open"
ENCLOSING_REPO = "git.enclosing_repo"

OLD_LAYOUT_MARKERS = ("design", ".benchhand/sealed")
"""The prototype's layout: its record tree and its sealed store (``docs/adr/0032-git-store-and-project-format.md``)."""
BRANCH_ALWAYS = "always"
ROOT_PATH = "."


@dataclass(frozen=True)
class SettingsWrite:
    """The one write of ``benchhand.toml`` an open made: the sha256 of the bytes it started from, None for a file
    it created, and of the bytes it installed (bead bhn-9v7xw)."""

    start: str | None
    installed: str


SettingsWritten = Callable[[Path, SettingsWrite], None]
"""What an open that wrote ``benchhand.toml`` tells the run that opened it: the folder and the write (bead
bhn-9v7xw)."""


@dataclass(frozen=True)
class Opened:
    """An open project: its folder, resolved, its id, this worktree's id, and the folder's path relative to the
    worktree root as ``<W>/location`` records it. ``created_repo`` and ``initialised`` say what this open wrote
    besides the worktree id and the location. ``findings`` are the warnings of its recovery: ``write.conflict``
    where an editor's bytes hold a path an interrupted write named, ``write.recovered`` for a slot an editor wrote
    into."""

    folder: Path
    project_id: str
    worktree_id: str
    project_path: str
    stage: str | None = None
    created_repo: bool = False
    initialised: bool = False
    findings: tuple[Finding, ...] = ()
    queued: tuple[str, ...] = ()
    """Open step 5: the versions with neither a build nor a failed build, which the server builds
    (:func:`~benchhand_core.project.build_queue.build_queue`)."""
    settings_write: SettingsWrite | None = None
    """The write of ``benchhand.toml`` this open made, for ``initialised`` or ``created_repo``; None when it wrote
    none."""
    queued_commits: Mapping[str, str] = field(default_factory=dict)
    """The commit the tag of each version of ``queued`` names, by the version's name."""


@dataclass(frozen=True)
class Refused:
    """An open that stopped, with its finding. ``next_arguments`` is the ``project.open`` call that goes on from
    here, when one does; with none, nothing a tool call does fixes it. ``settled`` are the findings of what the open
    did before it stopped, such as the recovery of a killed write, so the refusal doesn't hide a write."""

    finding: Finding
    next_arguments: Mapping[str, Any] | None = None
    settled: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class _Examined:
    """What the checks before any write found: the store, or None with no repository; the project id, or None for
    an init that makes one; the folder's path in the worktree; and whether ``benchhand.toml`` is there.
    ``recovering`` says the id came from the location ref and an interrupted plan that names the folder, with
    ``benchhand.toml`` absent."""

    folder: Path
    store: Store | None
    project_id: str | None
    project_path: str
    settings_present: bool
    stage: str | None
    recovering: bool = False
    warnings: tuple[Finding, ...] = ()
    """The warnings of ``benchhand.toml`` that leave it usable, such as ``settings.retired_key``: the open goes on,
    and its result carries them."""


def _finding(code: str, message: str, *, path: str | None = None, subject: str = "project") -> Finding:
    if path is None:
        return Finding(code=code, severity=Severity.error, message=message, subject=subject)
    return Finding(code=code, severity=Severity.error, message=message, path=path, subject=subject)


def old_layout_finding(folder: Path) -> Finding | None:
    """The opener's ``project.old_layout`` refusal of ``folder``, with its fix, when it holds the prototype's
    layout (``OLD_LAYOUT_MARKERS``), else None. Every one-shot command gives it as ``benchhand mcp``'s open does
    (design-v8.7 §1; M5.7 slice (f2)). It reads nothing but the markers' names."""
    refused = _old_layout(folder)
    return None if refused is None else refused.finding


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
    errors = [each for each in loaded.findings if each.severity == Severity.error]
    if errors:
        admitted = _admitted(folder, store, project_path)
        return admitted if admitted is not None else Refused(errors[0])
    model = loaded.model
    project_id = None if model is None or model.project is None else model.project.id
    stage = None if model is None or model.flow is None else model.flow.stage
    return _Examined(folder, store, project_id, project_path, present, stage, warnings=loaded.findings)


def _admitted(folder: Path, store: Store | None, project_path: str) -> _Examined | None:
    """A ``benchhand.toml`` that ordinary validation refuses, admitted for recovery only: its TOML names a project
    id, this worktree records that project in the folder, and its ``<W>/intent`` there plans ``benchhand.toml`` with
    these very bytes as one side, so an interrupted restore installed them and its replay, either way, settles the
    file [C-14]. None otherwise, and the settings finding stands."""
    if store is None:
        return None
    data = read_bytes(folder, CONFIG_FILE)
    worktree_id = stores.read_worktree_id(store)
    if not isinstance(data, bytes) or not isinstance(worktree_id, str):
        return None
    try:
        readable, named = _named_id(data.decode("utf-8"))
    except UnicodeDecodeError:
        return None
    if not readable or named is None or not is_project_id(named):
        return None
    if stores.read_location(store, stores.location_ref(named, worktree_id)) != project_path:
        return None
    site = PlanSite(store, WorktreeState(named, worktree_id), folder, project_path)
    if not _config_planned(site, data):
        return None
    return _Examined(folder, store, named, project_path, True, None, recovering=True)


def _config_planned(site: PlanSite, on_disk: bytes | None) -> bool:
    """Whether this worktree's ``<W>/intent`` of the site's project names its folder and plans ``benchhand.toml``:
    with the file absent, displaced into the plan's slot, any such intent; with ``on_disk``, one whose expect or
    target side is those bytes."""
    found = read_intent(site)
    if found is None or isinstance(found, Finding) or found[1].project_path != site.project_path:
        return False
    side = None if on_disk is None else str(pygit2.hash(on_disk))
    return any(
        entry.path == CONFIG_FILE and (side is None or side in (entry.expect, entry.target))
        for entry in found[1].plan
    )


def _unrecordable(store: Store | None, project_path: str) -> Refused | None:
    """A folder whose location the ``store/location`` contract can't record, or whose tracked files sparse checkout
    keeps out of this worktree (design-v8.7 §1), refused before anything is written."""
    if (invalid := stores.check_location(project_path)) is not None:
        return Refused(invalid)
    hidden = None if store is None else sparse_refusal(store, project_path)
    return None if hidden is None else Refused(hidden)


def sparse_refusal(store: Store, project_path: str) -> Finding | None:
    """``git.sparse_checkout`` when sparse checkout keeps a tracked path of the folder ``project_path`` out of this
    worktree, read from the config and the index on disk now (design-v8.7 §1); None when it keeps none. A named
    save runs it again once its pin has recorded the index, so a ``git sparse-checkout`` that finished since the
    first check is caught."""
    hidden = stores.sparse_hidden(store, project_path)
    if not hidden:
        return None
    message = (
        f"sparse checkout keeps {len(hidden)} of this folder's tracked paths, such as {hidden[0]}, out of this "
        "worktree, so benchhand would see the project's source as deleted; widen the sparse checkout to the whole "
        "folder, or turn it off"
    )
    return _finding(SPARSE_CHECKOUT, message, subject="repository")


def handle_site(opened: Opened) -> PlanSite | Finding:
    """The site of the handle ``opened`` as its folder's repository names it now, for a mutator: the repository
    found again, and this worktree's id and the folder's path in it read again. A handle outlives its open, and a
    ``git worktree move`` followed by a new worktree at the old path leaves the folder in another worktree, whose
    state isn't the handle's. A folder no longer in a repository's worktree, another worktree id, or another path
    in the worktree is ``project.stale_open``, before any lock or write; the state is built from the id read now,
    never the handle's."""
    store = stores.find_store(opened.folder) if opened.folder.is_dir() else None
    if not isinstance(store, Store):
        return _stale(opened, "isn't in the repository's worktree it was opened in any more")
    current = stores.read_worktree_id(store)
    if isinstance(current, Finding):
        return current
    project_path = _project_path(opened.folder, store)
    if current is None or current != opened.worktree_id:
        return _stale(
            opened, "is in another worktree now, such as one added at the path of a worktree moved away"
        )
    if not isinstance(project_path, str) or project_path != opened.project_path:
        return _stale(opened, "lies at another path in its worktree now")
    return PlanSite(store, WorktreeState(opened.project_id, current), opened.folder, opened.project_path)


def _stale(opened: Opened, why: str) -> Finding:
    message = f"the folder this handle opened, {opened.folder}, {why}, so nothing was written; open the folder again"
    return _finding(STALE_OPEN, message)


def recheck_site(store: Store, opened: Opened) -> Finding | None:
    """What the open of ``opened`` checked of its site, checked again by a mutator under the project lock, since
    an already-open handle outlives the checks: the folder's location still recordable and no tracked path of it
    hidden by sparse checkout (design-v8.7 §1), and this worktree's location ref still naming the folder. None when
    they hold."""
    refused = _unrecordable(store, opened.project_path)
    if refused is not None:
        return refused.finding
    recorded = stores.read_location(store, stores.location_ref(opened.project_id, opened.worktree_id))
    if isinstance(recorded, Finding):
        return recorded
    if recorded is None:
        message = "this folder's project isn't opened in this worktree any more, so nothing was written; open it again"
        return _finding(NOT_OPENED, message)
    if recorded != opened.project_path:
        return _moved(store, recorded, opened.folder).finding
    return None


def recheck_handle(opened: Opened) -> Finding | None:
    """The handle's site checked again by a mutator under the project lock, since a worktree may have moved while
    it waited for the lock: still this worktree, at this path (:func:`handle_site`), and still opened here
    (:func:`recheck_site`). None when it holds; the finding that refuses it otherwise, ``project.stale_open`` for
    a folder that is now another worktree's."""
    site = handle_site(opened)
    if isinstance(site, Finding):
        return site
    return recheck_site(site.store, opened)


def _displaced(examined: _Examined, *, init: bool) -> str | Refused | None:
    """With ``benchhand.toml`` absent, the project id that this worktree's location ref of the folder gives
    [C-14]; ``init`` there is ``project.pending_recovery``, and two refs that name the folder are
    ``project.location_ambiguous``. None when no ref names the folder."""
    if examined.settings_present:
        return None
    project_id = _location_owner(examined)
    if isinstance(project_id, str) and init:
        message = (
            f"benchhand.toml is missing while this worktree's record of project {project_id} names this folder, "
            "so a write that replaces it is pending; open the folder without init to recover it"
        )
        return Refused(_finding(PENDING_RECOVERY, message), {"folder": str(examined.folder)})
    return project_id


def _location_owner(examined: _Examined) -> str | Refused | None:
    """The project that this worktree's location ref of the folder names, whatever ``benchhand.toml`` holds; None
    with no repository, no worktree id or no such ref. Two refs that name the folder are
    ``project.location_ambiguous``, unless the file is absent and exactly one of them has an intent that plans it
    there (:func:`_claimed`)."""
    store = examined.store
    if store is None:
        return None
    worktree_id = stores.read_worktree_id(store)
    if not isinstance(worktree_id, str):
        return None if worktree_id is None else Refused(worktree_id)
    found = stores.find_locations(store, worktree_id, examined.project_path)
    if len(found) > 1 and not examined.settings_present:
        found = _claimed(examined, store, worktree_id, found)
    if len(found) > 1:
        state = "names no project id" if examined.settings_present else "is missing"
        message = (
            f"benchhand.toml {state}, and this worktree records projects {', '.join(found)} in this folder, so "
            "which one to recover is unknown; put back the benchhand.toml of the one this folder holds"
        )
        return Refused(_finding(LOCATION_AMBIGUOUS, message))
    return found[0] if found else None


def _claimed(examined: _Examined, store: Store, worktree_id: str, owners: list[str]) -> list[str]:
    """Of the projects ``owners`` this worktree records in the folder, whose ``benchhand.toml`` is absent, the one
    whose ``<W>/intent`` plans that file in the folder, when exactly one does: its plan displaced the file, and
    only its replay puts one back. ``owners`` as they are otherwise, still ambiguous."""
    claimed = [
        owner
        for owner in owners
        if _config_planned(
            PlanSite(store, WorktreeState(owner, worktree_id), examined.folder, examined.project_path), None
        )
    ]
    return claimed if len(claimed) == 1 else owners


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


def open_project(  # noqa: PLR0913 - the folder and the user's confirmations, each keyword-only and named
    folder: Path,
    *,
    init: bool = False,
    adopt_repository: bool = False,
    new_id: bool = False,
    relocate: bool = False,
    allow_new_identity: bool = False,
) -> Opened | Refused:
    """Open the project in ``folder``, an absolute path, and with ``init`` create it when the folder holds none.
    ``adopt_repository`` is the user's confirmation that a repository whose root lies above the folder holds the
    project. ``allow_new_identity`` is the user's confirmation that an ``init`` may give a folder a new project id
    although its history holds versions or location refs of another (:func:`_identity_conflict`). ``new_id`` gives a
    copy of a project its own id, and ``relocate`` records a project moved here (see the
    module's "A copy or a move"); the two don't go together. A refusal writes nothing.

    Every open of one folder runs under the folder lock (:func:`~benchhand_core.storage.lock.hold_folder_lock`),
    from reading ``benchhand.toml`` to publishing the location, so two first inits agree on one id: the second
    reads the id the first wrote and opens it. Two location refs that name the folder are refused before that lock
    too, so the refusal never waits on another open."""
    folder = _resolved(folder)
    if new_id and relocate:
        raise ValueError("an open gives the folder a new id or relocates the project, not both")
    if not folder.is_dir():
        return Refused(_finding(FOLDER_MISSING, "the project folder doesn't exist or isn't a folder"))
    if (ambiguous := _ambiguous(folder)) is not None:
        return ambiguous
    try:
        with hold_folder_lock(folder):
            return _open_examined(
                folder,
                _Asked(
                    init=init,
                    new_id=new_id,
                    relocate=relocate,
                    new_identity=allow_new_identity,
                    adopt=adopt_repository,
                ),
            )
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


@dataclass(frozen=True)
class _Asked:
    """What an open was asked to write besides what it always does: an ``init``, a ``new_id`` or a ``relocate``."""

    init: bool = False
    new_id: bool = False
    relocate: bool = False
    new_identity: bool = False
    adopt: bool = False


def _open_examined(folder: Path, asked: _Asked) -> Opened | Refused:
    init = asked.init
    examined = _examine(folder)
    if isinstance(examined, Refused):
        return examined
    recovered = _recover_unnamed(examined, init=init)
    if isinstance(recovered, Refused):
        return recovered
    examined, findings = recovered
    findings = (*examined.warnings, *findings)
    location = _checked(examined, asked)
    if isinstance(location, Refused):
        return _settled(location, findings)
    if location is None and not asked.adopt and (enclosing := _enclosing(examined, asked)) is not None:
        return _settled(enclosing, findings)
    return _open(examined, asked, findings=findings)


def _settled(refused: Refused, findings: tuple[Finding, ...]) -> Refused:
    """``refused``, for a refusal that asks for a confirmation, with the ``findings`` of the recovery this open
    already did: the refusal writes no new identity or repository, but a killed write may be settled by now."""
    if refused.finding.code in (IDENTITY_CONFLICT, ENCLOSING_REPO):
        return replace(refused, settled=findings)
    return refused


def _recover_unnamed(examined: _Examined, *, init: bool) -> tuple[_Examined, tuple[Finding, ...]] | Refused:
    """Open step 3's one-path recovery for a folder whose ``benchhand.toml`` names no project id, then the folder
    read again. With the location ref naming the folder, whether the file is absent or holds no id, it runs under
    that project's lock, which waits for a live write of it, and puts back the ``benchhand.toml`` a kill displaced
    [C-14]. Only with no ref, so that no open of the folder finished in this worktree and only an open, which holds
    the folder lock, can have left a ``plan.json``, is the folder lock enough. A folder with an id recovers under
    its lock in :func:`_open`."""
    if examined.project_id is not None:
        return examined, ()
    owner = _displaced(examined, init=init) if not examined.settings_present else _location_owner(examined)
    if isinstance(owner, Refused):
        return owner
    pending = bool(pending_paths(examined.folder))
    if owner is None:
        return _recover_first_init(examined) if pending else (examined, ())
    if examined.settings_present and not pending:
        return examined, ()
    return _recover_owned(examined, owner)


def _recover_first_init(examined: _Examined) -> tuple[_Examined, tuple[Finding, ...]] | Refused:
    """The recovery of a plan that only an earlier open can have left, under the folder lock this open holds."""
    recovered = recover_one_path_writes(examined.folder)
    if isinstance(recovered, Finding):
        return Refused(recovered)
    again = _examine(examined.folder)
    return again if isinstance(again, Refused) else (again, tuple(recovered))


def _recover_owned(examined: _Examined, owner: str) -> tuple[_Examined, tuple[Finding, ...]] | Refused:
    """The recovery under the lock of project ``owner``, which the location ref of the folder names, and the folder
    read again under it. ``benchhand.toml`` still absent, or naming another project, is
    ``project.pending_recovery``."""
    store = examined.store
    if store is None:  # a location ref needs a repository, so _location_owner found none
        return examined, ()
    fault_point("open.locking")
    with hold_existing_store_lock(store.common_dir, owner) as held:
        if held is None:
            return _pending_recovery(owner)
        site = _owned_site(examined, store, owner)
        if site is not None and (unreadable := _unreadable(site, interrupted(site))) is not None:
            return unreadable
        completion = None if site is None else decision_recovery(site)
        recovered = recover_one_path_writes(examined.folder, completion=completion)
        if isinstance(recovered, Finding):
            return Refused(recovered)
        again = _examine(examined.folder)
        if not isinstance(again, Refused):
            again = _recovering(store, owner, again)
    if isinstance(again, Refused):
        return again
    if again.project_id not in (None, owner) or (again.project_id is None and not again.settings_present):
        return _pending_recovery(owner)
    return again, tuple(recovered)


def _recovering(store: Store, owner: str, examined: _Examined) -> _Examined:
    """``examined`` as project ``owner``'s while ``benchhand.toml`` is absent and this worktree's ``<W>/intent`` of
    ``owner`` names the folder: a plan a kill stopped can hold the file in its slot, and its replay puts one back.
    ``examined`` as it is otherwise."""
    if examined.project_id is not None or examined.settings_present:
        return examined
    worktree_id = stores.read_worktree_id(store)
    if not isinstance(worktree_id, str):
        return examined
    site = PlanSite(store, WorktreeState(owner, worktree_id), examined.folder, examined.project_path)
    if not _config_planned(site, None):
        return examined
    return replace(examined, project_id=owner, recovering=True)


def _owned_site(examined: _Examined, store: Store, owner: str) -> PlanSite | None:
    """This worktree's site of project ``owner``, whose lock the recovery holds; None with no worktree id. Before
    the recovery writes anything, an intent or a pending save of it that this benchhand can't read refuses the open,
    as it does for a named project, so no one-path write is replayed [C-40]; and a decision write that a kill left
    gets its result from its plan, as under a named project's lock (:func:`_locked_settings`) [C-17]."""
    worktree_id = stores.read_worktree_id(store)
    if not isinstance(worktree_id, str):
        return None
    return PlanSite(store, WorktreeState(owner, worktree_id), examined.folder, examined.project_path)


def _checked(examined: _Examined, asked: _Asked) -> str | Refused | None:
    """The folder this worktree's location ref of the project records, None when there is none yet, or the
    refusal that comes before any write: a pending recovery, no project, or a copy. With ``new_id`` the folder is
    recorded as a new project, so None, unless it is the folder recorded, which the lock's check refuses."""
    if examined.project_id is None:
        return _checked_unnamed(examined, asked)
    if examined.store is None:
        return None
    # A copy is refused before anything is written, the store lock's file included; _open checks again under the
    # lock.
    seen = _recorded(examined.store, examined.project_id)
    if isinstance(seen, Refused):
        return seen
    if asked.new_id:
        # a new project here, unless the folder is the original, which _copy_refusal refuses under its lock
        return seen.location if seen.location == examined.project_path else None
    if seen.location is not None and seen.location != examined.project_path and not asked.relocate:
        return _moved(examined.store, seen.location, examined.folder)
    return seen.location


def _checked_unnamed(examined: _Examined, asked: _Asked) -> str | Refused | None:
    """:func:`_checked` for a folder whose ``benchhand.toml`` names no project id: a pending recovery, no project,
    or, for an ``init`` that would mint an id, the identity guard (:func:`_identity_conflict`) unless the user
    confirmed a new identity."""
    displaced = _displaced(examined, init=asked.init)
    if isinstance(displaced, Refused):
        return displaced
    if displaced is not None:
        return _pending_recovery(displaced)
    if not asked.init:
        return _not_found(examined.folder, settings_present=examined.settings_present)
    return None if asked.new_identity else _identity_conflict(examined, asked)


def _identity_conflict(examined: _Examined, asked: _Asked) -> Refused | None:
    """``project.identity_conflict`` for an ``init`` that would give a new project id to a folder whose history
    holds versions, tags or location refs of another project (:func:`~benchhand_core.project.prior_identity
    .prior_identities`), so deleting the id from ``benchhand.toml`` and running ``init`` doesn't orphan the old
    project's tags (bead bhn-9us1z). The fix it names is to keep the recorded id; a call with
    ``allow_new_identity`` is the user's choice to go on. None with no repository, or no such history."""
    if examined.store is None:
        return None
    prior = prior_identities(examined.store, examined.project_path)
    if not prior:
        return None
    named = ", ".join(f"{each} (such as {evidence})" for each, evidence in prior.items())
    message = (
        f"this folder's history holds versions or records of project {named}, and benchhand.toml names no project "
        "id, so a new id would leave them with no project; no new identity was written. Put the recorded id back in "
        "benchhand.toml as [project] id to keep the project, or, when the user wants a new project here and "
        "accepts that they stay orphaned, confirm it with allow_new_identity"
    )
    arguments: dict[str, Any] = {"folder": str(examined.folder), "init": True, "allow_new_identity": True}
    if asked.adopt:  # a confirmation already given stays in the call that goes on
        arguments["adopt_repository"] = True
    return Refused(_finding(IDENTITY_CONFLICT, message), arguments)


def _pending_work(site: PlanSite) -> bool:
    """Whether ``<W>/intent`` or ``<W>/pending-save`` of the site's state exists, one this benchhand can't read
    included, or the site's folder holds a decision write a kill left with its reply in its plan, which only a
    recovery under this project's id may store (:func:`~benchhand_core.project.onepath.pending_reply`) [C-17]."""
    return read_intent(site) is not None or read_pending(site) is not None or pending_reply(site.folder)


def _enclosing(examined: _Examined, asked: _Asked) -> Refused | None:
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
    if asked.init:
        arguments["init"] = True
    if asked.new_identity:  # a confirmation already given stays in the call that goes on
        arguments["allow_new_identity"] = True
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


def _pending_recovery(project_id: str) -> Refused:
    """``benchhand.toml`` is still missing after the recovery that ran under the lock of the project the location
    ref names, or no write of this benchhand ever took that lock: nothing of this open puts the file back."""
    message = (
        f"benchhand.toml is missing while this worktree's record of project {project_id} names this folder, "
        "and no interrupted write of benchhand's holds it; put benchhand.toml back, from .benchhand/recovered/ "
        "when a write moved it there"
    )
    return Refused(_finding(PENDING_RECOVERY, message))


@dataclass(frozen=True)
class _Opening:
    """What an open writes under: the store, created when there was none, and the id the open locks and records."""

    store: Store
    project_id: str
    created_repo: bool


def _open(examined: _Examined, asked: _Asked, *, findings: tuple[Finding, ...] = ()) -> Opened | Refused:
    store = examined.store
    created_repo = store is None
    if store is None:
        store = stores.create_store(examined.folder)
    renamed = asked.new_id and examined.project_id is not None
    project_id = stores.new_ulid() if renamed else (examined.project_id or stores.new_ulid())
    fault_point("open.locking")
    with _original_held(store, examined if renamed else None) as refused:
        if refused is not None:
            return refused
        with hold_store_lock(store.common_dir, project_id):
            return _open_locked(_Opening(store, project_id, created_repo), examined, asked, findings)


@contextlib.contextmanager
def _original_held(store: Store, examined: _Examined | None) -> Iterator[Refused | None]:
    """For ``new_id``, ``examined`` given: the lock of the project the folder holds now, the original, taken before
    the new id's, and the refusal of :func:`_copy_refusal` under it. With no lock file, no write of the original ever
    ran in this repository, so none is pending. Nothing is taken for another open."""
    if examined is None or examined.project_id is None:
        yield None
        return
    with hold_existing_store_lock(store.common_dir, examined.project_id) as held:
        yield None if held is None else _copy_refusal(store, examined)


def _copy_refusal(store: Store, examined: _Examined) -> Refused | None:
    """Under the original's lock, ``new_id``'s check: ``project.pending_work`` while an intent or a pending save of
    the original exists, unless the folder this worktree records the original in is another one and still holds
    it, so this folder is a copy and the work stays with the original; and ``project.not_a_copy`` in the folder
    this worktree records the original in. The recorded folder is told from this one by identity, so a symlink
    left at its path to this folder is this folder. None for a copy."""
    assert examined.project_id is not None  # new_id renames a folder that names a project
    seen = _recorded(store, examined.project_id)
    if isinstance(seen, Refused) or seen.worktree_id is None:
        return seen if isinstance(seen, Refused) else None
    site = PlanSite(
        store, WorktreeState(examined.project_id, seen.worktree_id), examined.folder, examined.project_path
    )
    elsewhere = seen.location not in (None, examined.project_path) and not _same_folder(
        _folder_of(store, seen.location), examined.folder
    )
    if elsewhere and (
        not _pending_work(site)
        or _origin_holds(_folder_of(store, seen.location), site.project_id, examined.folder)
    ):
        return None
    if _pending_work(site):
        message = (
            f"an interrupted restore, named save or decision write of project {examined.project_id} is still "
            "pending, and no other folder is known to hold the project, so this folder isn't given a new id and "
            "nothing was written; finish it first under the project's own id: a restore or a named save with "
            "benchhand replay --resume or --abort in the folder it names, a decision write by opening the project, moved back or "
            "relocated here"
        )
        return Refused(_finding(PENDING_WORK, message))
    if seen.location is None:
        return None
    message = (
        f"this worktree records project {examined.project_id} in this folder, so it is the project, not a copy of "
        "it, and it isn't given a new id; nothing was written. Give a copy of the folder its own id instead"
    )
    return Refused(_finding(NOT_A_COPY, message))


def _same_folder(first: Path, second: Path) -> bool:
    """Whether the two paths name one folder, by its device and inode once each is resolved, so a symlink left at a
    recorded path is the folder it points to; False when either can't be read."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def _folder_of(store: Store, recorded: str | None) -> Path:
    """The folder of the worktree-relative path ``recorded``."""
    return store.workdir if recorded in (None, ROOT_PATH) else store.workdir / str(recorded)


def _open_locked(
    opening: _Opening, examined: _Examined, asked: _Asked, findings: tuple[Finding, ...]
) -> Opened | Refused:
    """Open step 4 under the store lock of the id the open records."""
    store, project_id = opening.store, opening.project_id
    worktree_id = stores.ensure_worktree_id(store)
    if isinstance(worktree_id, Finding):
        return Refused(worktree_id)
    state = WorktreeState(project_id, worktree_id)
    where = _location(store, state, examined, asked)
    if isinstance(where, Refused):
        return where
    site = PlanSite(store, state, examined.folder, examined.project_path)
    pending = interrupted(site)
    unreadable = _unreadable(site, pending)
    if unreadable is not None:
        return unreadable
    locked = _locked_settings(examined, site)
    if isinstance(locked, Refused):
        return locked
    current, recovered = locked
    settled = settle_pending(site)
    if isinstance(settled, Finding):
        return Refused(settled)
    recovered = (*recovered, *settled)
    edited = _write_settings(
        current, project_id if project_id != examined.project_id else None, opening.created_repo
    )
    if isinstance(edited, Finding):
        return Refused(edited)
    edit_findings, settings_write = edited
    if asked.init and where.recorded is None:
        edit_findings = (*edit_findings, *_write_flow_lists(examined.folder))
    with _pinned_folder(examined.folder) as pinned:
        changed = _site_changed(store, state, examined, asked, where)
        if changed is not None and _publishes(where):
            return changed
        if changed is None:
            _remove_stale_jobs(examined.folder, pinned)
    _record_location(store, state, examined.project_path, where)
    deleted = settle_tombstones(store, project_id)
    queued = build_queue(store.repo, project_id, examined.project_path)
    releases = settle_releases(store, project_id, examined.project_path)
    return Opened(
        examined.folder,
        project_id,
        worktree_id,
        examined.project_path,
        current.stage,
        created_repo=opening.created_repo,
        initialised=project_id != examined.project_id,
        findings=(
            *findings,
            *(() if pending is None else (pending,)),
            *recovered,
            *edit_findings,
            *deleted,
            *releases,
        ),
        queued=tuple(queued),
        queued_commits=queued,
        settings_write=settings_write,
    )


@contextlib.contextmanager
def _pinned_folder(folder: Path) -> Iterator[int | None]:
    """A descriptor of ``folder``, opened before the site check, for Open step 4; None when it can't be opened."""
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        yield None
        return
    try:
        yield fd
    finally:
        os.close(fd)


def _remove_stale_jobs(folder: Path, pinned: int | None) -> None:
    """Step 4: job directories whose owner is gone, under the lock this open holds (design-v8.7 §§5, 9), only while
    the folder still holds the project this open locked: an editor, a folder move or a new worktree at its path may
    have put another one there since, whose jobs aren't this lock's to judge. The site was checked by its path, so
    the folder pinned before that check must still be the one the path names, by device and inode, and the removal
    is made in the pinned folder, never by the path again."""
    if pinned is None:
        return
    try:
        named, held = os.stat(folder), os.fstat(pinned)
    except OSError:
        return
    if (named.st_dev, named.st_ino) == (held.st_dev, held.st_ino):
        remove_stale_staging(pinned, contextlib.nullcontext)


def _unreadable(site: PlanSite, pending: Finding | None) -> Refused | None:
    """A record of this worktree's state that this benchhand can't act on, read before anything is written: an
    intent or a pending save whose format it doesn't read, or that breaks its shape [C-40]."""
    if pending is not None and pending.severity == Severity.error:
        return Refused(pending)
    record = read_pending(site)
    return Refused(record) if isinstance(record, Finding) else None


def _locked_settings(examined: _Examined, site: PlanSite) -> tuple[_Examined, tuple[Finding, ...]] | Refused:
    """Under the store lock: a named project's recovery, then ``benchhand.toml`` read again, since a write of the
    project that finished while this open waited for the lock can have changed it. A folder with no id was
    recovered under the right lock before (:func:`_recover_unnamed`). A project id other than the one locked is
    ``project.changed``; a folder whose id came from an interrupted plan (:func:`_recovering`) keeps it while the
    file is still absent and the plan still names the folder. A decision write that a kill left installed and
    without its result gets the result from its plan
    (:func:`~benchhand_core.project.decision_write.decision_recovery`) [C-17]."""
    recovered: list[Finding] = []
    if examined.project_id is not None:
        found = recover_one_path_writes(examined.folder, completion=decision_recovery(site))
        if isinstance(found, Finding):
            return Refused(found)
        recovered = found
    current = _examine(examined.folder)
    if isinstance(current, Refused):
        return current
    if examined.recovering and examined.project_id is not None:
        current = _recovering(site.store, examined.project_id, current)
    if current.project_id != examined.project_id:
        message = (
            "benchhand.toml's [project] id changed while this open waited for the project's lock, so nothing more "
            "was written; open the folder again"
        )
        return Refused(_finding(CHANGED, message, path=CONFIG_FILE), {"folder": str(examined.folder)})
    return current, tuple(recovered)


@dataclass(frozen=True)
class _Where:
    """The folder ``<W>/location`` records, None when there is none yet, and whether a ``relocate`` moves it here
    once every other check has passed."""

    recorded: str | None
    move: bool = False


def _location(store: Store, state: WorktreeState, examined: _Examined, asked: _Asked) -> _Where | Refused:
    """Under the project's lock: the folder ``<W>/location`` records, or the refusal of a copy; a ``relocate`` that
    may move it here says so, and moves nothing yet."""
    recorded = stores.read_location(store, stores.location_ref(state.project_id, state.worktree_id))
    if isinstance(recorded, Finding):
        return Refused(recorded)
    if recorded is None or recorded == examined.project_path:
        return _Where(recorded)
    refused = _relocate(store, state, recorded, examined, asked)
    return _Where(recorded, move=True) if refused is None else refused


def _publishes(where: _Where) -> bool:
    """Whether the open creates or moves the location."""
    return where.recorded is None or where.move


def _site_changed(
    store: Store, state: WorktreeState, examined: _Examined, asked: _Asked, where: _Where
) -> Refused | None:
    """Immediately before Open step 4 and the location's creation or move, under the same lock and after the pending
    save was settled: the folder's ``benchhand.toml`` must still name the id the open records, and the location
    check must give the answer it gave, else ``project.changed`` or that check's refusal. An open that publishes
    nothing is refused by neither, but leaves step 4 for the next open."""
    text = read_text(examined.folder, CONFIG_FILE) if os.path.lexists(examined.folder / CONFIG_FILE) else None
    again = _location(store, state, examined, asked)
    if isinstance(again, Refused):
        return again
    if isinstance(text, str) and _named_id(text) == (True, state.project_id) and again == where:
        return None
    message = (
        "benchhand.toml's [project] id, or this worktree's record of the project, changed after this open checked "
        "them, so the location wasn't recorded; open the folder again"
    )
    return Refused(_finding(CHANGED, message, path=CONFIG_FILE), {"folder": str(examined.folder)})


def _record_location(store: Store, state: WorktreeState, project_path: str, where: _Where) -> None:
    """The last write of an open: the location created on the first open, or moved here by ``relocate``."""
    ref = stores.location_ref(state.project_id, state.worktree_id)
    if where.move:
        stores.move_location(store, ref, project_path)
    elif where.recorded is None:
        stores.create_location(store, ref, project_path)


def _relocate(
    store: Store, state: WorktreeState, recorded: str, examined: _Examined, asked: _Asked
) -> Refused | None:
    """Under the project's lock, with ``<W>/location`` naming the folder ``recorded``, not this one: a plain open
    is ``project.moved``. ``relocate`` is ``project.pending_work`` while an intent or a pending save exists, and
    ``project.moved`` while the recorded folder still holds this project's ``benchhand.toml``, or can't be read to
    tell; None when the location may move here."""
    if not asked.relocate:
        return _moved(store, recorded, examined.folder)
    original = store.workdir if recorded == ROOT_PATH else store.workdir / recorded
    if _pending_work(PlanSite(store, state, original, recorded)):
        message = (
            f"an interrupted restore, named save or decision write of this project still names {original}, so the "
            "project wasn't relocated and no ref changed; move the folder back, open it there to finish it, then "
            "move it again"
        )
        return Refused(_finding(PENDING_WORK, message))
    held = _origin_holds(original, state.project_id, examined.folder)
    if held is None:
        message = (
            f"{original}, where this worktree records the project, can't be read well enough to tell whether it "
            f"still holds it: its benchhand.toml isn't readable TOML, or a write there is pending; the project "
            f"wasn't relocated to {examined.folder}, and no ref changed. Open {original} first"
        )
        return Refused(_finding(MOVED, message))
    return _moved(store, recorded, examined.folder) if held else None


def _origin_holds(original: Path, project_id: str, here: Path) -> bool | None:
    """Whether the folder ``original``, another folder than ``here``, still holds project ``project_id``'s
    ``benchhand.toml``: False when the folder or its file is gone, ``original`` is ``here`` by identity (a symlink
    left at the old path), or the file names no id or another; None when that can't be told, from a file that can't
    be read as TOML or a one-path write of the folder still pending, which may hold the file in its slot."""
    if not original.is_dir() or _same_folder(original, here):
        return False
    if pending_paths(original):
        return None
    if not os.path.lexists(original / CONFIG_FILE):
        return False
    text = read_text(original, CONFIG_FILE)
    if isinstance(text, Finding):
        return None
    readable, named = _named_id(text)
    return named == project_id if readable else None


def _named_id(text: str) -> tuple[bool, str | None]:
    """Whether the ``benchhand.toml`` text ``text`` is TOML, and the ``[project] id`` it names, read from the text
    on its own, None when it names none."""
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return False, None
    project = document.get("project")
    named = project.get("id") if isinstance(project, dict) else None
    return True, named if isinstance(named, str) else None


def _moved(store: Store, recorded: str, folder: Path) -> Refused:
    original = store.workdir if recorded == ROOT_PATH else store.workdir / recorded
    message = (
        f"this worktree's project lives in {original}, and this folder, {folder}, holds a copy of it; open the "
        "original folder, or give this copy its own project id"
    )
    return Refused(_finding(MOVED, message))


def _write_settings(
    examined: _Examined, new_id: str | None, created_repo: bool
) -> tuple[tuple[Finding, ...], SettingsWrite | None] | Finding:
    """Write ``[project] id`` for an init or a ``new_id`` and ``[git] branch = "always"`` in a repository this open
    created, each an edit that leaves every other byte of ``benchhand.toml`` as it was. The bytes the edit starts
    from must name the id ``examined`` read, so a file another project's replaced it with since is
    ``project.changed``. Returns the write's warnings, such as the ``write.recovered`` of an editor's bytes it kept,
    and the digests of the bytes it started from and installed, None with nothing to write; or its refusal."""
    edits: list[tuple[list[str | int], str]] = []
    if new_id is not None:
        edits.append((["project", "id"], new_id))
    if created_repo:
        edits.append((["git", "branch"], BRANCH_ALWAYS))
    if not edits:
        return (), None
    text = read_text(examined.folder, CONFIG_FILE) if examined.settings_present else ""
    if isinstance(text, Finding):
        return text
    if examined.settings_present and _named_id(text) != (True, examined.project_id):
        message = (
            "benchhand.toml's [project] id changed after this open read it, so nothing more was written; open the "
            "folder again"
        )
        return _finding(CHANGED, message, path=CONFIG_FILE)
    start = sha256_of(text.encode()) if examined.settings_present else None
    for keys, value in edits:
        edited = set_key(CONFIG_FILE, text, keys, value)
        if isinstance(edited, Finding):
            return edited
        text = edited
    written = write_one_path(examined.folder, OnePathWrite(CONFIG_FILE, start, goal := text.encode()))
    if not written.written:
        return written.findings[0]
    return written.findings, SettingsWrite(start, sha256_of(goal))


def _write_flow_lists(folder: Path) -> tuple[Finding, ...]:
    """An init's ``flow.toml``: the shipped check lists of each milestone (``flow/data/lists.toml``; design-v8.7
    §2, Checks per milestone, and §22, "``flow.toml``'s shipped ``[build]`` list"), created by a one-path write when
    the folder holds no ``flow.toml``, so a new project's first build expects ``outputs_present`` and can be
    attached (bead bhn-uapln). An init that finds the project's id already there writes it too, since a kill between
    the two writes leaves an id and no ``flow.toml`` (bead bhn-xyvgk); the caller calls this only for a worktree
    whose ``<W>/location`` records no folder yet, so an established project whose ``flow.toml`` was deleted opens
    as it is (bead bhn-lc7fv). A file already there, the user's own included, is left as it is. A write refused
    because a file appeared meanwhile is a warning, since the open already wrote the project's id: the file there
    stays, and the warning names the lists to add."""
    if os.path.lexists(folder / FLOW_FILE):
        return ()
    # every check the record makes applicable, read without flow.toml (bead bhn-fvu9j)
    lists = seeded_lists(shipped_lists(), load_project(folder, flow=False))
    written = write_one_path(folder, OnePathWrite(FLOW_FILE, None, lists, limit=len(lists)))
    if written.written:
        return written.findings
    return tuple(
        each.model_copy(
            update={
                "severity": Severity.warning,
                "message": f"{each.message}; flow.toml wasn't written, and a build is attached only once "
                'its [release] checks name "outputs_present"',
            }
        )
        for each in written.findings
    )


def inspect_project(folder: Path) -> Opened | Refused:
    """What :func:`open_project` would open in ``folder``, written by an earlier open, with nothing written: a
    folder no open has recorded in this worktree yet is ``project.not_opened``, with the open call that records it.
    A folder whose ``benchhand.toml`` an interrupted plan displaced is its project's, with ``write.interrupted``.
    """
    folder = _resolved(folder)
    examined = _examine(folder)
    if isinstance(examined, Refused):
        return examined
    store = examined.store
    if examined.project_id is None:
        examined = _inspected_unnamed(examined)
        if isinstance(examined, Refused):
            return examined
    assert examined.project_id is not None  # _inspected_unnamed names one or refuses
    seen = _Recorded(None, None) if store is None else _recorded(store, examined.project_id)
    if isinstance(seen, Refused):
        return seen
    if store is None or seen.worktree_id is None or seen.location is None:
        if store is not None and (asked := _enclosing(examined, _Asked())) is not None:
            return asked
        message = "this folder's project isn't opened in this worktree yet"
        return Refused(_finding(NOT_OPENED, message), {"folder": str(folder)})
    if seen.location != examined.project_path:
        return _moved(store, seen.location, folder)
    findings: tuple[Finding, ...] = ()
    if examined.recovering:
        state = WorktreeState(examined.project_id, seen.worktree_id)
        pending = interrupted(PlanSite(store, state, folder, examined.project_path))
        findings = () if pending is None else (pending,)
    return Opened(
        folder,
        examined.project_id,
        seen.worktree_id,
        examined.project_path,
        examined.stage,
        findings=findings,
    )


def _inspected_unnamed(examined: _Examined) -> _Examined | Refused:
    """For :func:`inspect_project`, a folder whose ``benchhand.toml`` names no id: the project of an interrupted
    plan that displaced the file (:func:`_recovering`), else the refusal."""
    displaced = _displaced(examined, init=False)
    if isinstance(displaced, str) and examined.store is not None:
        recovering = _recovering(examined.store, displaced, examined)
        return recovering if recovering.recovering else _pending_recovery_unlocked(displaced)
    if isinstance(displaced, str):
        return _pending_recovery_unlocked(displaced)
    return displaced or _not_found(examined.folder, settings_present=examined.settings_present)


def _pending_recovery_unlocked(project_id: str) -> Refused:
    message = (
        f"benchhand.toml is missing while this worktree's record of project {project_id} names this folder, "
        "so a write that replaces it is pending"
    )
    return Refused(_finding(PENDING_RECOVERY, message))
