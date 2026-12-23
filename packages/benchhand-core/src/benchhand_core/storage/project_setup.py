# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The storage setup entry point: record the main line and restore the managed files (spec 003, FR-063, FR-066;
plan-review C5; plan B7 and M9).

`setup(layout)` runs under the project lock, in this order:

0. A record that isn't settled, one with a journal an interrupted or live transaction left, is refused with
   `record.transaction_open` before a transaction opens, so setup never rolls back files it didn't name.
1. `design/product.yaml` must resolve inside the project folder. One that doesn't, as when `design` is a link to
   another folder, is refused with `storage.path_refused` before anything is read or written (FR-063).
2. The product record is read and validated. A record that doesn't read is refused with the reader's findings.
3. When the record has no `storage.main_line`, the branch git reports for the project folder is the one to record.
   Outside git, or on a detached `HEAD`, there is none, and nothing is recorded. A git that can't answer refuses
   the setup with `version.git_unavailable`: a project is never treated as outside git then. An existing
   `storage.main_line` is never overwritten and git isn't asked.
4. The two managed files are restored for the record's `storage.sealed_binaries` (`restore_managed_files`). A
   refusal of that restore is the setup's.
5. The branch, when there is one, is written into `design/product.yaml` by the record transaction.

`setup(layout, intent)` with an `intent`, what a reviewed plan consented to, writes only that: the branch it
names (or none) and the managed files it names. When the branch git reports now, or the files that need restoring
now, differ, it refuses with `storage.setup_changed` before writing anything.

Nothing is written before the last refusal that can be known: the branch is judged against the contract before the
managed files are restored, so a branch name the contract refuses leaves the project as it was. Everything runs
under the project lock, so a concurrent record write can't land between the read and the replace.

Before anything is written, setup also asks git whether it would track the next version's `manifest.json`, its
`build.json` and every record file its snapshot would hold (`ignores.check_tracking`, FR-071), as the seal plans
them, under the managed files as restored and the record's own `.gitignore` and `.gitattributes` placed where the
snapshot puts them. One git ignores refuses the setup with `ignores.shadowed`, one git would convert at checkout
with `ignores.converted`, as the seal does, and a record link the snapshot walk refuses with `storage.path_refused`.
Setup judges the version's own two files and its record snapshot: the build outputs and results aren't known
before a build. The product file is rendered again as a whole, so a comment in it isn't kept (the record store's
writers behave the same). A product record that is missing is refused: the storage choice that the managed files
follow lives in it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.product_schema import SealedBinaries

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.formats import parse_yaml, render_yaml
from benchhand_core.record.store import (
    RecordTransaction,
    decoded_text,
    document_from_text,
    read_bytes,
    record_lock,
    settled_transaction_state,
)
from benchhand_core.storage.bundles import MANIFEST
from benchhand_core.storage.git import (
    GIT_UNAVAILABLE,
    NOT_A_REPOSITORY,
    GitUnavailable,
    current_branch,
)
from benchhand_core.storage.hashing import TreeRefusedError, record_paths
from benchhand_core.storage.ignores import (
    PATH_REFUSED,
    IgnoresRefused,
    check_tracking,
    record_ignored,
    record_rule_files,
    restore_managed_files,
    stale_managed_files,
)
from benchhand_core.storage.inside import PathOutsideRootError, inside
from benchhand_core.storage.labels import next_label
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.seal import BUILD_JSON

__all__ = ["SETUP_CHANGED", "NoBranch", "SetupIntent", "SetupRefused", "SetupResult", "setup"]

SETUP_CHANGED = "storage.setup_changed"
"""A setup whose intent no longer matches the project: the branch or the files to restore changed since the plan."""


class NoBranch(Enum):
    """Why a setup has no branch to record. The value completes "the project is ..."."""

    RECORDED = "recorded already"
    OUTSIDE_GIT = "outside git"
    DETACHED = "on a detached HEAD"


@dataclass(frozen=True)
class SetupIntent:
    """What a reviewed plan consented to: the branch to record as `storage.main_line` (None for no main line) and
    the names of the managed files to restore."""

    main_line: str | None
    restore: tuple[str, ...]


@dataclass(frozen=True)
class SetupResult:
    """What a setup did: the managed files it restored, by name, the branch it recorded as `storage.main_line`
    (None when it recorded none: one was recorded already, or there is no branch), and an `ignores.restored`
    finding for each restored file."""

    restored: tuple[str, ...]
    main_line: str | None
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class SetupRefused:
    """A setup that wrote nothing, except what its own refusal says: the error findings that refused it, and the
    managed files it had restored when a later write refused (a product that changed on disk), by name. Each of
    those restores is atomic and was reviewed; the refusal still names them (FR-039)."""

    findings: tuple[Finding, ...]
    restored: tuple[str, ...] = ()


def _refusal(
    code: str, message: str, *, subject: str, path: str | None = None, action: str | None = None
) -> Finding:
    fields = {"code": code, "severity": Severity.error, "subject": subject, "message": message}
    if path is not None:
        fields["path"] = path
    if action is not None:
        fields["action"] = action
    return Finding.model_validate(fields)


def _design_outside(layout: ProjectLayout) -> Finding | None:
    """The `storage.path_refused` finding when `design/product.yaml` resolves outside the project folder."""
    try:
        inside(layout.root, documents.PRODUCT.path)
    except PathOutsideRootError:
        return _refusal(
            PATH_REFUSED,
            "design/product.yaml resolves outside the project folder, so setup wrote nothing (FR-063).",
            subject="project storage path",
            path=documents.PRODUCT.path,
        )
    return None


def _git_unavailable(failure: GitUnavailable) -> Finding:
    return _refusal(
        GIT_UNAVAILABLE,
        f"The current branch is unknown, as {failure.reason}, so setup recorded no main line and wrote nothing.",
        subject="main line",
        action="Install git, or fix the repository so that `git symbolic-ref HEAD` works, then run setup again.",
    )


def _branch_to_record(layout: ProjectLayout, data: dict[str, object]) -> str | NoBranch | Finding:
    """The branch setup records, why it records none, or the finding that refuses setup."""
    storage = data.get("storage")
    if isinstance(storage, dict) and storage.get("main_line"):
        return NoBranch.RECORDED
    try:
        branch = current_branch(layout.root)
    except GitUnavailable as failure:
        return _git_unavailable(failure)
    if branch is NOT_A_REPOSITORY:
        return NoBranch.OUTSIDE_GIT
    return NoBranch.DETACHED if branch is None else branch


def _tracking(layout: ProjectLayout, choice: SealedBinaries | None) -> tuple[Finding, ...]:
    """FR-071 at setup: the findings of git's judgement of the next version's `manifest.json` and `build.json` and
    the record files its snapshot would hold, as the seal plans them, with the record's own rule files placed
    there; a record the snapshot walk refuses is that walk's finding. A file the record's own `.gitignore`
    excludes isn't part of the record, so it isn't planned (`record_ignored`)."""
    version = layout.sealed_version(next_label(layout)).relative_to(layout.root).as_posix()
    record = f"{version}/record"
    try:
        walked = record_paths(layout.root)
    except TreeRefusedError as refused:
        return (refused.finding,)
    left_out = record_ignored(layout, walked)
    if isinstance(left_out, Finding):
        return (left_out,)
    paths = [path for path in walked if path not in left_out]
    planned = [f"{version}/{MANIFEST}", f"{version}/{BUILD_JSON}", *(f"{record}/{path}" for path in paths)]
    return check_tracking(layout, planned, (), choice, placed=record_rule_files(layout, record, paths))


def _blocked(
    layout: ProjectLayout,
    intent: SetupIntent | None,
    now: tuple[str | NoBranch, tuple[str, ...]],
    choice: SealedBinaries | None,
) -> tuple[Finding, ...]:
    """What refuses the setup before it writes: a project no longer matching `intent` (`now` is the branch and the
    stale managed files found), then git's tracking judgement of the record snapshot (FR-071)."""
    changed = None if intent is None else _changed(intent, *now)
    if changed is not None:
        return (changed,)
    return _tracking(layout, choice)


def _changed(intent: SetupIntent, branch: str | NoBranch, stale: tuple[str, ...]) -> Finding | None:
    """The `storage.setup_changed` finding when the project no longer matches `intent`, naming the one cause."""
    now = branch if isinstance(branch, str) else None
    if now != intent.main_line:
        return _changed_finding(_branch_change(intent.main_line, branch))
    if stale != intent.restore:
        return _changed_finding("The managed files that need restoring changed after the plan was reviewed")
    return None


def _branch_change(planned: str | None, now: str | NoBranch) -> str:
    if isinstance(now, str):
        if planned is None:
            return "The project is on a branch now, and the reviewed plan recorded none"
        return "The branch changed after the plan was reviewed"
    if now is NoBranch.RECORDED:
        return "The record names a main line now, and the reviewed plan recorded one"
    return f"The project is {now.value} now, and the reviewed plan recorded a branch"


def _changed_finding(cause: str) -> Finding:
    return _refusal(
        SETUP_CHANGED,
        f"{cause}, so setup wrote nothing.",
        subject="project setup",
        action="Review the new plan, then run benchhand setup again.",
    )


def _with_main_line(data: dict[str, object], branch: str) -> str:
    """The product text with `storage.main_line` set to `branch`; the contract check of the text raises
    `RecordError` for a branch the contract refuses."""
    storage = data.get("storage")
    recorded = {**storage, "main_line": branch} if isinstance(storage, dict) else {"main_line": branch}
    text = render_yaml({**data, "storage": recorded})
    document_from_text(documents.PRODUCT, text)
    return text


def _run(layout: ProjectLayout, intent: SetupIntent | None) -> SetupResult | SetupRefused:
    outcome: SetupResult | SetupRefused | None = None
    try:
        with record_lock(layout.root) as held:
            settled_transaction_state(
                layout.root
            )  # an unsettled journal refuses before the transaction recovers it
            with RecordTransaction(layout.root, lock=held) as transaction:
                outcome = _in_transaction(layout, intent, transaction)
                return outcome
    except RecordError as failure:
        # the product write is applied as the transaction exits, after the restores: a conflict there still names them
        restored = outcome.restored if isinstance(outcome, SetupResult) else ()
        return SetupRefused(tuple(failure.findings()), restored)


def _in_transaction(
    layout: ProjectLayout, intent: SetupIntent | None, transaction: RecordTransaction
) -> SetupResult | SetupRefused:
    source = read_bytes(layout.root, documents.PRODUCT.path)
    text = decoded_text(documents.PRODUCT.path, source)
    product = document_from_text(documents.PRODUCT, text)
    branch = _branch_to_record(layout, parse_yaml(text))
    if isinstance(branch, Finding):
        return SetupRefused((branch,))
    choice = product.storage.sealed_binaries if product.storage else None
    stale = stale_managed_files(layout, choice)
    if isinstance(stale, IgnoresRefused):
        return SetupRefused((stale.finding,))
    blocked = _blocked(layout, intent, (branch, stale), choice)
    if blocked:
        return SetupRefused(blocked)
    recorded = branch if isinstance(branch, str) else None
    update = None if recorded is None else _with_main_line(parse_yaml(text), recorded)
    # the files checked against the intent are the ones restored: a file edited since is never added unreviewed
    restore = restore_managed_files(layout, choice, stale)
    if isinstance(restore, IgnoresRefused):
        return SetupRefused((restore.finding,))
    if update is not None:
        # built from `source`: a save since, during git's tracking judgement among them, refuses the write and
        # keeps the editor's bytes (`record.changed_on_disk`)
        try:
            transaction.write(documents.PRODUCT.path, update, expect=source)
        except RecordError as failure:
            return SetupRefused(tuple(failure.findings()), restore.restored)
    return SetupResult(restore.restored, recorded, restore.findings)


def setup(layout: ProjectLayout, intent: SetupIntent | None = None) -> SetupResult | SetupRefused:
    """Record the current branch as `storage.main_line` when none is recorded, and restore the two managed files,
    and say what was done (FR-066). With an `intent`, only what it names is written, else `storage.setup_changed`. Any refusal is a `SetupRefused`; a write that fails raises `OSError`."""
    outside = _design_outside(layout)
    if outside is not None:
        return SetupRefused((outside,))
    try:
        return _run(layout, intent)
    except RecordError as failure:
        return SetupRefused(tuple(failure.findings()))
