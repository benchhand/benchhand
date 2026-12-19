# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Bundles: assemble in staging, publish whole by a no-replace rename, never over another (spec 003, FR-007,
FR-008, FR-067; research R2; ADR-0026).

`assemble_bundle` builds a bundle in a new folder under `.benchhand/staging/`, on the same file system as
`sealed/`. It writes each file, links each binary from the object store, syncs every file and folder, and writes
`manifest.json` last, with the fields of data-model.md "Bundle manifest". A failure, a full disk
(`storage.disk_full`), a cancellation (`storage.cancelled`) or a manifest over the readers' `MANIFEST_CAP`
(`storage.budget_exceeded`) removes the folder and publishes nothing.

`publish_bundle` asks for a cancellation right before the rename, then renames the folder onto the manifest's `path` with `rename_noreplace` and syncs the parents,
so a reader sees no bundle or the whole one. Anything already at the target, an empty folder included, refuses the
publish and stays as it is: `version.label_taken` for a version, `bundle.exists` for any other bundle. A version
bound bundle of an already sealed version publishes the same way, under `sealed/<kind>/<V>/<S>/` (FR-067), and a
bundle that stands there stays. A publish that finds its target taken or has no no-replace rename leaves its staged
folder for the caller or spec 004's start to remove; a cancellation or a full disk at the publish removes it. The publish doesn't take the project lock: a caller that FR-069 puts under it holds it.

A file system with no no-replace rename refuses the publish with `storage.publish_unsupported`. Nothing falls
back to a plain rename, which replaces an empty folder.

Recovering from a leftover empty target: a folder at a target that holds no `manifest.json`, for example an empty
one that a Git checkout left behind, refuses every publish to that name, and verification reports its missing
`manifest.json`. Benchhand never removes it, because it can't tell it from another writer's work in progress.
Check that the folder is empty, remove it with `rmdir <folder>`, and publish again. The next label counts the
folder meanwhile, so a label is never reused.

`bundles_naming` gives the object store the bundles that name an object's sha256, for `objects.changed`.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import functools
import hashlib
import os
import secrets
import shutil
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import (
    BundleKind,
    BundleManifest,
)

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.storage.atomic import create_synced_files, make_dirs, sync_file, sync_folder, write_new
from benchhand_core.storage.inside import PathOutsideRootError, inside, read_regular
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import ObjectStore

BUNDLE_EXISTS = "bundle.exists"
LABEL_TAKEN = "version.label_taken"
PUBLISH_UNSUPPORTED = "storage.publish_unsupported"
DISK_FULL = "storage.disk_full"
CANCELLED = "storage.cancelled"
PATH_REFUSED = "storage.path_refused"
OBJECT_UNUSABLE = "storage.object_unusable"
BUDGET_EXCEEDED = "storage.budget_exceeded"

MANIFEST = "manifest.json"
ASSEMBLY_PREFIX = ".bundle-"  # a bundle assembly folder under staging/ is ASSEMBLY_PREFIX and 16 hex digits
# The seal's own assemblies, made under the project lock, take this prefix instead, so that the next seal's
# recovery removes a dead seal's assembly by its name, with or without its manifest (FR-060, research R6).
SEAL_ASSEMBLY_PREFIX = ".seal-assembly-"
MANIFEST_CAP = 16 << 20  # bytes; a manifest larger than this names no object for `bundles_naming`

_RENAME_NOREPLACE = 1  # linux/fs.h
_RENAME_EXCL = 0x00000004  # macOS sys/stdio.h
# what a call that exists gives when the file system can't honour its flag
_UNSUPPORTED_ERRNOS = frozenset({errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP})
_FULL = frozenset({errno.ENOSPC, errno.EDQUOT})
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC

_Rename = Callable[[int, bytes, int, bytes], int]


class PublishUnsupportedError(OSError):
    """This system or file system has no no-replace rename; the publish is refused, never done plainly."""

    code = PUBLISH_UNSUPPORTED


class BundleRefusedError(OSError):
    """A refusal of a bundle step; `finding` names it and the next action, `code` is its code."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding
        self.code = finding.code


def _bind(function: Any, flag: int) -> _Rename:
    def rename(src_dir_fd: int, src: bytes, dst_dir_fd: int, dst: bytes) -> int:
        return function(src_dir_fd, src, dst_dir_fd, dst, flag)

    return rename


@functools.cache
def _load() -> _Rename | None:
    """The platform's no-replace rename, or None where libc has neither call."""
    libc = ctypes.CDLL(None, use_errno=True)
    name, flag = (
        ("renameatx_np", _RENAME_EXCL) if sys.platform == "darwin" else ("renameat2", _RENAME_NOREPLACE)
    )
    function = getattr(libc, name, None)
    if function is None:
        return None
    function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    return _bind(function, flag)


def rename_noreplace(src_dir_fd: int, src: str, dst_dir_fd: int, dst: str) -> None:
    """Rename `src` in the folder `src_dir_fd` to `dst` in the folder `dst_dir_fd`, never over an existing `dst`.

    An existing `dst`, a file or a folder, empty or not, gives `FileExistsError` and is left as it was. Any
    other failure gives `OSError` with its errno and no file name. A system without the call, or a file system
    that refuses its flag, gives `PublishUnsupportedError`."""
    rename = _load()
    if rename is None:
        raise PublishUnsupportedError(errno.ENOSYS, "no no-replace rename on this system")
    if rename(src_dir_fd, os.fsencode(src), dst_dir_fd, os.fsencode(dst)) == 0:
        return
    failure = ctypes.get_errno()
    if failure == errno.EEXIST:
        raise FileExistsError(failure, os.strerror(failure))
    if failure in _UNSUPPORTED_ERRNOS:
        raise PublishUnsupportedError(failure, "the file system has no no-replace rename")
    raise OSError(failure, os.strerror(failure))


@dataclass(frozen=True)
class StagedBundle:
    """A bundle assembled in staging and ready to publish: its `folder`, and the project-relative `path` and
    `kind` its manifest names."""

    folder: Path
    path: str
    kind: BundleKind


def _refusal(code: str, subject: str, message: str, action: str) -> BundleRefusedError:
    return BundleRefusedError(
        Finding.model_validate(
            {
                "code": code,
                "severity": Severity.error,
                "subject": subject,
                "message": message,
                "action": action,
            }
        )
    )


def _path_refused(path: str, why: str) -> BundleRefusedError:
    return _refusal(PATH_REFUSED, path, f"{path}: {why}", "name the bundle and its files below their folder")


@contextlib.contextmanager
def _disk_full_refused(path: str) -> Iterator[None]:
    """Turn a full disk or an exhausted quota into `storage.disk_full`; other errors pass."""
    try:
        yield
    except OSError as error:
        if error.errno not in _FULL:
            raise
        raise _refusal(
            DISK_FULL, path, "The disk is full, so the bundle wasn't written.", "Free disk space, then retry."
        ) from error


def _destination(layout: ProjectLayout, path: str, kind: BundleKind) -> tuple[Path, str]:
    """The folder that holds the bundle `path` and its name there. The bundle is `.benchhand/sealed/<kind>/...`; a
    path that isn't, or whose folder resolves through a link outside `sealed/`, is refused with `storage.path_refused`."""
    relative = Path(path)
    if (
        relative.is_absolute()
        or ".." in relative.parts
        or relative.name in {"", "."}
        or len(relative.parts) < 4
    ):
        raise _path_refused(path, "isn't a bundle path below .benchhand/sealed/<kind>/")
    if relative.parts[:3] != (layout.machine.name, layout.sealed_root.name, kind.value):
        raise _path_refused(path, f"isn't below .benchhand/sealed/{kind.value}/")
    try:
        parent = inside(layout.root, relative.parent)
    except PathOutsideRootError:
        raise _path_refused(path, "resolves outside the project") from None
    if not parent.is_relative_to(layout.sealed_root.resolve()):
        raise _path_refused(path, "resolves outside .benchhand/sealed/")
    return parent, relative.name


def _member(folder: Path, name: str) -> Path:
    """The file `name` below the bundle `folder`; a name that isn't one plain relative path, or is the
    manifest, is refused."""
    plain = PurePosixPath(name)
    if plain.as_posix() != name or plain.is_absolute() or ".." in plain.parts or name == MANIFEST:
        raise _path_refused(name, "isn't a plain path below its bundle, or is the manifest")
    return folder / name


def _check_cancelled(cancelled: Callable[[], bool], path: str) -> None:
    if cancelled():
        raise _refusal(CANCELLED, path, "The bundle was cancelled before it was published.", "Run it again.")


def _write_files(
    folder: Path, files: Mapping[str, bytes], cancelled: Callable[[], bool], path: str
) -> dict[str, str]:
    """Write and sync each file into the assembly `folder`, several at once, each on the descriptor that wrote it,
    then sync each folder that holds one: nothing reads the assembly before its manifest, written after these
    syncs. `cancelled` is asked before each file is started."""
    hashes: dict[str, str] = {}

    def planned() -> Iterator[tuple[Path, bytes]]:
        for name, data in files.items():
            _check_cancelled(cancelled, path)
            member = _member(folder, name)
            make_dirs(member.parent)
            hashes[name] = hashlib.sha256(data).hexdigest()
            yield member, data

    create_synced_files(planned())
    for parent in sorted({(folder / name).parent for name in files}):
        sync_folder(parent)
    return hashes


def _link_binaries(
    folder: Path, objects: ObjectStore, binaries: Mapping[str, str], cancelled: Callable[[], bool], path: str
) -> dict[str, str]:
    for name, sha256 in binaries.items():
        _check_cancelled(cancelled, path)
        member = _member(folder, name)
        make_dirs(member.parent)
        if not objects.link_into(sha256, member):
            raise _refusal(
                OBJECT_UNUSABLE,
                path,
                f"The object {sha256} isn't in the object store, so {name} wasn't linked.",
                "Put the object in the store again.",
            )
        sync_file(member)
        sync_folder(member.parent)
    return dict(binaries)


def manifest_bytes(
    path: str | None,
    kind: BundleKind,
    hashes: Mapping[str, str],
    binaries: Sequence[str],
    fields: Mapping[str, Any],
) -> bytes:
    """The canonical bytes of the manifest of a bundle with these fields, as `assemble_bundle` writes it."""
    manifest = BundleManifest.model_validate(
        {
            **fields,
            "files": dict(hashes),
            "path": path,
            "kind": kind,
            "binaries": sorted(binaries) or None,
        }
    )
    return canonical_json(manifest.model_dump(mode="json", exclude_none=True))


def check_manifest_size(manifest: bytes, path: str) -> None:
    """A manifest larger than `MANIFEST_CAP` is one no reader takes, so the bundle isn't written."""
    if len(manifest) > MANIFEST_CAP:
        raise _refusal(
            BUDGET_EXCEEDED,
            path,
            f"The manifest of {path} would be {len(manifest)} bytes, over the {MANIFEST_CAP} byte limit that every "
            "reader applies, so the bundle wasn't written.",
            "Put fewer or smaller entries in the bundle.",
        )


def assemble_bundle(  # noqa: PLR0913 - the manifest's own fields, each its own argument
    layout: ProjectLayout,
    objects: ObjectStore,
    *,
    path: str,
    kind: BundleKind,
    files: Mapping[str, bytes],
    binaries: Mapping[str, str] | None = None,
    fields: Mapping[str, Any] | None = None,
    cancelled: Callable[[], bool] = lambda: False,
    prefix: str = ASSEMBLY_PREFIX,
) -> StagedBundle:
    """Assemble a bundle in a new folder under `.benchhand/staging/`, ready for `publish_bundle`.

    `path` is the bundle's project-relative path, `.benchhand/sealed/<kind>/...`. `files` maps each file's path in
    the bundle to its bytes; `binaries` maps each one's path to the sha256 of an object that is linked in from
    `objects`. `fields` are the manifest's other fields (`version`, `build_digest`, `inputs`, `parts`,
    `version_manifest_sha256` and so on); `files`, `path`, `kind` and `binaries` are written by this call. Every file
    and folder is synced, then `manifest.json` is written last. `cancelled` is asked before each file and after the manifest, and a True
    removes the folder and raises `storage.cancelled`. A full disk raises `storage.disk_full`, and a manifest over
    `MANIFEST_CAP` bytes `storage.budget_exceeded`. Any failure removes the staging folder. The folder's name is
    `prefix` and 16 hex digits: the seal passes `SEAL_ASSEMBLY_PREFIX`."""
    _destination(layout, path, kind)
    kind = BundleKind(kind)
    folder = _assemble(layout, objects, path, kind, files, binaries or {}, fields or {}, cancelled, prefix)
    return StagedBundle(folder, path, kind)


def assemble_unsealed_bundle(  # noqa: PLR0913 - the manifest's own fields, each its own argument
    layout: ProjectLayout,
    objects: ObjectStore,
    *,
    kind: BundleKind,
    files: Mapping[str, bytes],
    binaries: Mapping[str, str] | None = None,
    fields: Mapping[str, Any] | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> Path:
    """Assemble a bundle whose manifest names no path, as `assemble_bundle` does otherwise, and return its folder
    under `.benchhand/staging/`. A staged check result is one (FR-055): the caller renames the folder into place,
    and `publish_bundle` never sees it."""
    kind = BundleKind(kind)
    return _assemble(layout, objects, None, kind, files, binaries or {}, fields or {}, cancelled)


def _assemble(  # noqa: PLR0913 - one assembly, each argument its own input
    layout: ProjectLayout,
    objects: ObjectStore,
    path: str | None,
    kind: BundleKind,
    files: Mapping[str, bytes],
    binaries: Mapping[str, str],
    fields: Mapping[str, Any],
    cancelled: Callable[[], bool],
    prefix: str = ASSEMBLY_PREFIX,
) -> Path:
    """The folder of a bundle assembled under `.benchhand/staging/`; `path` is None for a bundle that names none."""
    where = path or f"a staged {kind.value} result"
    if overlap := sorted(files.keys() & binaries.keys()):
        raise _path_refused(overlap[0], "is both a file and a binary")
    folder = layout.staging / f"{prefix}{secrets.token_hex(8)}"
    with _disk_full_refused(where):
        make_dirs(layout.staging)
        folder.mkdir()
        try:
            sync_folder(layout.staging)
            hashes = _write_files(folder, files, cancelled, where)
            hashes |= _link_binaries(folder, objects, binaries, cancelled, where)
            _check_cancelled(cancelled, where)
            sync_folder(folder)
            manifest = manifest_bytes(path, kind, hashes, list(binaries), fields or {})
            check_manifest_size(manifest, where)
            write_new(folder / MANIFEST, manifest)
            _check_cancelled(cancelled, where)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    return folder


def _exists(staged: StagedBundle) -> BundleRefusedError:
    code = LABEL_TAKEN if staged.kind is BundleKind.versions else BUNDLE_EXISTS
    return _refusal(
        code,
        staged.path,
        f"Something already stands at {staged.path}, so the bundle wasn't published.",
        "Leave it is. A leftover empty folder is removed by hand, see the bundles module.",
    )


def _unsupported(staged: StagedBundle) -> BundleRefusedError:
    return _refusal(
        PUBLISH_UNSUPPORTED,
        staged.path,
        "This file system has no no-replace rename, so the bundle wasn't published.",
        "Keep the project on a file system that has one, such as APFS, ext4 or xfs.",
    )


def _rename_into_place(
    layout: ProjectLayout, staged: StagedBundle, parent: Path, name: str, cancelled: Callable[[], bool]
) -> None:
    make_dirs(parent)
    source_fd = os.open(layout.staging, _FOLDER)
    try:
        target_fd = os.open(parent, _FOLDER)
        try:
            _check_cancelled(cancelled, staged.path)
            rename_noreplace(source_fd, staged.folder.name, target_fd, name)
        except FileExistsError:
            raise _exists(staged) from None
        except PublishUnsupportedError:
            raise _unsupported(staged) from None
        finally:
            os.close(target_fd)
    finally:
        os.close(source_fd)


def publish_bundle(
    layout: ProjectLayout, staged: StagedBundle, *, cancelled: Callable[[], bool] = lambda: False
) -> Path:
    """Publish the staged bundle at its manifest's `path` by one `rename_noreplace`, then sync the parents.

    `cancelled` is asked immediately before the rename, and a True raises `storage.cancelled`. A full disk raises
    `storage.disk_full`. Both remove the staged folder. Anything already at the target, an empty folder included,
    refuses the publish and stays as it is: `version.label_taken` for a version, `bundle.exists` for any other
    bundle. A file system with no no-replace rename gives `storage.publish_unsupported`. Those two refusals leave the
    staged folder where it is. Returns the published folder."""
    if staged.folder.parent != layout.staging:
        raise _path_refused(staged.folder.name, "isn't a folder directly under .benchhand/staging/")
    parent, name = _destination(layout, staged.path, staged.kind)
    try:
        with _disk_full_refused(staged.path):
            _rename_into_place(layout, staged, parent, name, cancelled)
    except BundleRefusedError as refused:
        if refused.code in {CANCELLED, DISK_FULL}:
            shutil.rmtree(staged.folder, ignore_errors=True)
        raise
    sync_folder(parent)
    sync_folder(layout.staging)
    return parent / name


def read_manifest(folder: Path) -> BundleManifest | None:
    """The manifest of the bundle at `folder`, or None where `manifest.json` is missing, too large, or isn't one."""
    try:
        return parse_manifest(read_regular(folder / MANIFEST, MANIFEST_CAP))
    except OSError:
        return None


def parse_manifest(data: bytes) -> BundleManifest | None:
    """The manifest the bytes `data` of a `manifest.json` hold, None where they aren't one."""
    try:
        return BundleManifest.model_validate_json(data)
    except ValueError:
        return None


def _bundles(layout: ProjectLayout) -> Iterator[tuple[Path, BundleManifest]]:
    """Each folder below `sealed/` whose `manifest.json` is valid, with its manifest; the walk goes no deeper into one,
    and goes on below a folder whose manifest isn't."""
    for folder, names, files in os.walk(layout.sealed_root):
        if MANIFEST in files and (manifest := read_manifest(Path(folder))) is not None:
            names.clear()
            yield Path(folder), manifest


def bundles_naming(layout: ProjectLayout) -> Callable[[str], Sequence[str]]:
    """The callable `FilesystemObjectStore` takes for `objects.changed`: the project paths of the sealed bundles
    whose manifest lists `sha256`, sorted. A folder whose manifest is missing, too large or invalid isn't a bundle:
    it names none and hides none below it."""

    def naming(sha256: str) -> Sequence[str]:
        return sorted(
            folder.relative_to(layout.root).as_posix()
            for folder, manifest in _bundles(layout)
            if sha256 in manifest.files.values()
        )

    return naming
