# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``release.prepare``: pin a version and its kept build, run the release checks, plan the payload, and return the
gate view with its digest (design-v8.7 §5 Release, step 1; bead bhn-hdcaj.5, M4.5).

Everything is read from git: the version's tag, its commit's tree in the folder the tag records, and the build
commit ``<P>/builds/<V>``, which :func:`~benchhand_core.kernel.attach.attached_build` reads whole. Nothing is
written and no lock is taken. ``release.approve`` calls the same :func:`prepare` under the project lock, so the view
it binds is the one it recomputes.

The reuse binding of each receipt part row with a key is checked over the version's source, staged from its commit
into a temporary folder outside the project, as a job stages it; no part-cache entry and no provider is read
[O19]. ``view_sha256`` is the sha256 of the RFC 8785 bytes of the view, which holds the payload plan.

Refusals, each with nothing returned but the finding: ``release.version_unknown`` for a name this project saved no
version under, ``release.version_deleted`` for a version whose tag object a tombstone holds, ``release.not_built``
when no whole build of it is kept, ``release.record_unreadable`` when its save or build records can't be read,
and ``release.unplanned_entry`` for a §10 entry the build planned no role for. A view whose version's decisions record
a reviewer finding with no disposition the user accepted (:mod:`~benchhand_core.release.findings`) is prepared all the
same, so its checks stay readable as evidence, and carries ``release.findings_open`` in ``unanswered``, which
``release.approve`` refuses with."""

from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.release.view_schema import ReleaseResult, ReleaseView
from benchhand_contracts.models.store.manifest_schema import VersionManifest
from pydantic import ValidationError

from benchhand_core.checks.credit import credited_rows
from benchhand_core.checks.result_contract import first_breach
from benchhand_core.kernel.attach import AttachedBuild, attached_build
from benchhand_core.kernel.build_evidence import unbound_part, unbound_rows
from benchhand_core.machines.snapshot import SNAPSHOT_DIR
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.project.committed import committed_assembly, committed_parts, load_committed, read_blob
from benchhand_core.project.job import materialise_version
from benchhand_core.project.load import (
    FLOW,
    FLOW_FILE,
    INTERFACES,
    INTERFACES_FILE,
    REQUIREMENTS,
    REQUIREMENTS_FILE,
)
from benchhand_core.project.named_save import CHECKS_FILE
from benchhand_core.project.open import Opened, handle_site
from benchhand_core.project.read import Refused
from benchhand_core.project.store import Store
from benchhand_core.project.tombstones import names_deleted, read_tombstones
from benchhand_core.project.versions import VersionTag, read_manifest, saved_versions, tree_prefix
from benchhand_core.record.finding import error
from benchhand_core.release.archive import ZIP_NAME_MAX, zip_name_size, zip_stem
from benchhand_core.release.checks import ReleaseFacts, Sorted, release_checks, sort_pairs
from benchhand_core.release.findings import open_findings
from benchhand_core.release.payload import (
    UNPLANNED_ENTRY,
    SourceUnreadable,
    Unplanned,
    mates_with,
    plan_payload,
)

__all__ = [
    "NOT_BUILT",
    "RECORD_UNREADABLE",
    "VERSION_DELETED",
    "VERSION_UNKNOWN",
    "ZIP_NAME_TOO_LONG",
    "Pinned",
    "Prepared",
    "prepare",
    "reuse_unbound",
    "version_tree",
    "view_digest",
]

VERSION_UNKNOWN = "release.version_unknown"
VERSION_DELETED = "release.version_deleted"
NOT_BUILT = "release.not_built"
RECORD_UNREADABLE = "release.record_unreadable"
ZIP_NAME_TOO_LONG = "release.zip_name_too_long"
_RECEIPT = "receipt.json"
_BUILD_CHECKS = "checks.json"
_RECORD_CAP = 64 * 1024 * 1024


@dataclass(frozen=True)
class Pinned:
    """The version a view is of: its tag, its commit, its manifest and tree of the project folder, and its kept
    build, with that build commit's ``receipt.json`` bytes."""

    tag: VersionTag
    commit: pygit2.Oid
    manifest: VersionManifest
    tree: pygit2.Tree
    build: AttachedBuild
    receipt_sha256: str


@dataclass(frozen=True)
class Prepared:
    """A gate view, its digest and the version it pins, with ``release.findings_open`` when a reviewer finding its
    decisions record is open: ``release.prepare`` shows it beside the view, and ``release.approve`` refuses with it."""

    view: ReleaseView
    view_sha256: str
    pinned: Pinned
    unanswered: Finding | None = None


class _Stop(Exception):
    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def _stop(code: str, message: str, subject: str) -> _Stop:
    return _Stop(error(code, ".", message, subject=subject))


def view_digest(view: ReleaseView) -> str:
    """The sha256 of the RFC 8785 bytes of ``view``."""
    return canonical_sha256(view.model_dump(mode="json", by_alias=True, exclude_none=True))


def _tag(repo: pygit2.Repository, opened: Opened, version: str) -> VersionTag:
    """The live version tag of ``version``. A tag whose object a tombstone holds is hidden (design-v8.7 §5 Delete),
    so a deleted version with no live tag of its name, by its exact semver or tag name, is
    ``release.version_deleted``; a tag of that name with
    another object, made by another clone, is a version of its own."""
    saved = saved_versions(repo, opened.project_id, opened.project_path)
    found = [tag for tag in saved.tags if version in (tag.version, tag.name) and tag.owned]
    if not found:
        deleted = read_tombstones(repo, opened.project_id)
        if isinstance(deleted, Finding):
            raise _Stop(deleted)
        if any(names_deleted(version, record) for _, record in deleted):
            raise _stop(VERSION_DELETED, f"{version} is deleted: a tombstone holds its tag", version)
    if len(found) != 1 or found[0].commit is None:
        why = "this project saved no version of that name" if not found else "more than one tag names it"
        raise _stop(VERSION_UNKNOWN, f"{version}: {why}, so there is nothing to release", version)
    return found[0]


def _folder_tree(repo: pygit2.Repository, commit: pygit2.Oid, folder: str) -> pygit2.Tree:
    tree = repo[commit].peel(pygit2.Tree)
    prefix = tree_prefix(folder).rstrip("/")
    return repo[tree[prefix].id].peel(pygit2.Tree) if prefix else tree


def version_tree(store: Store, opened: Opened, version: str) -> tuple[VersionTag, pygit2.Tree] | Finding:
    """The version tag of ``opened``'s version ``version`` and its commit's tree of the project folder, refused as
    :func:`prepare` refuses a version name or a tombstone (bead bhn-hdcaj.6, M4.6)."""
    try:
        tag = _tag(store.repo, opened, version)
        if tag.commit is None:  # _tag refuses a tag with no commit
            raise _stop(VERSION_UNKNOWN, f"{version}: its tag names no commit", version)
        return tag, _folder_tree(store.repo, tag.commit, tag.folder)
    except _Stop as stopped:
        return stopped.finding
    except (KeyError, ValueError):
        return error(RECORD_UNREADABLE, ".", f"{version}: its project folder can't be read", subject=version)


def _blob(repo: pygit2.Repository, tree: pygit2.Tree, path: str, what: str, version: str) -> bytes:
    try:
        entry = tree[path]
    except (KeyError, ValueError):
        entry = None
    if not isinstance(entry, pygit2.Blob) or entry.size > _RECORD_CAP:
        raise _stop(RECORD_UNREADABLE, f"{version}: its {what} {path} can't be read", version)
    return entry.data


def _pin(store: Store, opened: Opened, version: str) -> Pinned:
    repo = store.repo
    tag = _tag(repo, opened, version)
    commit = tag.commit
    if commit is None:  # _tag refuses a tag with no commit
        raise _stop(VERSION_UNKNOWN, f"{version}: its tag names no commit", version)
    manifest = read_manifest(repo, commit, tag.folder)
    if manifest is None:
        raise _stop(RECORD_UNREADABLE, f"{tag.version}: its manifest can't be read", version)
    build = attached_build(store, opened.project_id, commit)
    if isinstance(build, Finding):
        message = (
            f"{tag.version} has no kept build to release ({build.message}); build it with model.build first"
        )
        raise _stop(NOT_BUILT, message, tag.version)
    receipt = _blob(repo, repo[build.commit].peel(pygit2.Tree), _RECEIPT, "build's", tag.version)
    tree = _folder_tree(repo, commit, tag.folder)
    return Pinned(tag, commit, manifest, tree, build, hashlib.sha256(receipt).hexdigest())


def _results(
    data: bytes, what: str, version: str, *, credit: Mapping[str, PartFile] | None = None
) -> list[CheckResult]:
    """The check results of a ``checks.json``: a bare array on the save path, or, given the version's parts
    (``credit``), the ``store/checks`` document of a build that ``attached_build`` has already validated, read through
    the credit policy every consumer of a kept build reads it by (:func:`~benchhand_core.checks.credit.credited_rows`).
    Each is held to the published ``process/check-result`` schema first: the generated model leaves its ``if`` and
    ``dependentRequired`` out, so a result with a ``limit`` and no ``measured`` value passes the model alone."""
    try:
        parsed = json.loads(data)
        listed = parsed["checks"] if credit is not None and isinstance(parsed, dict) else parsed
        if not isinstance(listed, list) or first_breach(listed) is not None:
            raise ValueError(what)
        if credit is not None:
            listed = credited_rows(listed, credit)
        return [CheckResult.model_validate(each) for each in listed]
    except (KeyError, ValueError, ValidationError):
        raise _stop(
            RECORD_UNREADABLE, f"{version}: its {what} can't be read as check results", version
        ) from None


def _parts(pinned: Pinned) -> dict[str, PartFile]:
    return committed_parts(pinned.tree, pinned.manifest.parts)


def _snapshots(pinned: Pinned) -> dict[str, str | None]:
    found: dict[str, str | None] = {}
    for process in pinned.manifest.machines:
        data = read_blob(pinned.tree, f"{SNAPSHOT_DIR}/{process}.json")
        found[process] = None if isinstance(data, Refused) else hashlib.sha256(data).hexdigest()
    return found


def _reuse(store: Store, opened: Opened, pinned: Pinned) -> str | None:
    """Why a receipt part row's key doesn't bind to the version's source, staged from git, or None."""
    return reuse_unbound(store, opened, pinned.tag, pinned.manifest, pinned.build)


def _reused_results(pinned: Pinned) -> str | None:
    """Why the kept build can't be released because its receipt lists a result it reused from the result cache
    (result cache design §5.3), or None: a release takes only a build that ran every sweep side, interference pair
    and load case itself, and this is its one refusal of a reused result, judged before any part key binds. It reads
    the receipt's list alone; binding the reused marks of the build's checks and stage times to it is slice 7's."""
    reused = pinned.build.receipt.get("reused_results") or []
    if not reused:
        return None
    return (
        f"the kept build reused {len(reused)} results from the result cache instead of running them, and a "
        "release takes only a build that ran every one: build the version again with fresh"
    )


def reuse_unbound(
    store: Store, opened: Opened, tag: VersionTag, manifest: VersionManifest, build: AttachedBuild
) -> str | None:
    """Why a part row of the kept ``build``'s receipt that has a key doesn't bind to the version ``tag`` names,
    its source staged from git into a temporary folder outside the project, as a job stages it, or None when every
    one does. No part-cache entry and no provider is read, so the key recomputes after eviction, after a prune and
    with no provider installed [O19, C-08]; ``version.verify`` reads it too (M4.7). The rows are held to the
    receipt's outputs before any key is, so a receipt whose rows were dropped doesn't read as one with no key, by the
    job reader's rule: a reused part's sheet is held to the bytes the build's validated ``checks.json`` says it drew."""
    receipt, checks = build.receipt, build.checks
    rows = unbound_rows(receipt, checks)
    if rows is not None:
        return rows
    if not any("key" in row for row in receipt["parts"]):
        return None
    if tag.commit is None:
        return "the version's tag names no commit to recompute its part keys from"
    with tempfile.TemporaryDirectory(prefix="benchhand-release-") as scratch:
        source = Path(scratch) / "source"
        source.mkdir()
        staged = materialise_version(store.repo, tag.commit, tag.folder, source, manifest)
        if isinstance(staged, Finding):
            return f"the version's source can't be staged to recompute its part keys ({staged.message})"
        return unbound_part(opened.folder, source, receipt, checks)


def _requirements(pinned: Pinned) -> Any:
    loaded = load_committed(pinned.tree, REQUIREMENTS_FILE, REQUIREMENTS)
    if loaded.model is None and any(each.code != "record.missing" for each in loaded.findings):
        message = (
            f"{pinned.tag.version}: its {REQUIREMENTS_FILE} doesn't load, so no requirement can be judged"
        )
        raise _stop(RECORD_UNREADABLE, message, pinned.tag.version)
    return loaded.model


def _facts(store: Store, opened: Opened, pinned: Pinned, parts: Mapping[str, PartFile]) -> ReleaseFacts:
    repo, version = store.repo, pinned.tag.version
    save = _results(_blob(repo, pinned.tree, CHECKS_FILE, "save checks", version), "save checks", version)
    build_tree = repo[pinned.build.commit].peel(pygit2.Tree)
    build = _results(
        _blob(repo, build_tree, _BUILD_CHECKS, "build's", version), "build checks", version, credit=parts
    )
    expected = [(row["check"], row["subject"]) for row in pinned.build.receipt.get("expected", [])]
    return ReleaseFacts(
        save_results=save,
        build_results=build,
        expected=expected,
        requirements=_requirements(pinned),
        parts=parts,
        flow=load_committed(pinned.tree, FLOW_FILE, FLOW).model,
        machines=dict(pinned.manifest.machines),
        snapshots=_snapshots(pinned),
        reuse_unbound=_reuse(store, opened, pinned),
        reused_results=_reused_results(pinned),
    )


def _judged(
    store: Store, opened: Opened, pinned: Pinned, parts: Mapping[str, PartFile]
) -> tuple[list[ReleaseResult], Sorted]:
    """The release checks' results and the pairs they sort into. A record or check result that holds a value past
    the gate view's bounds, such as a ``verified_by`` subject over 400 characters, is ``release.record_unreadable``
    naming the field, never an internal error."""
    version = pinned.tag.version
    try:
        results = release_checks(_facts(store, opened, pinned, parts))
        return results, sort_pairs(results)
    except ValidationError as invalid:
        first = invalid.errors()[0]
        where = ".".join(str(each) for each in first["loc"])
        message = (
            f"{version}: its record or check results hold a value the gate view can't carry, at "
            f"{invalid.title} {where}: {first['msg']}"
        )
        raise _stop(RECORD_UNREADABLE, message[:4000], version) from None


def _zip_name(pinned: Pinned) -> None:
    """Refuse a version whose handover zip, ``<project>-<tag>-<sha8>.zip``, has a name past what a file name holds,
    naming its length: compose would fail at the create, naming only ``exports/``."""
    stem = zip_stem(pinned.manifest.project, pinned.tag.name)
    size = zip_name_size(stem)
    if size > ZIP_NAME_MAX:
        message = (
            f"{pinned.tag.version}: the handover zip's name, {stem}-<sha8>.zip, would be {size:,} bytes, past the "
            f"{ZIP_NAME_MAX} a file name holds, so the release can't write it; the project folder and the tag "
            "prefix it was saved under are too long together"
        )
        raise _stop(ZIP_NAME_TOO_LONG, message, pinned.tag.version)


def _view(store: Store, opened: Opened, pinned: Pinned) -> ReleaseView:
    parts = _parts(pinned)
    assembly = committed_assembly(pinned.tree).model
    version = pinned.tag.version
    try:
        payload = plan_payload(
            pinned.build.receipt["outputs"], (parts, assembly), (pinned.tree, pinned.manifest)
        )
    except Unplanned as unplanned:
        message = (
            f"{version}: {unplanned}, so the release can't ship it; build a version whose build plans it"
        )
        raise _Stop(error(UNPLANNED_ENTRY, unplanned.role, message, subject=unplanned.entry)) from None
    except SourceUnreadable as unreadable:
        raise _stop(RECORD_UNREADABLE, f"{version}: {unreadable}", version) from None
    except ValueError as unplannable:
        message = f"{version}: its process outputs can't be planned ({unplannable})"
        raise _stop(RECORD_UNREADABLE, message, version) from None
    results, pairs = _judged(store, opened, pinned, parts)
    interfaces = load_committed(pinned.tree, INTERFACES_FILE, INTERFACES).model
    return ReleaseView(
        version=version,
        version_commit=str(pinned.commit),
        build_commit=str(pinned.build.commit),
        checks=results,
        waivable=pairs.waivable,
        failed=pairs.failed,
        payload=payload.entries,
        missing=payload.missing,
        mates_with=mates_with(parts, interfaces, assembly),
    )


def prepare(opened: Opened, version: str) -> Prepared | Finding:
    """The gate view of ``opened``'s version ``version`` and its kept build (the module's rules), or the finding
    that refuses it. Nothing is written."""
    site = handle_site(opened)
    if isinstance(site, Finding):
        return site
    try:
        pinned = _pin(site.store, opened, version)
        _zip_name(pinned)
        view = _view(site.store, opened, pinned)
    except _Stop as stopped:
        return stopped.finding
    return Prepared(view, view_digest(view), pinned, open_findings(pinned.tree, pinned.tag.version))
