# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project's object store: each binary output once, by its sha256 (spec 003, FR-032 to FR-034, FR-036, FR-064,
SC-005; research R4 and R14; ADR-0026).

An object is `.benchhand/objects/sha256/<sha256>`, read-only (mode 0444), inside the project, so copying the
project folder copies every object. `ObjectStore` is the protocol a later `store` provider can take over;
`FilesystemObjectStore` is the one implementation.

- `put(source)` copies the bytes of the regular file `source` to a temporary name in the store folder, syncs it,
  hashes the copy and links it to its name with `os.link`, so the name never appears before its bytes are whole and
  matching (FR-034). It returns the sha256. Three puts of the same bytes leave one object (SC-005). A name already
  there is rehashed: equal bytes are a hit, nothing is written and the object's age is renewed; other bytes are refused with `objects.changed`,
  naming every bundle that names the object.
- `link_into(sha256, target)` hard-links the object to a temporary name beside `target`, hashes it against the
  name, and renames it over `target`, so what is there is replaced without writing through it. Where the file
  system refuses a link (`EXDEV`, `EPERM`, `EMLINK`, `ENOTSUP`) it copies the bytes instead, so the bundle
  verifies the same either way (FR-033). Bytes that don't hash to the name, an object edited in place included,
  are refused with `objects.changed` and `target` is left as it was. It returns False, and writes nothing, for an
  object that isn't there.
- `has(sha256)` is whether the object's file is there; `verify(sha256)` is whether it is there and its bytes
  hash to its name. A malformed digest is neither.
- A full disk (`ENOSPC`, `EDQUOT`) during a put or a link_into gives `storage.disk_full`; the temporary file is
  removed, and so is an object name that the put had just made but couldn't sync (FR-064).

There are no pins: collection holds the project lock and skips an unreferenced object younger than 24 hours
(FR-035, ADR-0026), so a put holds nothing after it returns.
"""

from __future__ import annotations

import contextlib
import errno
import os
import re
import secrets
import shutil
import stat
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.storage.atomic import make_dirs, sync_fd, sync_folder
from benchhand_core.storage.inside import NotRegularFileError, sha256_regular
from benchhand_core.storage.layout import ProjectLayout

OBJECT_CHANGED = "objects.changed"  # spec 003, data-model.md, Finding codes
DISK_FULL = "storage.disk_full"  # spec 003, FR-064

_SUBJECT = "object store"
_READ_ONLY = 0o444
_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
_OPEN_SOURCE = os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK
_NO_LINK = frozenset({errno.EXDEV, errno.EPERM, errno.EMLINK, errno.ENOTSUP, errno.EOPNOTSUPP})
_FULL = frozenset({errno.ENOSPC, errno.EDQUOT})
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class ObjectStore(Protocol):
    """Where a project's binary outputs live, by sha256 (research R14)."""

    def put(self, source: Path) -> str:
        """Store the bytes of the regular file `source`, returning their sha256."""
        ...

    def link_into(self, sha256: str, target: Path) -> bool:
        """Place the object at `target`, by link or by copy; False when the object isn't there."""
        ...

    def has(self, sha256: str) -> bool:
        """Whether the object's file is there."""
        ...

    def verify(self, sha256: str) -> bool:
        """Whether the object is there and its bytes hash to its name."""
        ...


class ObjectStoreRefusedError(OSError):
    """A refusal of the object store; `finding` names it and the next action."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def _finding(code: str, message: str, action: str) -> Finding:
    return Finding.model_validate(
        {"code": code, "severity": Severity.error, "subject": _SUBJECT, "message": message, "action": action}
    )


def _escaped(text: str) -> str:
    return _CONTROL.sub(lambda match: f"\\x{ord(match[0]):02x}", text)


@contextlib.contextmanager
def _disk_full_refused() -> Iterator[None]:
    """Turn a full disk or an exhausted quota into `storage.disk_full`; other errors pass."""
    try:
        yield
    except OSError as error:
        if error.errno not in _FULL:
            raise
        raise ObjectStoreRefusedError(
            _finding(
                DISK_FULL, "The disk is full, so the object wasn't stored.", "Free disk space, then retry."
            )
        ) from error


def _copy_synced(source: Path, destination: Path) -> None:
    """Copy the regular file `source` to the new file `destination`, read-only and synced. A failure removes
    `destination`, then raises; a source that isn't a regular file gives `NotRegularFileError`."""
    source_fd = os.open(source, _OPEN_SOURCE)
    if not stat.S_ISREG(os.fstat(source_fd).st_mode):
        os.close(source_fd)
        raise NotRegularFileError(f"{source.name}: not a regular file")
    with os.fdopen(source_fd, "rb") as reader:
        fd = os.open(destination, _CREATE, _READ_ONLY)
        try:
            os.fchmod(fd, _READ_ONLY)  # the umask can only narrow the mode `os.open` was given
            with os.fdopen(fd, "wb", closefd=False) as writer:
                shutil.copyfileobj(reader, writer)
            sync_fd(fd)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
        finally:
            os.close(fd)


def _temporary_beside(path: Path) -> Path:
    return path.parent / f".{secrets.token_hex(8)}.tmp"


class FilesystemObjectStore:
    """The object store of one project at `layout.object_files`.

    `bundles_naming` gives the project paths of the bundles that name an object's sha256; `objects.changed` lists
    them. A store built without it names none.
    """

    def __init__(
        self, layout: ProjectLayout, bundles_naming: Callable[[str], Sequence[str]] = lambda _sha256: ()
    ) -> None:
        self._layout = layout
        self._bundles_naming = bundles_naming

    def put(self, source: Path) -> str:
        folder = self._layout.object_files
        with _disk_full_refused():
            make_dirs(folder)
            temporary = _temporary_beside(folder / "x")
            try:
                _copy_synced(source, temporary)
                digest = sha256_regular(temporary)
                self._publish(temporary, digest)
            finally:
                temporary.unlink(missing_ok=True)
        return digest

    def link_into(self, sha256: str, target: Path) -> bool:
        if not self.has(sha256):
            return False
        temporary = _temporary_beside(target)
        try:
            with _disk_full_refused():
                make_dirs(target.parent)
                if not self._link_or_copy(self._layout.object_file(sha256), temporary):
                    return False
                if sha256_regular(temporary) != sha256:  # the object was edited, or the copy is damaged
                    raise self._changed(sha256)
                os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return True

    def has(self, sha256: str) -> bool:
        try:
            return stat.S_ISREG(os.lstat(self._layout.object_file(sha256)).st_mode)
        except (ValueError, OSError):
            return False

    def verify(self, sha256: str) -> bool:
        try:
            return sha256_regular(self._layout.object_file(sha256)) == sha256
        except (ValueError, OSError):
            return False

    def _publish(self, temporary: Path, digest: str) -> None:
        """Link `temporary` to the object's name, unless that name holds the same bytes already."""
        name = self._layout.object_file(digest)
        while True:
            try:
                os.link(temporary, name)
                break
            except FileExistsError:
                if self._holds_same_bytes(name, digest):
                    with contextlib.suppress(OSError):
                        os.utime(name)  # a hit renews the object's age, which collection judges (FR-035)
                    return
        try:
            sync_folder(name.parent)
        except OSError as error:
            if error.errno in _FULL:  # this call made the name, and the disk can't take it durably
                name.unlink(missing_ok=True)
            raise

    def _holds_same_bytes(self, name: Path, digest: str) -> bool:
        """Whether `name` holds bytes that hash to `digest`; False when it vanished since the link failed. Other
        bytes, or something that isn't a regular file, are refused as changed."""
        try:
            same = sha256_regular(name) == digest
        except FileNotFoundError:
            if os.path.lexists(name):  # a link to nowhere holds the name
                raise self._changed(digest) from None
            return False
        except NotRegularFileError:
            raise self._changed(digest) from None
        if not same:
            raise self._changed(digest)
        return True

    def _link_or_copy(self, stored: Path, temporary: Path) -> bool:
        """Make `temporary` another name for the object, or a copy of it where a link isn't possible; False when
        the object isn't there."""
        try:
            os.link(stored, temporary)
        except FileNotFoundError:
            return False
        except OSError as error:
            if error.errno not in _NO_LINK:
                raise
            _copy_synced(stored, temporary)
        return True

    def _changed(self, digest: str) -> ObjectStoreRefusedError:
        bundles = ", ".join(_escaped(name) for name in self._bundles_naming(digest)) or "no bundle"
        return ObjectStoreRefusedError(
            _finding(
                OBJECT_CHANGED,
                f"The object {digest} no longer matches its name. It is named by {bundles}.",
                "Restore the project folder from a copy or a Git checkout, then retry.",
            )
        )
