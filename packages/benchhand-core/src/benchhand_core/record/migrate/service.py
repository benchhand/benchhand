# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""migrate(): the dry run of converting a prototype hw/ record (record_version 2, or PR #319's record version
1) to record version 3. Migrate is deprecated (spec 003, FR-002, owner answer 003-Q4): its dry run and its
rules stay, because the in-memory upgrade of sealed version 2 snapshots uses the rules (`sealed.py`).

A dry run writes nothing under the project. It reads the record under hw/, where the prototype left it, and
returns every file change (the rules applied and a unified diff) and every finding. It validates a real copy
of the migrated record in a temporary directory, with the files under design/ as a future apply would copy
them, so `remaining` lists what the migration cannot fix.

Apply, `--resume` and undo() refuse with `migrate.deprecated` and write nothing: no benchhand code path writes
under hw/. A future apply copies the authored files from hw/ to design/ and leaves hw/ untouched
(docs/contract/record-migration.md); nothing is built for it now.
"""

from __future__ import annotations

import difflib
import errno
import os
import re
import shutil
import stat
import tempfile
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

from benchhand_contracts.models.record.product_schema import FlowDefinition
from pydantic import ValidationError

from benchhand_core.flow.decision_writer import DeclaredEdges, declared_edges
from benchhand_core.record import documents
from benchhand_core.record.errors import (
    RECORD_VERSION,
    SOURCE_VERSIONS,
    RecordError,
    RecordMissingError,
    RecordTooLargeError,
)
from benchhand_core.record.finding import Finding, Severity, error, info
from benchhand_core.record.formats import FormatError, parse_yaml
from benchhand_core.record.migrate import inventory as scanning
from benchhand_core.record.migrate import legacy_assembly
from benchhand_core.record.migrate.hand_edits import (
    BENCH_SUB_BUILD,
    FIT_LIMITS,
    HAND_EDIT_CODES,
    PLACEMENT_UNCHECKED,
    RETAINED_BY_SCALAR,
    explains,
)
from benchhand_core.record.migrate.inventory import Inventory, ScanError
from benchhand_core.record.migrate.rules import rewrite, rules_for
from benchhand_core.record.migrate.unit_install import unit_install_refusals
from benchhand_core.record.rules import run_limits
from benchhand_core.record.rules.assembly_steps import PLACE_UNRETAINED
from benchhand_core.record.rules.stage_documents import (
    FlowUnreadableError,
    StageOutputs,
    known_profile,
    shipped_flow,
    stage_outputs,
)
from benchhand_core.record.store import project_file, read_bounded
from benchhand_core.record.validate import validate

# The prototype product.yaml under hw/, the one file whose record_version picks the rules.
_LEGACY_PRODUCT = documents.legacy(documents.PRODUCT.path)


class MigrationStatus(StrEnum):
    current = "current"  # already record_version 3; nothing to do
    ready = "ready"  # a dry run whose changes apply cleanly
    refused = "refused"  # a refusal, or the migrated record does not validate; nothing was written


def _lines(text: str) -> list[str]:
    """`text`'s lines, each with its line break; only LF ends a line (a CR stays at the end of its line)."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


@dataclass(frozen=True)
class FileChange:
    path: str  # relative to the project root, with / separators
    rules: tuple[str, ...]  # the ids of the rules that changed it, in the order they ran
    before: str
    after: str

    def diff(self) -> str:
        """The unified diff of the change, with git's a/ and b/ prefixes."""
        lines = difflib.unified_diff(
            _lines(self.before),
            _lines(self.after),
            fromfile=f"a/{self.path}",
            tofile=f"b/{self.path}",
        )
        no_newline = "\n\\ No newline at end of file\n"
        return "".join(line if line.endswith("\n") else line + no_newline for line in lines)


@dataclass(frozen=True)
class Migration:
    """What migrate() or undo() found. Neither writes anything under the project."""

    status: MigrationStatus
    from_version: int | None
    changes: tuple[FileChange, ...] = ()
    findings: tuple[Finding, ...] = ()  # what the checks and the rules report: notes and refusals
    remaining: tuple[Finding, ...] = ()  # validation findings of the migrated record

    @property
    def refusals(self) -> tuple[Finding, ...]:
        found = (*self.findings, *self.remaining)
        return tuple(finding for finding in found if finding.severity == Severity.error)


def _blocking(findings: tuple[Finding, ...] | list[Finding]) -> bool:
    return any(finding.severity == Severity.error for finding in findings)


def _refused(from_version: int | None, *findings: Finding) -> Migration:
    return Migration(MigrationStatus.refused, from_version, findings=findings)


# --- reading --------------------------------------------------------------------------------------------


def _version_refusal(found: object) -> Finding:
    shown = "missing" if found is None else repr(found)[:40]
    return error(
        "record.version_unsupported",
        _LEGACY_PRODUCT,
        f"record_version {shown} is not one the migration reads: it converts the prototype's record_version "
        f"2 (and the record version 1 of prototype PR #319) to {RECORD_VERSION}",
        pointer="/record_version",
        action="Open the record with the benchhand release that wrote it; nothing was changed.",
    )


def _unreadable(path: str, reason: str) -> Finding:
    return error(
        "record.unreadable",
        path,
        reason[:300],
        action="Fix the file so that it reads as its format, then migrate again; nothing was changed.",
    )


def _hw_link(root: Path) -> Finding | None:
    hw = root / documents.LEGACY
    if not hw.is_symlink():
        return None
    return error(
        "migrate.symlink_hw",
        documents.LEGACY,
        f"{documents.LEGACY}/ is a symbolic link to {hw.resolve()}; the migration reads the record of this "
        "project only",
        action="Run the migration in the project that holds the record, or replace the link with the "
        "directory; nothing was read or changed.",
    )


def _is_link(path: Path) -> bool:
    try:
        return stat.S_ISLNK(os.lstat(path).st_mode)
    except FileNotFoundError:
        return False


def source_version(root: Path) -> tuple[int | None, Any, tuple[Finding, ...]]:
    """The record_version of hw/product.yaml and its parsed data, or the findings that refuse the record."""
    path = _LEGACY_PRODUCT
    if not (root / documents.LEGACY).is_dir():
        missing = RecordMissingError(documents.LEGACY, f"the project has no {documents.LEGACY}/ directory")
        return None, None, tuple(missing.findings())
    try:
        data = parse_yaml(read_bounded(project_file(root, path), path).decode("utf-8"))
    except FileNotFoundError:
        return None, None, tuple(RecordMissingError(path).findings())
    except RecordError as refusal:  # past its byte bound, or resolving outside the project
        return None, None, tuple(refusal.findings())
    except (OSError, UnicodeDecodeError, FormatError) as failure:
        return None, None, (_unreadable(path, f"cannot read: {failure}"),)
    found = data.get("record_version") if isinstance(data, dict) else None
    if isinstance(found, bool) or found not in (*SOURCE_VERSIONS, RECORD_VERSION):
        return None, data, (_version_refusal(found),)
    return found, data, ()


# --- planning -------------------------------------------------------------------------------------------


def _migrate_file(root: Path, path: str) -> tuple[FileChange | None, list[Finding]]:
    try:
        before = read_bounded(project_file(root, path), path).decode("utf-8")
    except RecordError as refusal:  # past its byte bound, or resolving outside the project
        return None, refusal.findings()
    except (OSError, UnicodeDecodeError) as failure:
        return None, [_unreadable(path, f"cannot read: {failure}")]
    rewritten = rewrite(path, before)
    findings = list(rewritten.findings)
    if rewritten.unreadable is not None:
        return None, [*findings, _unreadable(path, rewritten.unreadable)]
    change = FileChange(path, rewritten.applied, before, rewritten.text) if rewritten.text != before else None
    return change, findings


def _layout_findings(inventory: Inventory, changes: list[FileChange]) -> list[Finding]:
    return [
        error(
            "migrate.unsupported_layout",
            change.path,
            "this file is a symbolic link; a migration replaces a file, not a link",
            action="Replace the link with a copy of the file it points to, then migrate again.",
        )
        for change in changes
        if change.path in inventory.links
    ]


def _frozen_anchor(product: Any) -> Finding | None:
    """A frozen prototype record is refused whatever the rules would change: the freeze's acceptance digest
    states the bytes of the ledgers and the artifacts they cite."""
    flow = product.get("flow") if isinstance(product, dict) else None
    if not isinstance(flow, dict) or "frozen" not in flow:
        return None
    return error(
        "migrate.frozen_anchor",
        _LEGACY_PRODUCT,
        "the record is frozen (flow.frozen): its acceptance digest (flow.frozen.evidence_sha256) states the "
        "bytes of the record it froze, and a migrated record cannot keep that anchor",
        pointer="/flow/frozen",
        action="A frozen record cannot be migrated: its freeze cannot be re-anchored until the Phase 2 "
        "flow engine records an engineering change for it; nothing was changed.",
    )


_ASSEMBLY = documents.legacy(documents.ASSEMBLY.path)
_LAYOUT = "migrate.unsupported_layout"


def _hand_edit(finding: Finding, inventory: Inventory) -> bool:
    """Whether `finding` leaves the file's text as it was and names a hand edit, so the copy is still validated: a
    hand-edit rule's, or the bench row's refusal of an assembly layout it can't edit (the validator judges the
    assembly the probe copy holds, as the hand edits would leave it). A link's refusal is not one."""
    if finding.code in HAND_EDIT_CODES:
        return True
    return finding.code == _LAYOUT and finding.path == _ASSEMBLY and finding.path not in inventory.links


@dataclass(frozen=True)
class _Plan:
    migration: Migration
    inventory: Inventory
    validate: bool = (
        False  # the migrated copy can be validated: a plan that is ready, or refused by hand edits only
    )


def _plan(root: Path, from_version: int, product: Any) -> _Plan:
    empty = Inventory((), frozenset())
    frozen = _frozen_anchor(product)
    if frozen is not None:
        return _Plan(_refused(from_version, frozen), empty)
    try:
        inventory, findings = scanning.scan(root)
    except ScanError as failure:
        return _Plan(_refused(from_version, failure.finding()), empty)
    if _blocking(findings):  # a link out of the project, or to a directory: read nothing
        return _Plan(_refused(from_version, *findings), inventory)
    changes: list[FileChange] = []
    for path in inventory.readable():
        if not rules_for(path):
            continue
        change, found = _migrate_file(root, path)
        findings.extend(found)
        if change is not None:
            changes.append(change)
    findings.extend(_layout_findings(inventory, changes))
    status = MigrationStatus.refused if _blocking(findings) else MigrationStatus.ready
    hand_edits_only = all(_hand_edit(f, inventory) for f in findings if f.severity == Severity.error)
    return _Plan(Migration(status, from_version, tuple(changes), tuple(findings)), inventory, hand_edits_only)


@dataclass(frozen=True)
class _ProfileFlow:
    """What the migrated copy is validated against: the stage outputs and declared edges of the record's flow."""

    outputs: StageOutputs
    edges: DeclaredEdges


def _pin(product: dict[str, Any]) -> tuple[FlowDefinition | None, bool]:
    """hw/product.yaml's flow profile pin, `flow.definition`, None when it names none, and whether it is a known
    one. A `flow` or `flow.definition` that isn't one is an unknown pin."""
    flow = product.get("flow")
    definition = flow.get("definition") if isinstance(flow, dict) else None
    if definition is None:
        return None, flow is None or isinstance(flow, dict)
    try:
        pin = FlowDefinition.model_validate(definition)
    except ValidationError:
        return None, False
    return pin, known_profile(pin)


def _profile_flow(product: dict[str, Any]) -> _ProfileFlow:
    """The stage outputs and edges of the packaged flow `product` pins: the legacy flow for no pin, and hybrid
    revision 1's or 2's for its pin. An unknown pin keeps the legacy stage outputs and declares no edge, so every gate
    decision's transition is undeclared (FR-016). FlowUnreadableError when the packaged flow doesn't read."""
    pin, known = _pin(product)
    flow = shipped_flow(pin if known else None)
    return _ProfileFlow(stage_outputs(flow), declared_edges(flow) if known else frozenset())


def _validate_copy(
    root: Path, inventory: Inventory, changes: tuple[FileChange, ...], profile: _ProfileFlow
) -> tuple[tuple[Finding, ...], list[Finding]]:
    """The validation findings of a real copy of the migrated record, its files under design/ as a future
    apply copies them, against `profile`'s stage outputs and declared edges, and any refusal or cleanup warning about
    the copy itself. A copy that can't be made (no room, no permission) is the finding `migrate.copy_failed`. The
    temporary directory is removed whatever happens, an error that escapes included."""
    notes: list[Finding] = []
    directory: Path | None = None
    try:
        directory = Path(tempfile.mkdtemp(prefix="benchhand-migrate-"))
        copy = directory / "project"
        refusals = _copy(root, inventory, changes, copy)
        found = (
            ((), refusals)
            if refusals
            else (tuple(validate(copy, stage_outputs=profile.outputs, edges=profile.edges)), [])
        )
    except OSError as failure:
        found = (), [_copy_failed(failure)]
    finally:
        if directory is not None:
            notes.extend(_removed(directory))
    return found[0], [*found[1], *notes]


def _removed(directory: Path) -> list[Finding]:
    """Remove the temporary `directory`; a warning when it can't be."""
    try:
        shutil.rmtree(directory)
    except OSError as failure:
        return [_cleanup_failed(failure, f"Delete {directory} by hand.")]
    return []


def _copy(root: Path, inventory: Inventory, changes: tuple[FileChange, ...], copy: Path) -> list[Finding]:
    """Make the validation copy at `copy`, with `changes` written over it; the refusals that stop it: a file past
    its byte bound, resolving outside the project, one that isn't a regular file, the copy's byte budget (the rewritten
    bytes count), a read or write that failed, or a copy that doesn't hold what the scan found."""
    try:
        rewritten = {change.path: change.after.encode("utf-8") for change in changes}
        scanning.copy_for_validation(root, inventory, copy, rewritten)
        incomplete = scanning.copy_complete(inventory, copy)
    except ScanError as failure:
        return [failure.finding()]
    except RecordError as refusal:
        return refusal.findings()
    except OSError as failure:
        return [_copy_failed(failure)]
    return [] if incomplete is None else [incomplete]


def _copy_failed(failure: OSError) -> Finding:
    """A fixed message with the errno's symbolic name: the system's own text can name a host path."""
    name = errno.errorcode.get(failure.errno) if failure.errno is not None else None
    return error(
        "migrate.copy_failed",
        documents.LEGACY,
        f"the validation copy of the record could not be made: the system refused it ({name or 'unknown'})",
        action="Free space on the temporary volume or fix the file's permissions, then migrate again; nothing was "
        "changed.",
    )


def _cleanup_failed(failure: OSError, fix: str) -> Finding:
    return Finding(
        code="migrate.cleanup_failed",
        severity=Severity.warning,
        path=documents.LEGACY,
        message=f"cannot remove it: {failure.strerror or failure}",
        action=fix,
    )


def _copy_text(root: Path, plan: _Plan, path: str) -> str | None:
    """The text of `path`, a file under hw/, as the copy holds it: its change's, or the file's own; None when it
    doesn't read."""
    own = next((change for change in plan.migration.changes if change.path == path), None)
    if own is not None:
        return own.after
    try:
        return read_bounded(root / path, path).decode("utf-8")
    except (OSError, UnicodeDecodeError, RecordTooLargeError):
        return None


def _fit_documents(root: Path, plan: _Plan) -> dict[str, Any]:
    """The parsed copy of each file that a fit refusal names, None for one that doesn't read: `explains` checks
    that the fit holds no other undeclared key."""
    found: dict[str, Any] = {}
    for path in {f.path for f in plan.migration.findings if f.code == FIT_LIMITS and f.path is not None}:
        text = _copy_text(root, plan, path)
        try:
            found[path] = None if text is None else parse_yaml(text)
        except FormatError:
            found[path] = None
    return found


def _unjudged(root: Path, plan: _Plan, remaining: tuple[Finding, ...]) -> tuple[Finding, ...]:
    """`remaining` without the findings that a hand-edit finding explains (`explains`): the finding names the item
    and its fix, and the same violation as a schema error names none. Every other finding stays, a schema error of
    the same file included."""
    documents_of = _fit_documents(root, plan)
    refusals = [
        (scanning.copied(finding.path), finding, documents_of.get(finding.path))
        for finding in plan.migration.findings
        if finding.code in HAND_EDIT_CODES and finding.path is not None
    ]
    return tuple(
        found
        for found in remaining
        if not any(explains(refusal, path, found, document) for path, refusal, document in refusals)
    )


def _unchecked(reason: str) -> Finding:
    """The note that the placement probe (`_hidden`) was skipped, and why."""
    return info(
        PLACEMENT_UNCHECKED,
        _ASSEMBLY,
        f"the place steps of the assembly were not checked: {reason}, so the dry run reports no "
        "assembly.place_unretained for it",
        action="Fix the refusals of this file, then migrate again: its place steps are checked once it reads.",
    )


def _assembly_edit(root: Path, plan: _Plan) -> tuple[FileChange | None, str | None]:
    """The assembly of `plan` with its refused forms edited as the hand edits would, as a change that only the
    probe copy takes, or why it can't be made; neither when no refusal is one of those forms."""
    codes = {finding.code for finding in plan.migration.findings if finding.path == _ASSEMBLY}
    if not codes & {BENCH_SUB_BUILD, RETAINED_BY_SCALAR, _LAYOUT}:
        return None, None
    before = _copy_text(root, plan, _ASSEMBLY)
    edited = None if before is None else legacy_assembly.as_edited(before)
    if before is None or edited is None:
        return None, "its text can't be edited as the hand edits would leave it"
    try:
        edited.encode("utf-8")
    except UnicodeEncodeError:
        return None, "it holds a character that UTF-8 can't write, such as an escaped lone surrogate"
    return FileChange(_ASSEMBLY, (), before, edited), None


# The findings of a document that the reader refused whole, so that the validator judged nothing in it.
_UNREAD = frozenset({"record.schema", "record.unreadable", "record.too_large", "record.missing"})


def _unread(found: tuple[Finding, ...]) -> Finding | None:
    """The first finding that refuses the probe's assembly itself, so that the validator read none of its steps."""
    path = scanning.copied(_ASSEMBLY)
    return next((f for f in found if f.path == path and f.code in _UNREAD), None)


def _hidden(
    root: Path, plan: _Plan, judged: tuple[Finding, ...], profile: _ProfileFlow
) -> tuple[tuple[Finding, ...], tuple[Finding, ...]]:
    """What the refusals of the assembly's hand edits hide from the validation of the copy, and the notes about
    the probe. The validator never reads an assembly with a bench step with no `sub_build` or a scalar
    `retained_by`, so it judges no step of it. A second copy holds the assembly as the hand edits would leave it,
    and what that copy's validation finds about the steps (the place steps with no `retained_by`, and the schema
    errors that the refused form masked) is added to `judged`, the findings of the first copy. Nothing else of it
    is kept: its sub-builds are the dry run's placeholders. A probe that can't be written, or whose assembly still
    doesn't read, checks no place step: the note `migrate.placement_unchecked` says so and why."""
    edit, skipped = _assembly_edit(root, plan)
    if edit is None:
        return (), () if skipped is None else (_unchecked(skipped),)
    others = tuple(change for change in plan.migration.changes if change.path != edit.path)
    found, notes = _validate_copy(root, plan.inventory, (*others, edit), profile)
    kept = tuple(
        f
        for f in _unjudged(root, plan, found)
        if f.code in (PLACE_UNRETAINED, "record.schema") and f not in judged
    )
    errors = tuple(note for note in notes if note.severity == Severity.error)
    unread = _unread(found)
    if unread is None:
        return (*kept, *errors), ()
    where = f" at {unread.pointer}" if unread.pointer else ""
    reason = f"the assembly as the hand edits would leave it still doesn't read ({unread.code}{where})"
    return (*kept, *errors), (_unchecked(reason),)


def _checked(root: Path, from_version: int, product: Any, profile: _ProfileFlow) -> _Plan:
    """The plan, with the validation of its migrated copy in `remaining`."""
    plan = _plan(root, from_version, product)
    if not plan.validate:
        return plan
    remaining, notes = _validate_copy(root, plan.inventory, plan.migration.changes, profile)
    remaining = _unjudged(root, plan, remaining)
    hidden, probe_notes = _hidden(root, plan, remaining, profile)
    remaining = (*remaining, *hidden)
    findings = (*plan.migration.findings, *notes, *probe_notes, *unit_install_refusals(remaining))
    refused = plan.migration.status == MigrationStatus.refused or _blocking(remaining) or _blocking(notes)
    status = MigrationStatus.refused if refused else MigrationStatus.ready
    return _Plan(
        replace(plan.migration, status=status, findings=findings, remaining=remaining), plan.inventory
    )


def _current(root: Path, profile: _ProfileFlow) -> Migration:
    """A record_version 3 record under hw/: nothing to migrate, with the validation of its copy."""
    note = info(
        "migrate.current",
        _LEGACY_PRODUCT,
        f"the record is already record_version {RECORD_VERSION}; nothing to migrate",
        pointer="/record_version",
    )
    try:
        inventory, findings = scanning.scan(root)
    except ScanError as failure:
        return _refused(RECORD_VERSION, failure.finding())
    if _blocking(findings):
        return _refused(RECORD_VERSION, *findings)
    remaining, notes = _validate_copy(root, inventory, (), profile)
    status = MigrationStatus.refused if _blocking(notes) else MigrationStatus.current
    return Migration(status, RECORD_VERSION, findings=(note, *findings, *notes), remaining=remaining)


# --- refusing -------------------------------------------------------------------------------------------


def _deprecated(what: str) -> Finding:
    """The refusal of migrate's apply, --resume and --undo (FR-002, owner answer 003-Q4)."""
    return error(
        "migrate.deprecated",
        documents.LEGACY,
        f"record migrate is deprecated, so its {what} writes nothing: no benchhand code path writes under "
        f"{documents.LEGACY}/",
        action="Run the dry run to see what the migration would change; nothing was changed.",
    )


def _linked(relative: str, what: str) -> Finding:
    return error(
        "migrate.unsupported_layout",
        relative,
        f"{relative} is a symbolic link; the service does not {what} through one",
        action="Replace the link with the directory or file it points to, then run the command again; "
        "nothing was changed.",
    )


def migrate(  # noqa: PLR0913  (each limit in force is an argument)
    root: Path,
    *,
    apply: bool = False,
    resume: bool = False,
    max_depth: int | None = None,
    quote_max_chars: int | None = None,
    yaml_max_bytes: int | None = None,
) -> Migration:
    """The dry run of migrating the prototype record under hw/ of the project at `root` to record version 3.
    `apply` and `resume` refuse with migrate.deprecated and read nothing. `max_depth`, `quote_max_chars` and
    `yaml_max_bytes` are the run's resolved `assembly.max_depth`, `record.quote_max_chars` and
    `record.yaml_max_bytes`, in force from the first read of hw/product.yaml through the validation of the copy."""
    if apply or resume:
        return _refused(None, _deprecated("--resume" if resume else "--apply"))
    with run_limits.in_force(depth=max_depth, quote=quote_max_chars, yaml_bytes=yaml_max_bytes):
        return _dry_run(root)


def _dry_run(root: Path) -> Migration:
    """`migrate`'s dry run of the project at `root`, with the run's limits in force."""
    root = root.absolute()
    link = _hw_link(root)
    if link is not None:
        return _refused(None, link)
    root = root.resolve()
    if _is_link(root / _LEGACY_PRODUCT):
        return _refused(None, _linked(_LEGACY_PRODUCT, "read the record version"))
    found, product, refusals = source_version(root)
    if refusals or found is None:
        return _refused(found, *refusals)
    try:  # the record's packaged flow; a flow that doesn't read refuses the dry run (FR-026)
        profile = _profile_flow(product)
    except FlowUnreadableError as failure:
        return _refused(found, failure.finding())
    if found == RECORD_VERSION:
        return _current(root, profile)
    return _checked(root, found, product, profile).migration


def undo(_backup: Path) -> Migration:  # the --undo BACKUP argument, refused whatever it names
    """Refuse with migrate.deprecated: there is no apply to undo, and nothing is read or written."""
    return _refused(None, _deprecated("--undo"))
