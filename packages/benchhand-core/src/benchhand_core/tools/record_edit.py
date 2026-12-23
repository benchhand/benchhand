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
3. *The write.* Under the project's store lock, the one-path write (:func:`~benchhand_core.project.onepath
   .write_one_path`) installs the new bytes when the file holds ``start``, keeps those bytes in a slot under
   ``.benchhand/recovered/``, and succeeds at once when the file already holds the new bytes, as a retry's does.
   Bytes other than ``start``, such as an editor's save since the read, are ``write.conflict``: the call is
   ``refused`` with ``record.read`` of the path as its next action, and the bytes stay. A file that is gone is
   ``record.missing``: ``record.edit`` creates no file, and the agent's own editor creates a new one [C-29].

The project must be open in this worktree; one that isn't is the inspection's refusal, such as
``project.not_opened``, and nothing is written."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.record.edit_schema import RecordEditInput, RecordEditPayload

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.project.entities import Unrepresentable, derive_entities, is_project_file
from benchhand_core.project.load import DECISIONS_DIR
from benchhand_core.project.onepath import CONFLICT, OnePathWrite, sha256_of, write_one_path
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.project.read import TOML_CAP_BYTES
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.project.slots import observe
from benchhand_core.project.store import Store, find_store
from benchhand_core.record.finding import error
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = ["ID_CHANGED", "TOOL", "UNSUPPORTED", "record_edit_body"]

TOOL = "record.edit"
READ = "record.read"
UNSUPPORTED = "record.edit_unsupported"
ID_CHANGED = "record.project_id_changed"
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


def _exists(target: Path, path: str) -> Callable[[], Finding | None]:
    """A check, run under the lock before anything moves, that the file is still there: the one-path write would
    create a file that is gone."""

    def check() -> Finding | None:
        if observe(target).sha256 is None:
            return error(MISSING, path, _GONE, action=_GONE_ACTION)
        return None

    return check


def _written(opened: Opened, write: OnePathWrite) -> Envelope:
    """Run ``write`` under the project's store lock and answer: ok with the new sha256, ``refused`` with
    ``record.read`` as the next action on a ``write.conflict``, an error for any other refusal."""
    store = find_store(opened.folder)
    if not isinstance(store, Store):
        raise RuntimeError(f"{opened.folder} is no longer in the repository it was opened in")
    try:
        with hold_store_lock(store.common_dir, opened.project_id):
            result = write_one_path(opened.folder, write)
    except StorageBusyError as busy:
        return _error([busy.finding()])
    if result.written:
        payload = RecordEditPayload(path=write.path, sha256=sha256_of(write.goal))
        return build(
            ResultParts(
                status=EnvelopeStatus.ok,
                payload=payload.model_dump(mode="json"),
                findings=list(result.findings),
            )
        )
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
        target = opened.folder / path
        write = OnePathWrite(path, arguments.start, goal, limit=TOML_CAP_BYTES, recheck=_exists(target, path))
        return _written(opened, write)

    return body
