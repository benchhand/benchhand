# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kept build of each saved version, as ``benchhand serve`` shows it (spec 009, FR-003; bead bhn-dvcjf.10).

A saved version is a tag this project's save wrote (:func:`~benchhand_core.project.versions.saved_versions`),
newest first by its semantic version. Its kept build is, in this order:

1. **Attached**: the whole build ``<P>/builds/<V>`` names, as
   :func:`~benchhand_core.kernel.attach.attached_build` judges it, its large files included. A ref that names
   anything but a whole build of that version shows no build, with the finding that says why; no job directory
   stands in for it.
2. **A job directory**, when the version has no build ref: the newest of the job directories whose receipt names
   the version commit that holds the whole build its receipt lists, its ``outputs_present`` evidence of it as attach
   requires (:func:`~benchhand_core.kernel.build_evidence.held_build`). The receipts of the
   :data:`~benchhand_core.kernel.build_evidence.SCAN_LIMIT` newest job directories are read once for every version
   (:func:`~benchhand_core.kernel.build_evidence.receipts_by_commit`); when there are more, a version none of them
   holds a build of says so, never that it has none. A job directory with no receipt yet, as a running build has,
   is never listed, so a build is shown only as of its receipt. The jobs journal isn't read, since a second process
   that opens it may write its sidecars, so the job's own status isn't shown.

Each answer judges the build again, nothing is kept from one answer to the next: a large file removed, or a ref
moved to another build, shows at once (PR #1407 review r1, P0). Each file is an output of that build's receipt, by
its exact role, read again on each request and held to the receipt row's sha256 and size
(:func:`~benchhand_core.kernel.attach.attached_output`,
:func:`~benchhand_core.kernel.build_evidence.read_held_output`), within :data:`READ_MAX_BYTES`. No other file is
served, so a path outside a build tree has nothing to resolve to. Nothing is written and no lock is taken: the
repository is opened again for each answer."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from benchhand_contracts import Finding

from benchhand_core.checks.outputs import OUTPUT_MAX_BYTES
from benchhand_core.jobs.paths import JOB_DIRS
from benchhand_core.kernel.attach import AttachedBuild, attached_build, attached_output, build_ref
from benchhand_core.kernel.build_evidence import (
    EVIDENCE_MISSING,
    SCAN_LIMIT,
    HeldBuild,
    ReceiptScan,
    held_build,
    read_held_output,
    receipts_by_commit,
)
from benchhand_core.project.open import Opened
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.suggest import semver_core
from benchhand_core.project.versions import SavedVersions, VersionTag, saved_versions
from benchhand_core.record.finding import error

__all__ = ["ATTACHED", "JOB_DIRECTORY", "READ_MAX_BYTES", "KeptBuild", "KeptBuilds", "SavedVersion"]

ATTACHED: Final = "attached"
JOB_DIRECTORY: Final = "job directory"
READ_MAX_BYTES: Final = OUTPUT_MAX_BYTES
"""The most bytes of one file the host reads: the most a build measures of an output (1 GiB)."""
NO_REPOSITORY: Final = "git.unsupported_repo"
SCAN_INCOMPLETE: Final = (
    f"only the {SCAN_LIMIT} newest job directories were looked at, and none of them holds a whole build of it; "
    "an older one may"
)
"""Why a version shows no build of a job directory when there are more job directories than were looked at."""


@dataclass(frozen=True)
class KeptBuild:
    """A version's kept build: :data:`ATTACHED`, named by its build commit, or a :data:`JOB_DIRECTORY`, named by its
    job id, with the role of each output its receipt lists, in the receipt's order."""

    kind: str
    name: str
    roles: tuple[str, ...]
    attached: AttachedBuild | None = None
    held: HeldBuild | None = None


@dataclass(frozen=True)
class SavedVersion:
    """A saved version, its commit, and its kept build, or None with the finding that says why there is none: None
    too for a version no build of which has a receipt."""

    version: str
    commit: str
    build: KeptBuild | None
    why: Finding | None = None


class KeptBuilds:
    """The saved versions and kept builds of the project ``opened``, judged again on each call (the module's rules)."""

    def __init__(self, opened: Opened) -> None:
        self.opened = opened

    def versions(self) -> list[SavedVersion] | Finding:
        """Every saved version, newest first, each with its kept build; the finding when the repository can't be
        opened."""
        store = self._store()
        if isinstance(store, Finding):
            return store
        tags = self._tags(store)
        scan = self._scan(store, tags)
        return [self._saved(store, tag, scan) for tag in tags]

    def version(self, name: str) -> SavedVersion | None:
        """The saved version ``name`` with its kept build, None when the project saved none of that name."""
        store = self._store()
        if isinstance(store, Finding):
            return None
        tag = next((each for each in self._tags(store) if each.version == name), None)
        return None if tag is None else self._saved(store, tag, self._scan(store, [tag]))

    def read(self, build: KeptBuild, role: str) -> bytes | Finding:
        """The bytes of the output ``role`` of ``build``, read again and held to its receipt row."""
        if build.attached is not None:
            store = self._store()
            if isinstance(store, Finding):
                return store
            return attached_output(store, self.opened.project_id, build.attached, role, READ_MAX_BYTES)
        assert build.held is not None  # a kept build is attached or held
        return read_held_output(self.opened.folder, build.held, role, READ_MAX_BYTES)

    def store(self) -> Store | Finding:
        """The repository of the project's folder, opened again; the finding when it is in none any more."""
        return self._store()

    def tags(self, store: Store) -> list[VersionTag]:
        """The project's saved versions, newest first by semantic version, as the index lists them."""
        return self._tags(store)

    def tags_of(self, saved: SavedVersions) -> list[VersionTag]:
        """The saved versions of ``saved``, a read the caller already made, as :meth:`tags` lists them."""
        return _newest_first(saved)

    def _store(self) -> Store | Finding:
        found = find_store(self.opened.folder)
        if found is None:
            message = "the project folder is in no git repository any more"
            return error(NO_REPOSITORY, ".", message, subject="repository")
        return found

    def _tags(self, store: Store) -> list[VersionTag]:
        return _newest_first(saved_versions(store.repo, self.opened.project_id, self.opened.project_path))

    def _scan(self, store: Store, tags: Sequence[VersionTag]) -> ReceiptScan:
        """One look at the newest job directories' receipts for every version of ``tags`` with no build ref."""
        unattached = {
            str(tag.commit)
            for tag in tags
            if tag.commit is not None and store.repo.references.get(self._ref(tag)) is None
        }
        if not unattached:
            return ReceiptScan({}, complete=True)
        return receipts_by_commit(self.opened.folder, unattached)

    def _ref(self, tag: VersionTag) -> str:
        assert tag.commit is not None  # _tags keeps only the tags that peel to a commit
        return build_ref(self.opened.project_id, tag.commit)

    def _saved(self, store: Store, tag: VersionTag, scan: ReceiptScan) -> SavedVersion:
        assert tag.commit is not None  # _tags keeps only the tags that peel to a commit
        if store.repo.references.get(self._ref(tag)) is None:
            return self._held(tag.version, str(tag.commit), scan)
        found = attached_build(store, self.opened.project_id, tag.commit)
        if isinstance(found, Finding):
            return SavedVersion(tag.version, str(tag.commit), None, found)
        roles = tuple(row["role"] for row in found.receipt["outputs"])
        return SavedVersion(
            tag.version, str(tag.commit), KeptBuild(ATTACHED, str(found.commit), roles, attached=found)
        )

    def _held(self, version: str, commit: str, scan: ReceiptScan) -> SavedVersion:
        """The newest job directory of ``commit`` that holds a whole build, of those ``scan`` found; when it looked
        at only the newest of more, a version none of them holds a build of says so."""
        refused: Finding | None = None
        for job_id, _parts in scan.found.get(commit, ()):
            found = held_build(self.opened.folder, (job_id, commit))
            if isinstance(found, HeldBuild):
                roles = tuple(row["role"] for row in found.receipt["outputs"])
                return SavedVersion(version, commit, KeptBuild(JOB_DIRECTORY, job_id, roles, held=found))
            refused = refused or found
        if not scan.complete:
            refused = error(EVIDENCE_MISSING, JOB_DIRS, SCAN_INCOMPLETE, subject="job directories")
        return SavedVersion(version, commit, None, refused)


def _newest_first(saved: SavedVersions) -> list[VersionTag]:
    """The versions of ``saved`` this project owns that peel to a commit, newest first by semantic version."""
    tags = [tag for tag in saved.tags if tag.owned and tag.commit is not None]
    return sorted(tags, key=lambda tag: (semver_core(tag.version) or (-1, -1, -1), tag.version), reverse=True)
