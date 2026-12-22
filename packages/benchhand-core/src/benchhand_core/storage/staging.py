# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The staged-build writer (spec 003, FR-022, FR-054; ADR-0026 decision 2).

A build that runs as job `<job-id>` assembles `.benchhand/staging/<job-id>/build/`. Its binaries are hard links to
the object store, or verified copies where the file system can't link. `build.json` is written last, by an atomic
rename, and is the complete mark: a folder without it is incomplete, and spec 004's start removes it once its job
has ended. The job id is the caller's argument; the writer makes none.

`start` hashes the record (`design/`) and `complete` hashes it again before it publishes: a changed, added or
removed path fails the build with `version.record_changed` (FR-019) and writes no `build.json`.

The build digest is the RFC 8785 sha256 of `build.json`, computed by `middleware.digest`, the one canonical JSON
function.

The build creates its folder once, in `BuildWriter.start`, and never again. `start` refuses a `staging/` that is a
link, wherever it points (FR-063), and a start that fails after it made the folder removes it. Every later step
finds the folder by its name; a folder that is gone (spec 004's start renamed it to `.removing-<job-id>/`) fails
the step with `staging.build_gone`, and the writer recreates nothing. The publication, which creates `results/` and writes
`build.json`, holds the project lock (FR-045, FR-069), the lock spec 004's removal holds, so the two never
interleave. A CAD run in between takes no lock.

Once `build.json` exists the folder is complete and closed: a later write, link or second `complete` is refused with
`staging.build_complete`. A path holds either an output or a binary, never both. A failure on either side of the
rename of `build.json`, a full disk included, leaves no `build.json` and no `results/` this call made, so the folder
never reads as complete unless the whole publication reached the disk. Each folder made below `build/` is synced in
its parent before anything goes into it, so `build.json` never reaches the disk before a folder it vouches for.

`completed_builds` lists the folders whose name is a `JobId` and that hold `build.json`; `.seal-*` and
`.removing-*` folders never match a job id, so they are never builds.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import secrets
import shutil
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import VersionPart
from benchhand_contracts.models.record.staged_build_schema import (
    StagedBuildManifest,
)

from benchhand_core.middleware.digest import canonical_json, canonical_sha256
from benchhand_core.storage.atomic import make_dirs, sync_file, sync_folder, write_atomic
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.inside import (
    LinkedFolderError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
    refuse_links_below,
    sha256_regular,
)
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.objects import escaped
from benchhand_core.storage.record_changes import check_record_unchanged

BUILD_GONE = "staging.build_gone"
BUILD_EXISTS = "staging.build_exists"
BUILD_COMPLETE = "staging.build_complete"
BUILD_INCOMPLETE = "staging.build_incomplete"
MANIFEST_TOO_LARGE = "staging.manifest_too_large"
PATH_TAKEN = "staging.path_taken"
DISK_FULL = "storage.disk_full"
OBJECT_UNUSABLE = "storage.object_unusable"
PATH_REFUSED = "storage.path_refused"

BUILD_FOLDER = "build"
MANIFEST_CAP = 16 << 20  # bytes; a build.json larger than this is no build this writer wrote

_NO_SPACE = frozenset({errno.ENOSPC, errno.EDQUOT})
_NO_LINK = frozenset({errno.EXDEV, errno.EPERM, errno.EMLINK, errno.ENOTSUP, errno.EOPNOTSUPP})


class StagingError(Exception):
    """A staged build step that stopped; `code` names why and `finding()` says so to the caller."""

    def __init__(self, code: str, path: str, message: str, action: str) -> None:
        super().__init__(f"{path}: {message}")
        self.code = code
        self.path = path
        self.message = message
        self.action = action
        self.completed: tuple[CompletedBuild, ...] = ()
        """The completed builds a listing read before it raised this: their `build.json` was read, so a caller
        reports them (`build_json_reads`) before it lets the refusal go (FR-051)."""

    def finding(self) -> Finding:
        return Finding(
            code=self.code,
            severity=Severity.error,
            path=self.path,
            message=self.message,
            action=self.action,
        )


@dataclass(frozen=True)
class CompletedBuild:
    """A staged build that holds `build.json`: its job id, its folder, the manifest, the build digest, the
    project-relative path `build.json` was read at, resolved inside the project, and the sha256 of the raw bytes
    read there, which a seal reports as read (spec 003, FR-051)."""

    job_id: str
    folder: Path
    manifest: StagedBuildManifest
    digest: str
    read_path: str
    raw_sha256: str


def build_json_path(layout: ProjectLayout, job_id: str) -> Path:
    """The `build.json` of the job `job_id`, resolved inside the project: the one path a reader reads it at, so the
    path it reports is the file whose bytes it read. One that resolves outside the project gives
    `PathOutsideRootError`; one that can't be resolved, `OSError`."""
    return inside(layout.root, layout.staged_build_manifest(job_id).relative_to(layout.root))


def build_json_reads(layout: ProjectLayout, builds: Iterable[CompletedBuild]) -> dict[str, str]:
    """The `build.json` of each of `builds` by the project-relative path it was read at, with the sha256 of the
    bytes the listing read."""
    return {build.read_path: build.raw_sha256 for build in builds}


def _relative(layout: ProjectLayout, path: Path) -> str:
    return path.relative_to(layout.root).as_posix()


@contextlib.contextmanager
def locked(layout: ProjectLayout, lock: ProjectLock | None) -> Iterator[ProjectLock]:
    """The project lock: the one passed down, checked, or one taken here for the block."""
    if lock is None:
        with ProjectLock.hold(layout.root) as held:
            yield held
    else:
        lock.check(layout.root)
        yield lock


class BuildWriter:
    """One running build: its staging folder, created by `start`, and the steps that fill it."""

    def __init__(self, layout: ProjectLayout, job_id: str) -> None:
        self.layout = layout
        self.job_id = job_id
        self.folder = layout.staged_build(job_id)
        self.build_dir = self.folder / BUILD_FOLDER
        self._binaries: set[str] = set()
        self._outputs: set[str] = set()
        self._record: dict[str, str] = {}  # `design/` as `start` hashed it; empty fails `complete` closed

    @classmethod
    def start(cls, layout: ProjectLayout, job_id: str, lock: ProjectLock | None = None) -> Self:
        """Create `staging/<job-id>/` and its `build/`, once, under the project lock. A folder already there,
        complete or not, is refused with `staging.build_exists` and left as it is. An invalid job id raises
        `ValueError`."""
        writer = cls(layout, job_id)
        writer._record = snapshot(layout.root)  # before the folder exists, so a refused tree leaves none
        with writer._guard(gone=False), locked(layout, lock):
            writer._refuse_linked_staging()
            make_dirs(layout.staging)
            writer._refuse_linked_staging()  # once more, now that each folder of the path is there
            try:
                writer.folder.mkdir()
            except FileExistsError:
                raise writer._error(
                    BUILD_EXISTS,
                    f"the staging folder of job {job_id} already exists",
                    "pass a new job id; spec 004's start removes a leftover folder once its job has ended",
                ) from None
            writer._initialize()
        return writer

    def _refuse_linked_staging(self) -> None:
        """Refuse a `staging/` that is a link, wherever it points, and a `.benchhand/` that resolves outside the
        project, before anything is made through them (FR-063)."""
        try:
            refuse_links_below(inside(self.layout.root, self.layout.machine.name), [self.layout.staging.name])
        except (LinkedFolderError, PathOutsideRootError) as error:
            raise self._error(
                PATH_REFUSED,
                f"{_relative(self.layout, self.layout.staging)} is a link, so no build is written through it",
                "replace the link with a folder",
            ) from error
        except OSError as error:
            if error.errno != errno.ELOOP:
                raise
            raise self._error(
                PATH_REFUSED,
                f"{_relative(self.layout, self.layout.staging)} became a link while it was checked",
                "replace the link with a folder",
            ) from error

    def _initialize(self) -> None:
        """Sync the new folder's name, then make `build/` and sync that. A failure removes the folder `start` just
        made, so a start that fails leaves no folder; a folder that was already there never reaches this."""
        try:
            sync_folder(self.layout.staging)
            self.build_dir.mkdir()
            sync_folder(self.folder)
        except BaseException:
            shutil.rmtree(self.folder, ignore_errors=True)
            with contextlib.suppress(OSError):
                sync_folder(self.layout.staging)
            raise

    def _error(self, code: str, message: str, action: str) -> StagingError:
        return StagingError(code, _relative(self.layout, self.folder), message, action)

    def _gone(self) -> StagingError:
        return self._error(
            BUILD_GONE,
            f"the staging folder of job {self.job_id} is gone, so the build stopped",
            "run the build again under a new job id",
        )

    @contextlib.contextmanager
    def _guard(self, *, gone: bool = True) -> Iterator[None]:
        """Turn a full disk into `storage.disk_full`, and, when `gone`, a missing folder, found by name, into
        `staging.build_gone`."""
        try:
            yield
        except OSError as error:
            if error.errno in _NO_SPACE:
                raise self._error(
                    DISK_FULL,
                    "the disk is full, so no build.json was written",
                    "free disk space and run the build again",
                ) from error
            missing = (
                isinstance(error, FileNotFoundError) or error.errno == errno.ENOENT
            )  # a PublishedSyncError too
            if gone and missing and not self.folder.is_dir():
                raise self._gone() from error
            raise

    def _require_open(self) -> None:
        """The folder is there, by name, and holds no `build.json`: a complete build takes no more steps."""
        if not self.folder.is_dir():
            raise self._gone()
        if os.path.lexists(self.layout.staged_build_manifest(self.job_id)):
            raise self._error(
                BUILD_COMPLETE,
                f"the build of job {self.job_id} is complete, so it takes no more steps",
                "run a new build under a new job id",
            )

    def _make_below(self, folder: Path) -> None:
        """Create `folder`, below `build/`, and each missing folder above it down from `build/`, and sync the parent
        of each one created, as `make_dirs` does, so `build.json` never reaches the disk before a folder it vouches
        for. `build/` is never created: a missing one raises `FileNotFoundError`, which `_guard` reports as a build
        that is gone."""
        missing: list[Path] = []
        current = folder
        while current != self.build_dir and not current.is_dir():
            missing.append(current)
            current = current.parent
        for item in reversed(missing):
            with contextlib.suppress(FileExistsError):
                item.mkdir()
            try:
                sync_folder(item.parent)
            except OSError:
                # A folder whose entry isn't durable is taken away again, so a retried write creates and syncs it
                # anew instead of finding it and skipping the sync.
                with contextlib.suppress(OSError):
                    item.rmdir()
                raise

    def _destination(self, relative: str) -> Path:
        try:
            return inside(self.build_dir, relative)
        except ValueError:
            raise self._error(
                PATH_REFUSED,
                f"{relative} resolves outside build/",
                "name outputs by a path below build/",
            ) from None

    def _claim(self, destination: Path, claimed: set[str], other: set[str]) -> str:
        """The key of `destination` below `build/`; refused when `other` holds it, as a binary where an output is
        written or an output where a binary is linked, or `claimed` holds it already."""
        key = destination.relative_to(self.build_dir.resolve()).as_posix()
        if key in other or key in claimed:
            raise self._error(
                PATH_TAKEN,
                f"{key} is already an output or a binary of this build",
                "name each output and each binary by its own path",
            )
        return key

    def write_output(self, relative: str, data: bytes) -> None:
        """Write the output `relative`, a path below `build/`, whole and atomically. A path linked as a binary is
        refused with `staging.path_taken`."""
        destination = self._destination(relative)
        with self._guard():
            self._require_open()
            key = self._claim(destination, set(), self._binaries)
            self._make_below(destination.parent)
            write_atomic(destination, data)
            self._outputs.add(key)

    def link_binary(self, sha256: str, relative: str) -> None:
        """Put the object-store file of `sha256` at `relative` below `build/`: a hard link, or where the file
        system can't link, a copy whose sha256 is checked and synced before it takes its name. A path already
        linked, or written as an output, is refused with `staging.path_taken`."""
        source = self.layout.object_file(sha256)
        destination = self._destination(relative)
        with self._guard():
            self._require_open()
            key = self._claim(destination, self._binaries, self._outputs)
            if not source.is_file():
                raise self._unusable(sha256, "is not in the object store")
            self._make_below(destination.parent)
            try:
                os.link(source, destination)
            except OSError as error:
                if error.errno not in _NO_LINK:
                    raise
                self._copy_verified(source, destination, sha256)
            self._binaries.add(key)

    def _unusable(self, sha256: str, why: str) -> StagingError:
        return self._error(
            OBJECT_UNUSABLE,
            f"object {sha256} {why}, so it wasn't put in build/",
            "put the object in the store again",
        )

    def _copy_verified(self, source: Path, destination: Path, sha256: str) -> None:
        temporary = destination.parent / f".{destination.name}.{secrets.token_hex(8)}.tmp"
        try:
            shutil.copyfile(source, temporary)
            if sha256_regular(temporary) != sha256:
                raise self._unusable(sha256, "changed while it was copied")
            sync_file(temporary)
            os.rename(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

    def _hash_output(self, entry: Path) -> str:
        """The sha256 of the regular file `entry`: a link is followed when it resolves inside `build/`."""
        try:
            inside(self.build_dir, entry.relative_to(self.build_dir))
        except ValueError:
            raise self._error(
                PATH_REFUSED, f"{entry.name} resolves outside build/", "build outputs stay inside build/"
            ) from None
        try:
            return sha256_regular(entry)
        except NotRegularFileError:
            pass
        except FileNotFoundError:
            if not entry.is_symlink():
                raise
        raise self._error(
            PATH_REFUSED, f"{entry.name} isn't a regular file", "build outputs are regular files"
        )

    def _hash_outputs(self) -> tuple[dict[str, str], int]:
        """The sha256 of every file below `build/`, by its path there, and the sum of their sizes. Anything that
        isn't a regular file, or resolves outside `build/`, is refused, and so is a link to a directory: the walk
        never follows one, so it can neither leave `build/` nor loop."""

        def fail(error: OSError) -> None:
            raise error

        outputs: dict[str, str] = {}
        size = 0
        for folder, names, files in os.walk(self.build_dir, onerror=fail):
            for name in names:
                if Path(folder, name).is_symlink():
                    raise self._error(
                        PATH_REFUSED,
                        f"{name} links to a directory",
                        "build outputs are files, not directory links",
                    )
            for name in files:
                entry = Path(folder, name)
                outputs[entry.relative_to(self.build_dir).as_posix()] = self._hash_output(entry)
                size += entry.stat().st_size
        return outputs, size

    def complete(
        self,
        inputs: Mapping[str, str],
        parts: Mapping[str, VersionPart] | None = None,
        *,
        completed_at: datetime | None = None,
        lock: ProjectLock | None = None,
    ) -> str:
        """Hash `build/`, then, under the project lock, create `results/` and write `build.json` last, by an
        atomic rename. Returns the build digest. `inputs` maps each record file the build read to its sha256, and
        `build.json` records the sum of the outputs' sizes as `output_bytes` (FR-064).
        A folder that is gone gives `staging.build_gone`, with no `build.json` and nothing recreated; a full disk
        gives `storage.disk_full`, with no `build.json`. A record that changed since `start` raises
        `RecordChangedError` (`version.record_changed`), with no `build.json`. An input key that isn't a
        normalized relative POSIX path below `design/` is refused with `storage.path_refused`, before anything is
        hashed (`refused_input_keys`)."""
        with self._guard():
            self._require_open()
            if refused := refused_input_keys(inputs):
                raise self._error(
                    PATH_REFUSED,
                    f"the build inputs name {_named_keys(refused)}, which are not relative paths below design/",
                    "name each record file the build read by its POSIX path below design/",
                )
            outputs, output_bytes = self._hash_outputs()
            manifest = StagedBuildManifest(
                job_id=self.job_id,
                completed_at=completed_at or datetime.now(UTC),
                inputs=dict(inputs),
                outputs=outputs,
                binaries=sorted(self._binaries),
                parts=dict(parts or {}),
                output_bytes=output_bytes,
            )
            _check_part_outputs(manifest)
            document = manifest.model_dump(mode="json", exclude_none=True)
            data = canonical_json(document)
            try:
                judge_manifest(document, len(data), self.job_id)
            except ManifestTooLargeError:
                raise self._error(
                    MANIFEST_TOO_LARGE,
                    f"build.json would be {len(data)} bytes, over the {MANIFEST_CAP} byte limit",
                    "build fewer outputs per job",
                ) from None
            check_record_unchanged(self._record, snapshot(self.layout.root))
            with locked(self.layout, lock):
                self._require_open()  # by name again, under the lock spec 004's removal holds
                self._publish(data)
        return canonical_sha256(document)

    def _publish(self, data: bytes) -> None:
        """Create `results/`, sync what the marker vouches for, then write `build.json`. A failure on either side
        of its rename removes the `build.json` and the `results/` this call made, then raises."""
        results = self.folder / "results"
        made = not results.exists()
        results.mkdir(exist_ok=True)
        marker = self.layout.staged_build_manifest(self.job_id)
        try:
            sync_folder(results)
            sync_folder(self.folder)
            write_atomic(marker, data)
        except BaseException:
            marker.unlink(missing_ok=True)  # it didn't exist before this call: it is this call's rename
            if made:
                with contextlib.suppress(OSError):
                    results.rmdir()
            with contextlib.suppress(OSError):
                sync_folder(self.folder)
            raise


def _normal_key(key: str) -> bool:
    return (
        bool(key)
        and "\\" not in key
        and not key.startswith("/")
        and all(part not in ("", ".", "..") for part in key.split("/"))
    )


def refused_input_keys(inputs: Iterable[str]) -> list[str]:
    """The build-input keys, sorted, that aren't a normalized relative POSIX path below `design/`: an absolute one,
    one with a `.` or `..` segment or an empty one, and one with a backslash. `BuildWriter.complete` refuses them,
    and so does the seal when it reads a `build.json`."""
    return sorted(key for key in inputs if not _normal_key(key))


def _named_keys(keys: Sequence[str]) -> str:
    shown = ", ".join(escaped(key) for key in keys[:5])
    return f"{shown} and {len(keys) - 5} more" if len(keys) > 5 else shown


def input_keys_refused(layout: ProjectLayout, build: CompletedBuild) -> StagingError | None:
    """`storage.path_refused` on the `build.json` of `build` when one of its input keys isn't a normalized relative
    POSIX path below `design/` (`refused_input_keys`); None when every key is."""
    refused = refused_input_keys(build.manifest.inputs)
    if not refused:
        return None
    return StagingError(
        PATH_REFUSED,
        _relative(layout, layout.staged_build_manifest(build.job_id)),
        f"the build inputs name {_named_keys(refused)}, which are not relative paths below design/",
        "run the build again, naming each record file it read by its POSIX path below design/",
    )


def _check_part_outputs(manifest: StagedBuildManifest) -> None:
    for pn, part in manifest.parts.items():
        for output in part.outputs or []:
            if output not in manifest.outputs:
                raise ValueError(f"part {pn} lists {output}, which isn't an output of the build")


class ManifestTooLargeError(ValueError):
    """A `build.json` over `MANIFEST_CAP` bytes."""


def judge_manifest(document: object, size: int, job_id: str) -> StagedBuildManifest:
    """The one check of a completed manifest, for the writer before it publishes and for every reader: the
    serialized `size` within `MANIFEST_CAP`, the document valid, and its job id `job_id`. A failure raises
    `ValueError`."""
    if size > MANIFEST_CAP:
        raise ManifestTooLargeError(f"build.json is {size} bytes, over {MANIFEST_CAP}")
    manifest = StagedBuildManifest.model_validate(document)
    if manifest.job_id != job_id:
        raise ValueError(f"build.json names job {manifest.job_id}, not {job_id}")
    return manifest


def completed_build_from(layout: ProjectLayout, job_id: str, path: Path, raw: bytes) -> CompletedBuild | None:
    """The completed build in the folder `job_id` whose `build.json`, read at `path` (`build_json_path`), holds
    `raw`; None when that isn't a valid `build.json` of its own job. The seal's recovery reads the bytes itself,
    strictly (`strict_read`)."""
    try:
        data = json.loads(raw)
        manifest = judge_manifest(data, len(raw), job_id)
    except ValueError:  # a ValidationError is a ValueError
        return None
    return CompletedBuild(
        job_id,
        layout.staged_build(job_id),
        manifest,
        canonical_sha256(data),
        path.relative_to(layout.root.resolve()).as_posix(),
        hashlib.sha256(raw).hexdigest(),
    )


def build_json_refused(layout: ProjectLayout, job_id: str) -> StagingError:
    """The refusal of a `build.json` of the job `job_id` that resolves outside the project (FR-063): it is named by
    the path it stands at, and never read."""
    path = _relative(layout, layout.staged_build_manifest(job_id))
    return StagingError(
        PATH_REFUSED,
        path,
        f"{path} resolves outside the project, so the build isn't read",
        f"replace {path} with the file itself, or remove the folder of job {job_id}",
    )


def _completed(layout: ProjectLayout, job_id: str) -> CompletedBuild | None:
    """The completed build in the folder `job_id`, or None when it has no readable, matching `build.json` inside the
    project: a build that can't be read is never listed, so nothing that lists builds removes or seals it. A
    `build.json` that resolves outside the project is refused by name: `StagingError` `storage.path_refused`."""
    try:
        path = build_json_path(layout, job_id)
        raw = read_regular(path, MANIFEST_CAP)
    except PathOutsideRootError:
        raise build_json_refused(layout, job_id) from None
    except OSError:
        return None
    return completed_build_from(layout, job_id, path, raw)


def completed_build(layout: ProjectLayout, job_id: str) -> CompletedBuild | None:
    """The completed build in the folder `job_id`, or None when it has no readable, matching `build.json` inside the
    project. A `build.json` that resolves outside the project is refused by name: `StagingError`
    `storage.path_refused`."""
    return _completed(layout, job_id)


def build_digest(layout: ProjectLayout, job_id: str) -> str:
    """The build digest of the completed staged build `job_id`: the RFC 8785 sha256 of its `build.json`. A folder
    with no valid `build.json` of its own job gives `staging.build_incomplete`."""
    build = _completed(layout, job_id)
    if build is None:
        raise StagingError(
            BUILD_INCOMPLETE,
            _relative(layout, layout.staged_build_manifest(job_id)),
            f"job {job_id} has no valid build.json of its own",
            "run the build to its end",
        )
    return build.digest


def completed_builds(layout: ProjectLayout, excluding: str | None = None) -> list[CompletedBuild]:
    """The completed staged builds, by job id. Only a folder named by a `JobId` is judged, so `.seal-*` and
    `.removing-*` folders are never builds; one without a readable `build.json` is incomplete and isn't listed.
    The folder `excluding` is skipped before its `build.json` is read. A `build.json` that resolves outside the
    project is refused by name (`_completed`), the `StagingError` carrying the builds read before it (`completed`)."""
    if not layout.staging.is_dir():
        return []
    found: list[CompletedBuild] = []
    try:
        for entry in sorted(layout.staging.iterdir()):
            if entry.name == excluding:
                continue
            try:
                layout.staged_build(entry.name)
            except ValueError:
                continue
            if entry.is_dir() and (build := _completed(layout, entry.name)) is not None:
                found.append(build)
    except StagingError as refused:
        refused.completed = tuple(found)  # the builds read before the refusal still count as read
        raise
    return found


def is_complete(layout: ProjectLayout, job_id: str) -> bool:
    """Whether the folder `job_id` holds a readable `build.json` of its own job. One that resolves outside the
    project isn't read, so it isn't complete."""
    try:
        return _completed(layout, job_id) is not None
    except StagingError:
        return False


def staged_builds_in_order(layout: ProjectLayout, excluding: str | None = None) -> list[CompletedBuild]:
    """The completed builds in the order `(completed_at, job_id)`, the one order the seal's choice and its
    cleanup use, without the folder `excluding`, which is never read."""
    return sorted(
        completed_builds(layout, excluding), key=lambda build: (build.manifest.completed_at, build.job_id)
    )


def latest_staged_build(layout: ProjectLayout) -> CompletedBuild | None:
    """The last completed build in that order, or None when no build is complete."""
    ordered = staged_builds_in_order(layout)
    return ordered[-1] if ordered else None


def _project_root(build: CompletedBuild) -> Path:
    """The project folder of `build`, whose folder is `<root>/.benchhand/staging/<job-id>/`."""
    return build.folder.parents[2]


def take_results(build: CompletedBuild, lock: ProjectLock) -> None:
    """Rename `results/` to `results.taken/`: the cutoff for late check writers, whose rename into `results/`
    fails from here on. `lock` is the seal's held project lock, checked to be this project's (FR-060, FR-061)."""
    lock.check(_project_root(build))
    os.rename(build.folder / "results", build.folder / "results.taken")
    sync_folder(build.folder)


def hand_back(build: CompletedBuild, lock: ProjectLock) -> None:
    """Rename `results.taken/` back to `results/`, for a refused seal or the recovery of a dead one, under the held
    project `lock`."""
    lock.check(_project_root(build))
    os.rename(build.folder / "results.taken", build.folder / "results")
    sync_folder(build.folder)
