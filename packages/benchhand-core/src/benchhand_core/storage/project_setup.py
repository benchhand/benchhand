# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The storage setup entry point: record the main line and restore the managed files (spec 003, FR-063, FR-066;
plan-review C5; plan B7 and M9).

`setup(layout)` runs under the project lock, in this order:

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

Nothing is written before the last refusal that can be known: the branch is judged against the contract before the
managed files are restored, so a branch name the contract refuses leaves the project as it was. Everything runs
under the project lock, so a concurrent record write can't land between the read and the replace.

What this does not do: setup doesn't run the tracking check (`ignores.check_tracking`, FR-071), which only the
seal runs yet, so it doesn't ask git whether a parent rule hides `.benchhand/`. The product file is rendered again as a whole, so a
comment in it isn't kept (the record store's writers behave the same). A product record that is missing is
refused: the storage choice that the managed files follow lives in it.
"""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.formats import parse_yaml, render_yaml
from benchhand_core.record.store import RecordTransaction, document_from_text, read_text
from benchhand_core.storage.git import (
    GIT_UNAVAILABLE,
    NOT_A_REPOSITORY,
    GitUnavailable,
    current_branch,
)
from benchhand_core.storage.ignores import (
    PATH_REFUSED,
    IgnoresRefused,
    restore_managed_files,
)
from benchhand_core.storage.inside import PathOutsideRootError, inside
from benchhand_core.storage.layout import ProjectLayout

__all__ = ["SetupRefused", "SetupResult", "setup"]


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
    """A setup that wrote nothing, except what its own refusal says: the error findings that refused it."""

    findings: tuple[Finding, ...]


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


def _branch_to_record(layout: ProjectLayout, data: dict[str, object]) -> str | Finding | None:
    """The branch setup records, None when it records none, or the finding that refuses setup."""
    storage = data.get("storage")
    if isinstance(storage, dict) and storage.get("main_line"):
        return None
    try:
        branch = current_branch(layout.root)
    except GitUnavailable as failure:
        return _git_unavailable(failure)
    return None if branch is NOT_A_REPOSITORY or branch is None else branch


def _with_main_line(data: dict[str, object], branch: str) -> str:
    """The product text with `storage.main_line` set to `branch`; the contract check of the text raises
    `RecordError` for a branch the contract refuses."""
    storage = data.get("storage")
    recorded = {**storage, "main_line": branch} if isinstance(storage, dict) else {"main_line": branch}
    text = render_yaml({**data, "storage": recorded})
    document_from_text(documents.PRODUCT, text)
    return text


def _run(layout: ProjectLayout) -> SetupResult | SetupRefused:
    with RecordTransaction(layout.root) as transaction:
        text = read_text(layout.root, documents.PRODUCT.path)
        product = document_from_text(documents.PRODUCT, text)
        branch = _branch_to_record(layout, parse_yaml(text))
        if isinstance(branch, Finding):
            return SetupRefused((branch,))
        update = None if branch is None else _with_main_line(parse_yaml(text), branch)
        choice = product.storage.sealed_binaries if product.storage else None
        restore = restore_managed_files(layout, choice)
        if isinstance(restore, IgnoresRefused):
            return SetupRefused((restore.finding,))
        if update is not None:
            transaction.write(documents.PRODUCT.path, update)
    return SetupResult(restore.restored, branch, restore.findings)


def setup(layout: ProjectLayout) -> SetupResult | SetupRefused:
    """Record the current branch as `storage.main_line` when none is recorded, and restore the two managed files,
    and say what was done (FR-066). Any refusal is a `SetupRefused`; a write that fails raises `OSError`."""
    outside = _design_outside(layout)
    if outside is not None:
        return SetupRefused((outside,))
    try:
        return _run(layout)
    except RecordError as failure:
        return SetupRefused(tuple(failure.findings()))
