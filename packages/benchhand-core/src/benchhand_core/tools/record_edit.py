# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.edit`` tool body (design-v8.7 §5, One-path writes; bead bhn-gp6tx.17, M2.11a) [C-29].

It replaces the text of one project file that exists, such as ``requirements.toml`` or ``parts/<PN>/part.toml``,
from the bytes the caller read: ``start`` is the sha256 that ``record.read`` returned with the text. The edit is
checked, then written:

1. *What it edits.* A project file that a loader reads, so it has a contract: ``benchhand.toml``, the assembly's
   files, ``requirements.toml``, ``interfaces.toml``, ``materials.toml``, ``machines.toml``, ``flow.toml`` and a
   part's ``part.toml``. A decision is ``record.write_decision``'s, which writes only a ``proposed`` one (O18), and
   a file with no contract, such as ``spec.md`` or a part's ``model.py``, is the agent's own editor's; either is
   ``record.edit_unsupported``, and so is any other path, ``.git/`` and ``.benchhand/`` included.
2. *The new text.* It is derived as a save derives the file (:func:`~benchhand_core.project.entities
   .derive_entities`), on its own: a file past the cap, a parse error or a value no version can hold is that
   derivation's ``record.too_large`` or ``save.invalid``, and one that breaks its contract its ``record.schema``
   findings. Each refuses the edit, and nothing is written. An edit of ``benchhand.toml`` whose ``[project] id``
   isn't the open project's is ``record.project_id_changed``: the id is ``project.open``'s to write.
3. *The lock.* Under the project's store lock the project is admitted again: ``benchhand.toml`` must still name the
   project the call opened, in the folder and worktree it was opened in, or the edit is ``project.changed``; and
   a restore or another multi-file write that a kill interrupted (``<W>/intent``) makes it ``write.interrupted``
   (design-v8.7 §5, "Every mutator … refuses while ``<W>/intent`` exists"). Then what a save reads beside the file
   is checked against the project as it is, a bounded view of it: an assembly file with the rest of the assembly,
   whose files share one namespace of ids and one byte budget, and a ``benchhand.toml`` whose ``[build.inputs]``
   name a new path with that path, which must be a file of the project that capture's own rules make source
   (:meth:`~benchhand_core.project.capture.SourceRules.named`), so no ``.DS_Store``. An edit that changes ``[git]
   tag_prefix`` is also refused for a prefix that makes a tag name git refuses (``git.tag_prefix_invalid``) or
   shares a version prefix with a tag of another project (``git.tag_prefix_conflict``), as a save would, before
   anything is committed (bead bhn-9us1z). A finding the edit causes refuses it. The write runs both checks again as its ``recheck``, once its plan is staged and the path classified
   and before anything moves, so a checkout or a save of another assembly file in between refuses the edit too.
4. *The write.* The one-path write (:func:`~benchhand_core.project.onepath.write_one_path`) replaces only a file
   that exists: it installs the new bytes when the file holds ``start``, keeps those bytes in a slot under
   ``.benchhand/recovered/``, and succeeds at once when the file already holds the new bytes, as a retry's does.
   Bytes other than ``start``, such as an editor's save since the read, are ``write.conflict``: the call is
   ``refused`` with ``record.read`` of the path as its next action, and the bytes stay. A file that is gone, when
   it is classified or when it would be moved aside, is ``record.missing``: ``record.edit`` creates no file, and
   the agent's own editor creates a new one [C-29]. Nor does it make a folder of the path that was removed during
   the write: that is ``record.missing`` too, and ``write.not_restored`` names the slot that keeps the bytes the
   file held. Every read of the write stops past ``TOML_CAP_BYTES``.

The project must be open in this worktree; one that isn't is the inspection's refusal, such as
``project.not_opened``, and nothing is written."""

from __future__ import annotations

import dataclasses
import os
import stat
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.record.edit_schema import RecordEditInput, RecordEditPayload

from benchhand_core.drawing.cellfit import (
    TEXT_UNSUPPORTED,
    Problem,
    materials_problems,
    part_problems,
    settings_problems,
)
from benchhand_core.drawing.cellfit import UNSUPPORTED as SHEET_UNSUPPORTED
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.project.assembly import ASSEMBLY_DIR, assembly_sources, is_assembly_file
from benchhand_core.project.capture import source_rules
from benchhand_core.project.entities import Unrepresentable, derive_entities, is_project_file
from benchhand_core.project.faults import fault_point
from benchhand_core.project.load import DECISIONS_DIR, MATERIALS_FILE, part_file
from benchhand_core.project.onepath import CONFLICT, OnePathResult, OnePathWrite, sha256_of, write_one_path
from benchhand_core.project.open import CHANGED, Opened, inspect_project
from benchhand_core.project.plan import interrupted
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.prefix_check import prefix_refusal, tag_prefix_of
from benchhand_core.project.read import TOML_CAP_BYTES, Refused, read_bytes
from benchhand_core.project.refs import WorktreeState
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.suggest import TAG_PREFIX_MAX
from benchhand_core.project.write_limits import file_overruns, worsened
from benchhand_core.record.finding import error, pointer
from benchhand_core.storage.inside import LinkedFolderError, open_folder_below
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = ["ID_CHANGED", "PREFIX_TOO_LONG", "TOOL", "UNSUPPORTED", "record_edit_body"]

TOOL = "record.edit"
READ = "record.read"
UNSUPPORTED = "record.edit_unsupported"
ID_CHANGED = "record.project_id_changed"
PREFIX_TOO_LONG = "record.tag_prefix_too_long"
MISSING = "record.missing"

_NO_PROJECT = "the call names no project, so there is no record to edit"
_DECISION = (
    "is a decision, which record.write_decision writes, as proposed, so record.edit doesn't change it and "
    "nothing was written"
)
_DECISION_ACTION = "Update the decision with record.write_decision."
_NO_CONTRACT = (
    "isn't a project file with a contract, such as benchhand.toml, requirements.toml or a part's part.toml, so "
    "record.edit doesn't change it and nothing was written"
)
_NO_CONTRACT_ACTION = "Edit the file with your own editor."
_GONE = (
    "no longer exists, so nothing was written: record.edit changes only a file that exists, and your own editor "
    "creates a new one"
)
_GONE_ACTION = "Create the file with your own editor, or read the project again with record.read."
_CONFLICT_REASON = (
    "the file no longer holds the bytes start names, as after an editor's save, so nothing was written and its "
    "bytes stay as they are"
)
_SHEET_ACTIONS = {
    TEXT_UNSUPPORTED: "Write the value without the character named.",
    SHEET_UNSUPPORTED: "Write one of the values the message names, which the sheet layer draws.",
}
_CHANGED = (
    "benchhand.toml names another project, or the project lives elsewhere, than when this call opened it, so "
    "nothing was written; open the folder again with project.open"
)


def _error(findings: Sequence[Finding]) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=list(findings)))


def _unsupported(path: str) -> Finding | None:
    """``record.edit_unsupported`` for a path that isn't a project file with a contract, or is a decision."""
    parts = PurePosixPath(path).parts
    if parts[:1] == (DECISIONS_DIR,) and path.endswith(".md"):
        return error(UNSUPPORTED, path, _DECISION, action=_DECISION_ACTION)
    if not is_project_file(path):
        return error(UNSUPPORTED, path, _NO_CONTRACT, action=_NO_CONTRACT_ACTION)
    return None


def _checked(path: str, goal: bytes, project_id: str) -> list[Finding]:
    """The findings that refuse ``goal`` as the file ``path``: the save derivation's of the file on its own, and
    ``record.project_id_changed`` for a ``benchhand.toml`` that names another project."""
    derived = derive_entities({path: goal})
    if isinstance(derived, Unrepresentable):
        return list(derived.findings)
    if derived.findings:
        return list(derived.findings)
    if path == CONFIG_FILE and _project_id(derived.settings) != project_id:
        message = (
            f"the edit would set [project] id to something other than this project's, {project_id}, which "
            "identifies it in the store, so nothing was written"
        )
        return [error(ID_CHANGED, path, message, action="Keep [project] id as it is.")]
    return []


def _project_id(settings: dict[str, Any]) -> object:
    table = settings.get("project")
    return table.get("id") if isinstance(table, dict) else None


def _with_project(folder: Path, path: str, goal: bytes) -> list[Finding]:
    """The findings of ``goal`` as the file ``path`` against the project in ``folder``, read bounded: the assembly
    judged whole for an assembly file, and a new ``[build.inputs]`` path for ``benchhand.toml``."""
    found = _overrun_findings(folder, path, goal)
    if is_assembly_file(path):
        return [*found, *_assembly(folder, path, goal)]
    if path == CONFIG_FILE:
        return [*found, *_inputs(folder, goal), *_prefix(folder, goal), *_sheet_values(folder, path, goal)]
    return [*found, *_sheet_values(folder, path, goal)]


def _overrun_findings(folder: Path, path: str, goal: bytes) -> list[Finding]:
    """``record.over_limit`` for each value ``goal`` adds or lengthens past what a build output holds (``write_limits``).
    The record reads a value already past its bound, so an edit that leaves it or shortens it is let through: it is how
    the value is fixed."""
    now = list(file_overruns(path, _toml(goal)))
    if not now:
        return []
    held = read_bytes(folder, path)
    before = [] if isinstance(held, Refused) else list(file_overruns(path, _toml(held)))
    return [each.as_finding() for each in worsened(now, before)]


def _document(data: bytes | Refused) -> dict[str, Any]:
    return {} if isinstance(data, Refused) else dict(_toml(data))


def _toml(data: bytes) -> Mapping[str, Any]:
    try:
        return tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError):
        return {}


def _sheet_problems(path: str, document: dict[str, Any], settings: dict[str, Any]) -> list[Problem]:
    """What no part sheet can hold of ``document`` as the file ``path`` (``benchhand_core.drawing.cellfit``), with
    ``settings`` the project's ``benchhand.toml``."""
    parts = PurePosixPath(path).parts
    if path == CONFIG_FILE:
        return settings_problems(document)
    if path == MATERIALS_FILE:
        return materials_problems(document, settings)
    if len(parts) == 3 and path == part_file(parts[1]):
        return part_problems(document)
    return []


def _sheet_values(folder: Path, path: str, goal: bytes) -> list[Finding]:
    """The finding of each value ``goal`` writes that no part sheet can hold (``benchhand_core.drawing.cellfit``). A
    value the file holds already at the same place is left as it is, so an edit of another value of a file that holds
    one still writes; a list of notes already too long may shrink but not grow. The notes of clearance-only fits,
    which ``interfaces.toml`` adds, are counted by the save's ``schema`` check and the build."""
    settings = _document(goal if path == CONFIG_FILE else read_bytes(folder, CONFIG_FILE))
    now = _document(read_bytes(folder, path))
    held = {(each.at, each.text): each.count for each in _sheet_problems(path, now, settings)}
    return [
        error(
            each.code,
            path,
            f"{each.message(path)}; nothing was written",
            pointer=pointer(*each.at),
            subject=each.field,
            action=_SHEET_ACTIONS.get(each.code, "Shorten the value."),
        )
        for each in _sheet_problems(path, _document(goal), settings)
        if held.get((each.at, each.text), -1) < each.count
    ]


def _assembly(folder: Path, path: str, goal: bytes) -> list[Finding]:
    """The findings of the assembly with ``path`` holding ``goal`` that the edit causes: each one at ``path`` or
    naming it, such as an id another of its files defines too, which names both, and the budget of the folder. A
    finding that only the other files had stays theirs, so it doesn't stop the edit."""
    others = assembly_sources(folder, skip=path)
    if isinstance(others, Finding):
        return [others] if others.path == ASSEMBLY_DIR else []
    derived = derive_entities({**others, path: goal})
    return [each for each in derived.findings if each.path in (path, ASSEMBLY_DIR) or path in each.message]


def _inputs(folder: Path, goal: bytes) -> list[Finding]:
    """``record.missing`` for each ``[build.inputs]`` entry of ``goal`` that names another path than the file on
    disk does and no file a save would capture: a save captures each one, so it couldn't be saved. Whether a save
    captures a path is capture's own rule, :meth:`~benchhand_core.project.capture.SourceRules.named` under the
    rules of ``goal``, which leaves out ``.benchhand/``, ``exports/``, ``.git`` and OS or editor junk."""
    now = read_bytes(folder, CONFIG_FILE)
    was = _input_table(b"" if isinstance(now, Refused) else now)
    rules = source_rules(goal)
    found: list[Finding] = []
    for name, target in _input_table(goal).items():
        if not isinstance(target, str) or was.get(name) == target:
            continue
        if not rules.named(target) or not _a_project_file(folder, target):
            message = (
                f"build.inputs.{name} names {target}, which isn't a file of the project that a save captures, so "
                "no version could be saved with it and nothing was written"
            )
            found.append(error(MISSING, CONFIG_FILE, message, subject=name, action=f"Add {target} first."))
    return found


def _prefix(folder: Path, goal: bytes) -> list[Finding]:
    """``record.tag_prefix_too_long`` when ``goal`` sets a ``[git] tag_prefix`` other than the file's own now, of
    more than ``TAG_PREFIX_MAX`` bytes: a new prefix leaves a version name of the most a save makes room for. A prefix
    the file holds already is left as it is, since a project that holds one reads, builds and saves with it."""
    now = read_bytes(folder, CONFIG_FILE)
    was = _tag_prefix(b"" if isinstance(now, Refused) else now)
    wanted = _tag_prefix(goal)
    if wanted is None or wanted == was or len(wanted.encode()) <= TAG_PREFIX_MAX:
        return []
    message = (
        f"[git] tag_prefix is {len(wanted.encode()):,} bytes, past the {TAG_PREFIX_MAX} that leave a version name "
        "room in a tag of 250 bytes, so nothing was written"
    )
    return [
        error(PREFIX_TOO_LONG, CONFIG_FILE, message, subject="git.tag_prefix", action="Use a shorter prefix.")
    ]


def _tag_prefix(data: bytes) -> str | None:
    try:
        document = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError):
        return None
    table = document.get("git")
    prefix = table.get("tag_prefix") if isinstance(table, dict) else None
    return prefix if isinstance(prefix, str) else None


def _input_table(data: bytes) -> Mapping[str, Any]:
    build_table = _toml(data).get("build")
    inputs = build_table.get("inputs") if isinstance(build_table, dict) else None
    return inputs if isinstance(inputs, dict) else {}


def _a_project_file(folder: Path, target: str) -> bool:
    """Whether ``target``, a path capture's rules name, holds a file, or a link, below the project folder, reached
    with no link followed, as a save reads it."""
    parts = PurePosixPath(target).parts
    try:
        fd = open_folder_below(folder, parts[:-1])
    except (LinkedFolderError, OSError):
        return False
    if fd is None:
        return False
    try:
        mode = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False).st_mode
    except OSError:
        return False
    finally:
        os.close(fd)
    return stat.S_ISREG(mode) or stat.S_ISLNK(mode)


def _admitted(opened: Opened, store: Store) -> Finding | None:
    """The refusal of a project that changed since the call opened it, read again under its lock: another project,
    folder or worktree is ``project.changed``, and an interrupted multi-file write ``write.interrupted``."""
    again = inspect_project(opened.folder)
    if not isinstance(again, Opened):
        return again.finding
    if (again.project_id, again.worktree_id, again.project_path) != (
        opened.project_id,
        opened.worktree_id,
        opened.project_path,
    ):
        return error(CHANGED, CONFIG_FILE, _CHANGED)
    site = PlanSite(
        store, WorktreeState(opened.project_id, opened.worktree_id), opened.folder, opened.project_path
    )
    pending = interrupted(site)
    return None if pending is None else pending.model_copy(update={"severity": Severity.error})


def _refusals(opened: Opened, store: Store, write: OnePathWrite) -> list[Finding]:
    """What refuses ``write`` in the project as it is now: its admission again, then the edit against the files a
    save reads beside it."""
    if (refusal := _admitted(opened, store)) is not None:
        return [refusal]
    if (refusal := _prefix_overlap(opened, store, write)) is not None:
        return [refusal]
    return _with_project(opened.folder, write.path, write.goal)


def _prefix_overlap(opened: Opened, store: Store, write: OnePathWrite) -> Finding | None:
    """For a ``benchhand.toml`` whose edit changes ``[git] tag_prefix``, the refusal of the new prefix
    (:func:`~benchhand_core.project.prefix_check.prefix_refusal`): an invalid one, or one that overlaps another
    project's tags, so the save's own refusal comes before anything is committed. An edit that leaves the prefix
    as it is, whatever it was, is never refused for it."""
    if write.path != CONFIG_FILE:
        return None
    now = read_bytes(opened.folder, CONFIG_FILE)
    prefix = tag_prefix_of(write.goal)
    if prefix == tag_prefix_of(None if isinstance(now, Refused) else now):
        return None
    return prefix_refusal(store.repo, opened.project_id, opened.project_path, prefix)


def _written(opened: Opened, write: OnePathWrite) -> Envelope:
    """Under the project's store lock: admit the project again and check the edit against it, then run ``write``,
    which checks both once more after its plan is staged and the path classified, before anything moves, so a
    checkout or an editor's save in between refuses it too."""
    store = find_store(opened.folder)
    if not isinstance(store, Store):
        raise RuntimeError(f"{opened.folder} is no longer in the repository it was opened in")

    def recheck() -> Finding | None:
        return next(iter(_refusals(opened, store, write)), None)

    try:
        with hold_store_lock(store.common_dir, opened.project_id):
            fault_point("edit.locked")
            if found := _refusals(opened, store, write):
                return _error(found)
            result = write_one_path(opened.folder, dataclasses.replace(write, recheck=recheck))
    except StorageBusyError as busy:
        return _error([busy.finding()])
    return _answer(write, result)


def _answer(write: OnePathWrite, result: OnePathResult) -> Envelope:
    """ok with the new sha256, ``refused`` with ``record.read`` as the next action on a ``write.conflict``, and an
    error for a file that is gone or any other refusal."""
    if result.written:
        payload = RecordEditPayload(path=write.path, sha256=sha256_of(write.goal))
        return build(
            ResultParts(
                status=EnvelopeStatus.ok,
                payload=payload.model_dump(mode="json"),
                findings=list(result.findings),
            )
        )
    if result.missing:
        return _error([error(MISSING, write.path, _GONE, action=_GONE_ACTION), *result.findings])
    if any(each.code == CONFLICT for each in result.findings):
        reread = EnvelopeNextAction(
            tool=READ,
            arguments={"path": write.path},
            reason="read the file as it is now, then edit it from there",
            needs_user=False,
        )
        return build(
            ResultParts(
                status=EnvelopeStatus.refused,
                findings=list(result.findings),
                reason=_CONFLICT_REASON,
                next_actions=[reread],
            )
        )
    return _error(result.findings)


def record_edit_body() -> ToolBody:
    """The body of ``record.edit``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, RecordEditInput):
            raise TypeError("record.edit runs only on its validated arguments")
        path = arguments.path
        root = call.context.project_root
        if root is None:
            return _error([error(NO_PROJECT, path, _NO_PROJECT)])
        if (refusal := _unsupported(path)) is not None:
            return _error([refusal])
        opened = inspect_project(root)
        if not isinstance(opened, Opened):
            return _error([opened.finding])
        goal = arguments.text.encode("utf-8")
        if found := _checked(path, goal, opened.project_id):
            return _error(found)
        write = OnePathWrite(path, arguments.start, goal, limit=TOML_CAP_BYTES, existing=True)
        return _written(opened, write)

    return body
