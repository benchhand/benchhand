# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Bundle verification: a sealed bundle against its manifest, by hashing bytes (spec 003, FR-009 to FR-011,
FR-018, FR-020; research R10; ADR-0026).

`verify_bundle` returns the findings and nothing else; an empty tuple means every listed file's bytes were hashed
and matched, and nothing stands in the folder that the manifest doesn't list. A `version.bytes_absent` finding
(info) is never a pass: that entry was not assessed, while the bundle's text is still verified.

- `version.file_missing`: a listed file, or `manifest.json`, isn't there.
- `version.file_changed`: a listed file's sha256 differs, or it isn't a regular file, or `manifest.json` doesn't
  read as a bundle manifest. A changed binary names every bundle that names its object (`bundles_naming`).
- `version.file_unlisted`: a file in the folder that the manifest doesn't list and OS and tool junk doesn't
  explain. Junk is `record.ignore.is_junk`, matched on the path below the bundle, and only for unlisted entries:
  a listed file is verified by its bytes even where a later junk rule would match it (FR-010, FR-018), and the
  manifest alone decides what a version holds, so a change to the record or to the rules changes nothing here
  (FR-020).
- `version.symlink`: a link in the bundle, listed or not, unless it is junk-named and unlisted, or a bundle path
  reached through a link (the bundle folder, or a folder above it below the project), which is then not verified.
  A link is never followed, hashed or walked into.
- `storage.path_refused`: the bundle resolves outside the project, or a listed key has an empty, `.` or `..` part.
- `version.bytes_absent`: a listed binary (a key of the manifest's `binaries` outside `record/`, which is tracked
  under every storage choice) whose bytes the storage choice keeps out. Under `ignored` (or no choice) that is a
  binary with no file. Under `lfs` it is a binary whose file is a well-formed LFS pointer (at most 1 KiB) with
  the manifest's sha256 as `oid`; a pointer that is malformed or has another oid is `version.file_changed`. Under
  `git` a missing binary is a missing file.
- A `path` in the manifest that isn't the bundle's own path is `version.file_changed` on `manifest.json`: a moved
  bundle breaks its seal (ADR-0023). A manifest with no `path` is a prototype one and isn't checked.

A file or folder that can't be read or listed raises `OSError`; nothing is skipped silently.

`verify_bundle_strict` is the seal recovery's: every look it takes goes through `strict_read.strictly`, so a
listed file or a manifest that is confirmed absent is `version.file_missing`, and one whose read fails otherwise,
`EACCES` and `EIO` included, raises `Indeterminate` rather than becoming a finding. A file that isn't a regular one
is `Indeterminate` there too (FR-060). It is given the sha256 of the manifest its caller read, and compares it with
the bytes of `manifest.json` as soon as it reads them, before it parses them or looks at any listed file: one with
another sha256, a bundle replaced in between, is `version.file_changed` on `manifest.json` alone, and nothing of the
replacement is read.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import (
    BundleManifest,
)
from benchhand_contracts.models.record.product_schema import SealedBinaries
from pydantic import ValidationError

from benchhand_core.record.ignore import is_junk
from benchhand_core.storage.bundles import MANIFEST, MANIFEST_CAP, bundles_naming, parse_manifest
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
    sha256_regular,
)
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import escaped
from benchhand_core.storage.strict_read import (
    Absent,
    lstat_strict,
    read_strict,
    sha256_strict,
    strictly,
    walk_strict,
)

FILE_CHANGED = "version.file_changed"
FILE_MISSING = "version.file_missing"
FILE_UNLISTED = "version.file_unlisted"
SYMLINK = "version.symlink"
BYTES_ABSENT = "version.bytes_absent"
PATH_REFUSED = "storage.path_refused"

LFS_POINTER_CAP = 1024  # bytes; a larger file is no LFS pointer
_POINTER = re.compile(
    rb"version https://git-lfs\.github\.com/spec/v1\noid sha256:([0-9a-f]{64})\nsize [0-9]+\n?"
)
_RECORD = "record/"  # a version's record snapshot: never a binary, tracked under every choice


def is_lfs_pointer_to(data: bytes, sha256: str) -> bool:
    """Whether `data` is a well-formed LFS pointer whose oid is `sha256`."""
    found = _POINTER.fullmatch(data)
    return found is not None and found[1].decode() == sha256


def _is_pointer_to(path: Path, sha256: str, *, strict: bool = False) -> bool:
    """Whether `path` is a well-formed LFS pointer whose oid is `sha256`."""
    if strict:  # a file over the pointer cap, no regular file or an absent one is confirmed to be no pointer
        try:
            return strictly("read", path, lambda: _is_pointer_to(path, sha256))
        except Absent:
            return False
    try:
        return is_lfs_pointer_to(read_regular(path, LFS_POINTER_CAP), sha256)
    except (FileOverCapError, NotRegularFileError):
        return False


def _strict_naming(layout: ProjectLayout, sha256: str) -> list[str]:
    """`bundles.bundles_naming` by `strict_read`: the project paths of the sealed bundles whose manifest lists
    `sha256`, sorted. A folder with no manifest, or one that isn't a bundle manifest, names none and hides none."""
    named: list[str] = []
    for folder, names, files in walk_strict(layout.sealed_root):
        if MANIFEST not in files:
            continue
        try:
            manifest = parse_manifest(read_strict(folder / MANIFEST, MANIFEST_CAP))
        except Absent:
            continue
        if manifest is not None:
            names.clear()
            if sha256 in manifest.files.values():
                named.append(folder.relative_to(layout.root).as_posix())
    return sorted(named)


def _is_link(path: Path, *, strict: bool) -> bool:
    """Whether `path` is a link; strict, a look that fails otherwise than by absence raises `Indeterminate`."""
    if not strict:
        return path.is_symlink()
    try:
        return stat.S_ISLNK(lstat_strict(path).st_mode)
    except Absent:
        return False


def _raise(error: OSError) -> None:
    raise error


@dataclass(frozen=True)
class Verified:
    """What `verify_bundle_hashing` found, and each file it hashed, by project-relative path, with its sha256:
    `manifest.json` and every listed file it could read as a regular file, whether or not the hash matched."""

    findings: tuple[Finding, ...]
    hashed: dict[str, str]


class _Verification:
    """One run over one bundle folder: the findings so far, the links seen, and the lazily asked naming. Given
    `manifest_sha256`, it is strict (`strict_read`) and verifies only the manifest with that sha256."""

    def __init__(
        self,
        layout: ProjectLayout,
        bundle: str,
        folder: Path,
        choice: SealedBinaries | None,
        *,
        manifest_sha256: str | None = None,
    ) -> None:
        self._strict = manifest_sha256 is not None
        self._expected = manifest_sha256
        self._layout = layout
        self._bundle = bundle
        self._folder = folder
        self._choice = choice
        self._links: set[str] = set()
        self._findings: list[Finding] = []
        self._hashed: dict[str, str] = {}

    def run(self) -> Verified:
        manifest = self._manifest()
        if manifest is not None:
            binaries = {key for key in manifest.binaries or () if not key.startswith(_RECORD)}
            for key, sha256 in sorted(manifest.files.items()):
                self._listed(key, sha256, binary=key in binaries)
            self._unlisted(set(manifest.files))
        for key in sorted(self._links):
            self._add(
                SYMLINK,
                Severity.error,
                key,
                f"{escaped(key)} is a link, which is never followed.",
                "Remove the link.",
            )
        return Verified(tuple(self._findings), self._hashed)

    def _add(self, code: str, severity: Severity, key: str, message: str, action: str | None = None) -> None:
        self._findings.append(
            _bundle_finding(self._bundle, key, code=code, severity=severity, message=message, action=action)
        )

    def _linked(self, key: str) -> bool:
        """Whether `key` or a folder above it, below the bundle, is a link; the first one is recorded."""
        parts = key.split("/")
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            if _is_link(self._folder / prefix, strict=self._strict):
                self._links.add(prefix)
                return True
        return False

    def _manifest(self) -> BundleManifest | None:
        if self._linked(MANIFEST):
            return None
        if not self._manifest_stands():
            self._add(
                FILE_MISSING,
                Severity.error,
                MANIFEST,
                f"{MANIFEST} is missing, so the bundle can't be verified.",
                "Restore the bundle from a copy or a Git checkout.",
            )
            return None
        read = self._read_manifest()
        if self._replaced(read[1] if read else None):
            return None
        manifest = parse_manifest(read[0] if read else b"")
        if manifest is None:
            self._add(
                FILE_CHANGED,
                Severity.error,
                MANIFEST,
                f"{MANIFEST} doesn't read as a bundle manifest, so the bundle can't be verified.",
                "Restore the bundle from a copy or a Git checkout.",
            )
        elif manifest.path is not None and manifest.path != self._where():
            self._add(
                FILE_CHANGED,
                Severity.error,
                MANIFEST,
                f"{MANIFEST} names the bundle {escaped(manifest.path)}, so a bundle moved here breaks its seal.",
                "Put the bundle back where it was sealed, or seal it again.",
            )
        return manifest

    def _manifest_stands(self) -> bool:
        if not self._strict:
            return os.path.lexists(self._folder / MANIFEST)
        try:
            lstat_strict(self._folder / MANIFEST)
        except Absent:
            return False
        return True

    def _read_manifest(self) -> tuple[bytes, str] | None:
        """The bytes of `manifest.json` and their sha256, hashed once as read before they are parsed, so a manifest
        that doesn't parse is stamped too; None where it can't be read. One over the cap is read as absent and left unstamped: it is never
        read past the cap (ADR-0026)."""
        path = self._folder / MANIFEST
        try:
            data = read_strict(path, MANIFEST_CAP) if self._strict else read_regular(path, MANIFEST_CAP)
        except (Absent, OSError):  # strict, an indeterminate read raises `Indeterminate`
            return None
        digest = hashlib.sha256(data).hexdigest()
        self._hashed[f"{self._bundle}/{MANIFEST}"] = digest
        return data, digest

    def _replaced(self, digest: str | None) -> bool:
        """Whether the manifest read, with sha256 `digest`, isn't the one whose sha256 the caller gave: then it is
        `version.file_changed`, and the bundle is verified no further. An unread manifest is judged by its finding."""
        if self._expected is None or digest is None or digest == self._expected:
            return False
        self._add(
            FILE_CHANGED,
            Severity.error,
            MANIFEST,
            f"{MANIFEST} changed after it was read, so the bundle wasn't verified against the manifest that was "
            "read.",
            "Find out what rewrote the bundle, then seal again.",
        )
        return True

    def _where(self) -> str:
        """The project-relative path of the folder being verified."""
        return self._folder.relative_to(self._layout.root.resolve()).as_posix()

    def _listed(self, key: str, sha256: str, *, binary: bool) -> None:
        if "" in (parts := key.split("/")) or "." in parts or ".." in parts:
            self._add(
                PATH_REFUSED,
                Severity.error,
                "",
                f"The manifest lists {escaped(key)!r}, which isn't a plain path below its bundle.",
                "Restore the bundle from a copy or a Git checkout.",
            )
        elif not self._linked(key):
            self._listed_file(key, sha256, binary=binary)

    def _listed_file(self, key: str, sha256: str, *, binary: bool) -> None:
        path = self._folder / key
        try:
            actual = sha256_strict(path) if self._strict else sha256_regular(path)
        except (Absent, FileNotFoundError, NotADirectoryError):
            self._missing(key, binary=binary)
        except NotRegularFileError:
            self._changed(key, sha256, binary=binary, why="isn't a regular file")
        else:
            # a key `manifest.json` in `files` keeps the hash of the bytes parsed
            self._hashed.setdefault(f"{self._bundle}/{key}", actual)
            if actual != sha256:
                self._differs(key, path, sha256, binary=binary)

    def _missing(self, key: str, *, binary: bool) -> None:
        if binary and self._choice in (None, SealedBinaries.ignored):
            self._absent(key)
        else:
            self._add(
                FILE_MISSING,
                Severity.error,
                key,
                f"{escaped(key)} is listed but missing.",
                "Restore the bundle from a copy or a Git checkout.",
            )

    def _differs(self, key: str, path: Path, sha256: str, *, binary: bool) -> None:
        if (
            binary
            and self._choice is SealedBinaries.lfs
            and _is_pointer_to(path, sha256, strict=self._strict)
        ):
            self._absent(key)
        else:
            self._changed(key, sha256, binary=binary, why="changed after it was sealed")

    def _absent(self, key: str) -> None:
        self._add(
            BYTES_ABSENT,
            Severity.info,
            key,
            f"{escaped(key)} is a binary this clone doesn't hold, so it wasn't assessed.",
            "Fetch the binaries, or build the version again.",
        )

    def _changed(self, key: str, sha256: str, *, binary: bool, why: str) -> None:
        message = f"{escaped(key)} {why}."
        if binary:
            named = (
                _strict_naming(self._layout, sha256) if self._strict else bundles_naming(self._layout)(sha256)
            )
            naming = ", ".join(escaped(name) for name in named) or "no bundle"
            message += f" Its object {sha256} is named by {naming}."
        self._add(
            FILE_CHANGED, Severity.error, key, message, "Restore the bundle from a copy or a Git checkout."
        )

    def _walk(self) -> Iterator[tuple[str | Path, list[str], list[str]]]:
        """The bundle folder's walk; a folder that can't be listed raises. Strict, it is `strict_read.walk_strict`,
        each listing and each entry's type a look of its own."""
        if self._strict:
            yield from walk_strict(self._folder)
        else:
            yield from os.walk(self._folder, onerror=_raise)

    def _unlisted(self, listed: set[str]) -> None:
        for folder, names, files in self._walk():
            below = Path(folder).relative_to(self._folder)
            for name in names[:]:
                if is_junk(below / name):
                    names.remove(name)  # a junk folder hides what is below it
                elif _is_link(Path(folder) / name, strict=self._strict):
                    self._links.add((below / name).as_posix())
                    names.remove(name)
            for name in files:
                self._unlisted_file(below / name, listed)

    def _unlisted_file(self, relative: Path, listed: set[str]) -> None:
        key = relative.as_posix()
        if key in listed or key == MANIFEST or is_junk(relative):
            return
        if _is_link(self._folder / relative, strict=self._strict):
            self._links.add(key)
        else:
            self._add(
                FILE_UNLISTED,
                Severity.error,
                key,
                f"{escaped(key)} stands in the bundle but the manifest doesn't list it.",
                "Remove it, or restore the bundle from a copy or a Git checkout.",
            )


def verify_bundle_hashing(
    layout: ProjectLayout,
    bundle: str,
    sealed_binaries: SealedBinaries | None = None,
    *,
    manifest_sha256: str | None = None,
) -> Verified:
    """`verify_bundle`, with each file it hashed (FR-051). With `manifest_sha256` it is `verify_bundle_strict`'s:
    every look is strict, and a `manifest.json` whose bytes have another sha256 is `version.file_changed`, with
    nothing else of the bundle read."""
    if _linked_component(
        layout.root, bundle, strict=manifest_sha256 is not None
    ):  # before any resolution, which a loop would fail
        return _through_a_link(bundle)
    try:
        folder = inside(layout.root, bundle)
    except PathOutsideRootError:
        return _refused(
            PATH_REFUSED,
            bundle,
            f"{escaped(bundle)} resolves outside the project, so it wasn't verified.",
            "Name a bundle below the project folder.",
        )
    if folder != Path(os.path.normpath(layout.root.resolve() / bundle)):
        return _through_a_link(bundle)
    return _Verification(layout, bundle, folder, sealed_binaries, manifest_sha256=manifest_sha256).run()


def _through_a_link(bundle: str) -> Verified:
    return _refused(
        SYMLINK,
        bundle,
        f"{escaped(bundle)} is reached through a link, which is never followed, so it wasn't verified.",
        "Replace the link with the bundle itself, restored from a copy or a Git checkout.",
    )


def _linked_component(root: Path, bundle: str, *, strict: bool = False) -> bool:
    """Whether the bundle path or a folder on it, below `root`, is a link."""
    parts = bundle.split("/")
    return any(_is_link(root / "/".join(parts[:depth]), strict=strict) for depth in range(1, len(parts) + 1))


def _refused(code: str, bundle: str, message: str, action: str) -> Verified:
    """The one finding of a bundle that isn't verified at all, as its folder can't be trusted to be its own."""
    fields = {"code": code, "severity": Severity.error, "subject": escaped(bundle), "message": message}
    return Verified((Finding.model_validate({**fields, "action": action}),), {})


def verify_bundle(
    layout: ProjectLayout, bundle: str, sealed_binaries: SealedBinaries | None = None
) -> tuple[Finding, ...]:
    """Verify the bundle at the project-relative path `bundle` against its `manifest.json`, under the storage
    choice `sealed_binaries` (`None` is the default, `ignored`). The findings are in the module docstring; no
    finding is a pass."""
    return verify_bundle_hashing(layout, bundle, sealed_binaries).findings


def verify_bundle_strict(
    layout: ProjectLayout, bundle: str, manifest_sha256: str, sealed_binaries: SealedBinaries | None = None
) -> tuple[Finding, ...]:
    """`verify_bundle` for the seal's recovery: a look that fails otherwise than by absence raises `Indeterminate`
    (`strict_read`), so no unreadable file is ever reported as missing or changed. It verifies the manifest the
    caller already read, whose sha256 is `manifest_sha256`: a `manifest.json` that has another sha256 when the
    verification reads it, replaced or rewritten since, is `version.file_changed`, found before any listed file is
    read, so no other manifest passes and no read of the replacement's files decides the answer."""
    return verify_bundle_hashing(layout, bundle, sealed_binaries, manifest_sha256=manifest_sha256).findings


def _bundle_finding(bundle: str, key: str, **given: object) -> Finding:
    """A finding of `bundle` with the `code`, `severity`, `message` and `action` given (no action when that is
    None), on `key` below it, or on the bundle itself when `key` is empty."""
    where = f"{bundle}/{key}" if key else bundle
    fields = {"subject": escaped(bundle)} | {name: value for name, value in given.items() if value}
    try:
        return Finding.model_validate({**fields, "path": where})
    except ValidationError:  # a path the contract doesn't allow: the finding names the subject alone
        return Finding.model_validate(fields)
