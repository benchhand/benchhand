# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``version.save``, ``version.list``, ``version.diff`` and ``version.restore`` tool bodies (design-v8.7 §§4, 5
Named save and Restore, 8; bead bhn-gp6tx.12, M2.11).

Each body is the MCP surface of a core, and adds no rule of its own:

- ``version.save`` runs the named save (:func:`~benchhand_core.project.named_save.save_version`) with the machine
  library of the run's environment and home. A version saved, or found again by its ``op_id``, is ``ok`` with the
  save's findings and ``published: true``; a refusal, and a save whose version exists and whose settlement waits for
  the next open or mutator, is an error with the core's findings, as the core gave them, and the core's
  ``published``: false when no tag was made, true when it was. A save whose own save check failed is refused with
  ``save.checks_failed``, each error finding of the failed checks and a ``version.save`` next action, and makes no
  tag (bead bhn-v9chz).
- ``version.list`` lists the project's saved versions (:func:`~benchhand_core.project.versions.saved_versions`),
  each with the facts of its manifest kept small, in semver order, in pages
  (:mod:`~benchhand_core.tools.version_list_page`), and the mainline version the next save follows. A tag that
  names the project and isn't a version a save of it wrote is left out, with ``version.tag_damaged``. Past
  :data:`LISTED_CAP` versions the newest are listed, with ``version.list_capped``.
- ``version.diff`` gives :func:`~benchhand_core.project.version_diff.diff_versions`. A side named ``@working`` is
  the live project folder, read without a lock or a git write; the machine library is that of the run's environment.
  While ``<W>/intent`` exists, before or after the read, it is ``write.interrupted``, and a site that changed during
  the read is the finding of :func:`~benchhand_core.project.open.recheck_site`.
- ``version.restore`` runs :func:`~benchhand_core.project.restore.restore_version`. A plan that finished gives the
  reply it stored, its direction and the commit it ended at: ``resume`` is ``ok`` with the version that commit's
  manifest names, and ``abort`` an error with ``restore.aborted``. One that stopped with its intent kept, as after
  a ``write.conflict``, is an error with the plan's findings, and ``write.interrupted`` when none of them is an
  error, so a restore never reads as done before its files are.

The project must be open in this worktree; one that isn't is the inspection's refusal, such as
``project.not_opened``, and nothing is written."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus, Verdict
from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.store.manifest_schema import ManifestAuthor
from benchhand_contracts.models.version.diff_schema import VersionDiffInput
from benchhand_contracts.models.version.list_schema import VersionListInput
from benchhand_contracts.models.version.restore_schema import VersionRestoreInput
from benchhand_contracts.models.version.save_schema import VersionSaveInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.advisory import current_stage
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.machines.library import Library, read_library
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.project.named_save import (
    CHECKS_FAILED,
    Saved,
    SaveRequest,
    SaveStopped,
    check_version,
    save_version,
)
from benchhand_core.project.open import Opened, handle_site, inspect_project, recheck_site
from benchhand_core.project.plan import ABORT, interrupted
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.restore import restore_version
from benchhand_core.project.stage_record import edited_stage
from benchhand_core.project.suggest import Suggestion
from benchhand_core.project.version_diff import (
    WORKING,
    VersionsDiff,
    Working,
    diff_payload,
    diff_versions,
    read_working,
)
from benchhand_core.project.version_list import list_versions
from benchhand_core.project.versions import (
    read_manifest,
)
from benchhand_core.record.finding import error, info, warning
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock
from benchhand_core.tools.op_ids import op_id_of
from benchhand_core.tools.version_list_page import list_page

__all__ = [
    "version_diff_body",
    "version_list_body",
    "version_restore_body",
    "version_save_body",
]

ARGUMENT_INVALID = "chain.validation.argument_invalid"
INTERRUPTED = "write.interrupted"
ABORTED = "restore.aborted"
RECORD_INVALID = "write.record_invalid"
_NO_PROJECT = "the call names no project, so it has no versions to read or write"
_PROJECT = "."
_SAVE_AGAIN = EnvelopeNextAction(
    tool="version.save",
    reason="the save checks failed, so no version was made: fix what the error findings name, then save again",
    needs_user=False,
)

type Directory = Callable[[], Path | None]
"""Where the machine library is, asked once per call."""


def _error(
    findings: Sequence[Finding],
    payload: dict[str, Any] | None = None,
    next_actions: Sequence[EnvelopeNextAction] = (),
) -> Envelope:
    return build(
        ResultParts(
            status=EnvelopeStatus.error, payload=payload, findings=list(findings), next_actions=next_actions
        )
    )


def _ok(payload: dict[str, Any], findings: Sequence[Finding] = ()) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.ok, payload=payload, findings=list(findings)))


def _opened(call: CallState) -> Opened | Envelope:
    """The project the call names, open in this worktree, or the error that stops the call."""
    root = call.context.project_root
    if root is None:
        return _error([error(NO_PROJECT, _PROJECT, _NO_PROJECT)])
    opened = inspect_project(root)
    return opened if isinstance(opened, Opened) else _error([opened.finding])


def _site(call: CallState) -> PlanSite | Envelope:
    """The project's site as its repository names it now, for a read of its versions."""
    opened = _opened(call)
    if not isinstance(opened, Opened):
        return opened
    site = handle_site(opened)
    return _error([site]) if isinstance(site, Finding) else site


def _blank_message() -> Envelope:
    message = "the save's message holds only white space, so no version was made; say what the version holds"
    return _error([error(ARGUMENT_INVALID, _PROJECT, message, subject="message")])


# --- version.save -------------------------------------------------------------------------------------------------


def version_save_body(directory: Directory) -> ToolBody:
    """The body of ``version.save`` over the machine library at ``directory()``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, VersionSaveInput):
            raise TypeError("version.save runs only on its validated arguments")
        opened = _opened(call)
        if not isinstance(opened, Opened):
            return opened
        if not arguments.message.strip():
            return _blank_message()
        request = SaveRequest(
            arguments.message,
            op_id_of(arguments),
            version=arguments.version,
            author=ManifestAuthor.agent,
            library=directory(),
        )
        if arguments.dry_run:
            return _dry_run(opened, request)
        try:
            result = save_version(opened, request)
        except StorageBusyError as busy:
            return _error([busy.finding()])
        if isinstance(result, Saved):
            stage = current_stage(opened.folder, opened.stage)
            edited = None if stage is None else edited_stage(opened.folder, stage)
            parts = ResultParts(
                status=EnvelopeStatus.ok,
                payload=_save_payload(result),
                findings=[
                    *_check_findings(result.checks),
                    *result.findings,
                    *([] if edited is None else [edited]),
                ],
                check=[_verdict(result.checks, result.findings)],
            )
            return build(parts)
        actions = [_SAVE_AGAIN] if result.finding.code == CHECKS_FAILED else []
        return _error([result.finding, *result.findings], {"published": result.published}, actions)

    return body


def _dry_run(opened: Opened, request: SaveRequest) -> Envelope:
    """A dry run of ``version.save`` (bead bhn-ylhmg): ``ok`` with what a save would take and its checks, and the
    verdict they give; a refusal a save would give, before its checks or from them as ``save.checks_failed``, is the
    error that save gives, with ``published`` false and no version or tag."""
    try:
        result = check_version(opened, request)
    except StorageBusyError as busy:
        return _error([busy.finding()])
    if isinstance(result, SaveStopped):
        actions = [_SAVE_AGAIN] if result.finding.code == CHECKS_FAILED else []
        return _error([result.finding, *result.findings], {"published": False}, actions)
    payload = {
        "dry_run": True,
        "version": result.version,
        "tag": result.tag,
        "checks": [
            check.model_dump(mode="json", by_alias=True, exclude_unset=True) for check in result.checks
        ],
        "suggestion": None if result.suggestion is None else _suggestion(result.suggestion),
        "published": False,
    }
    parts = ResultParts(
        status=EnvelopeStatus.ok,
        payload=payload,
        findings=[*_check_findings(result.checks), *result.findings],
        check=[_verdict(result.checks, result.findings)],
    )
    return build(parts)


_WEAK = frozenset({CheckResultStatus.warn, CheckResultStatus.unknown})
CHECK_NOT_PASSED = "save.check_not_passed"
CHECKS_NOT_PASSED_COUNTED = "save.checks_not_passed_counted"
CHECKS_NAMED = 50
"""The most save checks that didn't pass a reply names one by one, the failing first; a count names the rest."""
_CHECK_MESSAGE_MAX = 2000
_CHECK_ACTION = (
    "Fix what the check names and save again, or run version.save with dry_run to judge the fix first."
)


def _check_findings(checks: Sequence[CheckResult]) -> list[Finding]:
    """Each save check that didn't pass as a finding of the envelope, the failing ones first as errors, then each
    ``warn`` or ``unknown`` as a warning, at most :data:`CHECKS_NAMED`, and a count of the rest: findings the cut
    pages and never evicts, where ``payload.checks`` may be stood in whole (PR #1818 review r1)."""
    failing = [each for each in checks if each.status is CheckResultStatus.fail]
    weak = [each for each in checks if each.status in _WEAK]
    found = [_check_finding(each) for each in [*failing, *weak][:CHECKS_NAMED]]
    left = len(failing) + len(weak) - len(found)
    if left:
        message = f"{left} more save checks didn't pass; payload.checks holds them all"
        found.append(info(CHECKS_NOT_PASSED_COUNTED, _PROJECT, message, subject="checks"))
    return found


def _check_finding(each: CheckResult) -> Finding:
    message = f"{each.check} reads {each.status.value} on {each.subject}: {each.message or ''}"[
        :_CHECK_MESSAGE_MAX
    ]
    if each.status is CheckResultStatus.fail:
        return error(
            CHECK_NOT_PASSED, _PROJECT, message, subject=f"{each.check}/{each.subject}", action=_CHECK_ACTION
        )
    return warning(
        CHECK_NOT_PASSED, _PROJECT, message, subject=f"{each.check}/{each.subject}", action=_CHECK_ACTION
    )


def _verdict(checks: Sequence[CheckResult], findings: Sequence[Finding]) -> Verdict:
    """The verdict of a save's checks, a dry run's or a saved version's: ``fail`` with an error finding or a failing
    check, ``unknown`` with a ``warn`` or ``unknown`` check, else ``pass``."""
    statuses = {check.status for check in checks}
    if CheckResultStatus.fail in statuses or any(item.severity is Severity.error for item in findings):
        return Verdict.fail
    return Verdict.unknown if statuses & _WEAK else Verdict.pass_


def _suggestion(suggestion: Suggestion) -> dict[str, Any]:
    return {
        "previous": suggestion.previous,
        "suggested": suggestion.suggested,
        "bump": None if suggestion.bump is None else suggestion.bump.value,
        "reasons": [reason.model_dump(mode="json", exclude_none=True) for reason in suggestion.reasons],
    }


def _save_payload(saved: Saved) -> dict[str, Any]:
    if saved.disposition is None or saved.suggestion is None:
        raise RuntimeError("a saved version always has the disposition and the suggestion of its save")
    suggestion = saved.suggestion
    return {
        "version": saved.version,
        "tag": saved.tag,
        "tag_object": str(saved.tag_object),
        "version_commit": str(saved.version_commit),
        "base": None if saved.base is None else str(saved.base),
        # as the pending-save record writes them: a disposition's reason is null, never left out
        "disposition": saved.disposition.model_dump(mode="json", by_alias=True, exclude_unset=True),
        "checks": [
            check.model_dump(mode="json", by_alias=True, exclude_unset=True) for check in saved.checks
        ],
        "suggestion": _suggestion(suggestion),
        "retried": saved.retried,
        "published": True,
    }


# --- version.list -------------------------------------------------------------------------------------------------


def version_list_body() -> ToolBody:
    """The body of ``version.list``."""

    def body(call: CallState) -> Envelope:
        if not isinstance(call.input, VersionListInput):
            raise TypeError("version.list runs only on its validated arguments")
        site = _site(call)
        if not isinstance(site, PlanSite):
            return site
        return list_page(call, call.input, list_versions(site.store.repo, site.project_id, site.project_path))

    return body


# --- version.diff -------------------------------------------------------------------------------------------------


def version_diff_body(directory: Directory) -> ToolBody:
    """The body of ``version.diff``, over the machine library at ``directory()`` for the live project's machines."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, VersionDiffInput):
            raise TypeError("version.diff runs only on its validated arguments")
        opened = _opened(call)
        if not isinstance(opened, Opened):
            return opened
        site = handle_site(opened)
        if isinstance(site, Finding):
            return _error([site])
        names = (arguments.from_, arguments.to)
        diff = _live_diff(opened, site, names, directory) if WORKING in names else _diff(site, names, None)
        if isinstance(diff, Finding):
            return _error([diff])
        return _ok(diff_payload(diff), diff.findings)

    return body


def _diff(site: PlanSite, names: tuple[str, str], working: Working | None) -> VersionsDiff | Finding:
    return diff_versions(site.store.repo, site.project_id, site.project_path, names, working)


def _live_diff(
    opened: Opened, site: PlanSite, names: tuple[str, str], directory: Directory
) -> VersionsDiff | Finding:
    """A diff with ``@working`` on a side. The live capture and the intent check run under the project's store lock,
    the lock a restore and a save hold for their whole plan, so no plan starts or finishes during the read: a tree
    with ``<W>/intent`` is ``write.interrupted``, never compared, and one without it is whole. The lock is held for
    that alone, not for the saved side's reads; one held past its wait is ``storage.busy``. The site the read began
    at, the folder's location ref and its recordable path, still holds after it, as named save rechecks it."""
    folder = directory()
    library = Library(Path(), None, {}) if folder is None else read_library(folder)
    try:
        with hold_store_lock(site.store.common_dir, site.project_id):
            unsettled = _unsettled(site)
            if unsettled is not None:
                return unsettled
            working = read_working(site, library)
    except StorageBusyError as busy:
        return busy.finding()
    diff = _diff(site, names, working)
    return recheck_site(site.store, opened) or diff


def _unsettled(site: PlanSite) -> Finding | None:
    """``write.interrupted`` while an intent exists, or ``store.format_unknown`` for one this benchhand can't read,
    as an error: the folder is mid-plan, and nothing in it is either side of the plan."""
    pending = interrupted(site)
    return None if pending is None else pending.model_copy(update={"severity": Severity.error})


# --- version.restore ----------------------------------------------------------------------------------------------


def version_restore_body() -> ToolBody:
    """The body of ``version.restore``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, VersionRestoreInput):
            raise TypeError("version.restore runs only on its validated arguments")
        opened = _opened(call)
        if not isinstance(opened, Opened):
            return opened
        result = restore_version(
            opened,
            arguments.version,
            op_id_of(arguments),
            remove_newly_managed=arguments.remove_newly_managed is True,
        )
        if isinstance(result, Finding):
            return _error([result])
        findings = [*result.findings, *result.notes]
        if result.finished and result.to is not None:
            return _finished(opened, result.direction, result.to, op_id_of(arguments), findings)
        if not any(each.severity is Severity.error for each in findings):
            findings.insert(0, _stopped(arguments.version))
        return _error(findings)

    return body


def _finished(opened: Opened, direction: str, to: str, op_id: str, findings: list[Finding]) -> Envelope:
    """The reply of a restore whose plan finished, as it stored it: ``resume`` is ``ok`` with the version ``to``'s
    own manifest names, read from the commit and never from the tags; ``abort`` is an error with
    ``restore.aborted``, and the files are back at the draft ``to``."""
    if direction == ABORT:
        payload = {"direction": direction, "to": to, "version": None}
        return _error([_aborted(op_id), *findings], payload)
    restored = _restored(opened, to)
    if restored is None:
        return _error([_not_a_version(op_id), *findings])
    return _ok({"direction": direction, "to": to, "version": restored}, findings)


def _restored(opened: Opened, to: str) -> str | None:
    """The version the commit ``to`` is, by the manifest it holds for this project: what the restore's stored reply
    names, which a retry of its ``op_id`` gives whatever version the retry names, and whatever tags exist now."""
    site = handle_site(opened)
    if isinstance(site, Finding):
        return None
    repo = site.store.repo
    commit = repo.get(to)
    if not isinstance(commit, pygit2.Commit):
        return None
    manifest = read_manifest(repo, commit.id, site.project_path)
    return None if manifest is None or manifest.project_id != site.project_id else manifest.version


def _not_a_version(op_id: str) -> Finding:
    message = (
        f"the restore's reply under {op_id} names a commit that holds no version manifest of this project, so the "
        "call can't say which version the files match"
    )
    return error(RECORD_INVALID, _PROJECT, message, subject=op_id)


def _aborted(op_id: str) -> Finding:
    message = (
        f"the restore under {op_id} was gone back on by an abort: the project's files are as they were before it, "
        "and no version was restored; a new restore takes a new op_id"
    )
    return error(ABORTED, _PROJECT, message, subject=op_id)


def _stopped(version: str) -> Finding:
    message = (
        f"the restore of {version} stopped before every file was written, and its write plan is kept, which blocks "
        "every benchhand write in this worktree; write.replay finishes it, with direction resume, and abort only "
        "when the user asked to go back or a resume is refused, as benchhand replay --resume or --abort does, and "
        "the files it moved are kept under "
        ".benchhand/recovered/, which benchhand recovered list names"
    )
    return error(INTERRUPTED, _PROJECT, message, subject=version)
