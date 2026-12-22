# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The parts of a sealed version, for `version.parts` (spec 003, FR-050, FR-051, FR-054; data-model.md
"`version.parts`"; plan-review C3).

`read_version_parts` reads one version's `manifest.json` and returns the `VersionPartsPayload` of
`contracts/version/parts.tsp` with the files it read. A sealed version is `.benchhand/sealed/versions/<V>`. With
`legacy_record` a prototype version is read where it lies, `hw/versions/<V>` (FR-005). No `version` reads the
highest taken label (a version folder, a claim or a prototype folder), and a sealed folder wins over a prototype folder of the same label.

Each part lists the outputs its manifest entry names: `parts.<PN>.outputs` holds paths below `build/`, and each is
the `files` key `build/<output>`. A `build/` file that no part lists goes to `assembly_outputs`, which a `pn`
filter leaves out. A prototype version has no `outputs` field, so its parts list none.

An output is `present` when its bytes hash to the manifest's sha256, and not `present` when the storage choice
keeps them out of this clone (a `version.bytes_absent` finding of `verify_bundle_hashing`). The verification runs
only when an output is listed, and it must run against the manifest that was read.

The read refuses with `PartsRefusedError`, which carries the findings, and no payload when:
- the label is collided (`version.label_collision`, the findings of `check_label_collisions_reading`), including a
  highest label whose folder is gone and whose claim stands: the read never falls back to an older version;
- no such version is sealed (`version.not_sealed`);
- its manifest is missing (`version.file_missing`), or doesn't read as a version's, or lists an output that isn't
  a `files` key (`version.file_changed`);
- a listed output is missing or changed, or a verification finding names the manifest or no path (the findings of
  `verify_bundle_hashing`), or the manifest verified isn't the one read (`version.file_changed`);
- the version's sealed `record/product.yaml`, when its manifest lists one, doesn't match the manifest, or is at a
  record version the prototype wrote (`evidence.prototype_sealed`), or resolves outside the project
  (`storage.path_refused`), or is missing, past the text cap or not YAML (`evidence.snapshot_unreadable`); a
  manifest that lists no snapshot reads;
- a named `pn` isn't a part of the version (`version.part_unknown`);
- the manifest read for the payload isn't the one the collision check read for its label (`version.file_changed`),
  so a checkout between the two reads can't give parts the label's claim doesn't cover.

A caller that decides on the work of a call before the read hashes in bulk (spec 011, FR-011) passes
`before_hashing`: it is called with the payload, each output taken as present but a binary with no file on disk
under `ignored` (from its metadata), and the size on disk of the files the
verification will hash, before any of them is hashed. It refuses the read by raising `PartsRefusedError`, which
carries the files read before it. `hashed_bytes` is that size.

`files_read` maps each project-relative file the read took in to its sha256 (FR-051): the manifest, each file the
verification hashed, and each claim file and version manifest the collision check read. A refusal carries the files
read before it as its own `files_read`, so a refused call is stamped with the files that established the refusal.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import (
    BundleManifest,
)
from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_contracts.models.version.parts_schema import PartOutput, SealedPart, VersionPartsPayload
from pydantic import ValidationError

from benchhand_core.record.errors import RECORD_VERSION, SOURCE_VERSIONS
from benchhand_core.record.formats import MAX_TEXT_BYTES, FormatError, parse_yaml
from benchhand_core.storage.bundles import MANIFEST, MANIFEST_CAP, PATH_REFUSED
from benchhand_core.storage.inside import FileOverCapError, PathOutsideRootError, inside, read_regular
from benchhand_core.storage.labels import check_label_collisions_reading, taken_labels
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.legacy import LegacyPathRefusedError, legacy_tree
from benchhand_core.storage.objects import escaped
from benchhand_core.storage.verify import BYTES_ABSENT, FILE_CHANGED, FILE_MISSING, verify_bundle_hashing

NOT_SEALED = "version.not_sealed"
PART_UNKNOWN = "version.part_unknown"
PROTOTYPE_SEALED = "evidence.prototype_sealed"
SNAPSHOT_UNREADABLE = "evidence.snapshot_unreadable"

_BUILD = "build/"
_SNAPSHOT_PRODUCT = "record/product.yaml"
_SEALED_VERSIONS = ".benchhand/sealed/versions"
_LEGACY_VERSIONS = "hw/versions"


class PartsRefusedError(Exception):
    """`version.parts` refused: `findings` name why and the next action, and `files_read` the files read before
    the refusal, by project-relative path, with their sha256."""

    def __init__(self, *findings: Finding) -> None:
        super().__init__(findings[0].message)
        self.findings = findings
        self.files_read: dict[str, str] = {}


@dataclass(frozen=True)
class VersionParts:
    """The payload of `version.parts`, and the files its read hashed, each by project-relative path."""

    payload: VersionPartsPayload
    files_read: dict[str, str]
    hashed_bytes: int = 0  # the size on disk of the files the verification hashed, as they stood before it


@dataclass(frozen=True)
class _Located:
    """A version's folder, project-relative, and the raw bytes of its manifest."""

    path: str
    raw: bytes
    prototype: bool


def _refusal(code: str, label: str, message: str, action: str, path: str | None = None) -> PartsRefusedError:
    fields: dict[str, object] = {
        "code": code,
        "severity": Severity.error,
        "subject": label,
        "message": message,
        "action": action,
    }
    if path is not None:
        fields["path"] = path
    return PartsRefusedError(Finding.model_validate(fields))


def _unreadable(label: str, path: str, why: str) -> PartsRefusedError:
    return _refusal(
        FILE_CHANGED,
        label,
        f"{path}/{MANIFEST} {why}, so the parts of {label} can't be read.",
        "Restore the version from a copy or a Git checkout.",
        f"{path}/{MANIFEST}",
    )


def _latest_label(layout: ProjectLayout) -> str:
    """The highest taken label (`taken_labels`: version folders and claims of `sealed/versions/`, and with
    `legacy_record` `hw/versions/`). It is the label that the read opens, even when its folder is gone; the read
    never falls back to an older one."""
    labels = list(taken_labels(layout))
    if not labels:
        raise _refusal(
            NOT_SEALED,
            "versions",
            "No version is sealed in this project.",
            "Seal a version, then read its parts.",
        )
    return max(labels, key=lambda label: int(label[1:]))


def _read_sealed(layout: ProjectLayout, label: str) -> _Located | None:
    """The sealed folder's manifest bytes; None where no folder of that label stands."""
    folder = layout.sealed_version(label)
    path = f"{_SEALED_VERSIONS}/{label}"
    try:
        return _Located(path, read_regular(folder / MANIFEST, MANIFEST_CAP), prototype=False)
    except (FileNotFoundError, NotADirectoryError):
        if not folder.is_dir():
            return None
        raise _refusal(
            FILE_MISSING,
            label,
            f"{path}/{MANIFEST} is missing, so the parts of {label} can't be read.",
            "Restore the version from a copy or a Git checkout.",
            f"{path}/{MANIFEST}",
        ) from None
    except OSError:
        raise _unreadable(label, path, "can't be read as a regular file") from None


def _read_prototype(layout: ProjectLayout, label: str) -> _Located | None:
    """The prototype folder's manifest bytes; None with `legacy_record` off or where no such folder stands."""
    path = f"{_LEGACY_VERSIONS}/{label}"
    with legacy_tree(layout) as tree:
        if tree is None or tree.unopened is not None:
            return None
        try:
            return _Located(path, tree.read(f"{path}/{MANIFEST}", MANIFEST_CAP), prototype=True)
        except FileNotFoundError:
            return None
        except LegacyPathRefusedError as refused:
            raise PartsRefusedError(refused.finding) from None
        except OSError:
            raise _unreadable(label, path, "can't be read as a regular file") from None


def _locate(layout: ProjectLayout, label: str) -> _Located:
    found = _read_sealed(layout, label) or _read_prototype(layout, label)
    if found is None:
        raise _refusal(
            NOT_SEALED,
            label,
            f"The version {label} isn't sealed in this project.",
            "Name a sealed version, or leave the version out to read the latest.",
        )
    return found


def _manifest(label: str, located: _Located) -> BundleManifest:
    """The parsed manifest. A sealed version's must name its own label and its build digest."""
    try:
        manifest = BundleManifest.model_validate_json(located.raw)
    except ValueError:
        raise _unreadable(label, located.path, "doesn't read as a bundle manifest") from None
    if not located.prototype and (manifest.version != label or manifest.build_digest is None):
        raise _unreadable(label, located.path, "names another version or no build digest")
    return manifest


def _part_outputs(label: str, located: _Located, manifest: BundleManifest) -> dict[str, list[str]]:
    """The `files` keys that each part lists, by PN; an output that isn't a `files` key refuses the read."""
    listed: dict[str, list[str]] = {}
    for pn, part in sorted((manifest.parts or {}).items()):
        keys = [_BUILD + output for output in part.outputs or []]
        if missing := [key for key in keys if key not in manifest.files]:
            raise _unreadable(
                label, located.path, f"lists {escaped(missing[0])} for {escaped(pn)} but not as a file"
            )
        listed[pn] = keys
    return listed


def _snapshot_unreadable(label: str, path: str, why: str) -> PartsRefusedError:
    return _refusal(
        SNAPSHOT_UNREADABLE,
        label,
        f"The manifest of {label} lists {path}, which {why}, so whether the prototype sealed it can't be told.",
        "Restore the version from a copy or a Git checkout.",
        path,
    )


def _snapshot_version(
    layout: ProjectLayout, label: str, located: _Located, manifest: BundleManifest, reads: dict[str, str]
) -> object:
    """The `record_version` of the version's sealed product.yaml, None when the manifest lists no snapshot (a read of
    the manifest alone stays valid). The path is resolved inside the project before
    it is read (`PATH_REFUSED` when it leaves it), and the file read must be the one the manifest lists, by its
    sha256, so the version checked is the one the seal covers. A listed product that is missing, can't be read,
    is past the text cap, doesn't parse or has no recognised integer `record_version` (a prototype's or the current
    one) refuses (`SNAPSHOT_UNREADABLE`)."""
    listed = manifest.files.get(_SNAPSHOT_PRODUCT)
    if listed is None:
        return None
    path = f"{located.path}/{_SNAPSHOT_PRODUCT}"
    try:
        resolved = inside(layout.root, path)
    except PathOutsideRootError:
        raise _refusal(
            PATH_REFUSED,
            label,
            f"{escaped(path)} resolves outside the project, so the parts of {label} can't be read.",
            "Name a bundle below the project folder.",
            path,
        ) from None
    except OSError:
        raise _snapshot_unreadable(label, path, "can't be resolved") from None
    try:
        raw = read_regular(resolved, MAX_TEXT_BYTES)
    except FileNotFoundError:
        raise _snapshot_unreadable(label, path, "is missing") from None
    except FileOverCapError:
        raise _snapshot_unreadable(label, path, "is past the text cap") from None
    except OSError:
        raise _snapshot_unreadable(label, path, "can't be read") from None
    digest = hashlib.sha256(raw).hexdigest()
    reads[path] = digest
    if digest != listed:
        raise _refusal(
            FILE_CHANGED,
            label,
            f"{path} doesn't match the manifest, so the parts of {label} can't be read.",
            "Restore the version from a copy or a Git checkout.",
            path,
        )
    try:
        found = parse_yaml(raw.decode("utf-8"))
    except (FormatError, UnicodeDecodeError):
        raise _snapshot_unreadable(label, path, "doesn't parse as YAML") from None
    version = found.get("record_version") if isinstance(found, dict) else None
    if isinstance(version, bool) or version not in (*SOURCE_VERSIONS, RECORD_VERSION):
        raise _snapshot_unreadable(label, path, "has no recognised integer record_version")
    return version


def _unprototype(
    layout: ProjectLayout, label: str, located: _Located, manifest: BundleManifest, reads: dict[str, str]
) -> None:
    """Refuse a sealed version whose snapshot was sealed at a record version the prototype wrote
    (`evidence.prototype_sealed`): its history is no longer read, so no parts of it are listed."""
    if located.prototype:
        return
    version = _snapshot_version(layout, label, located, manifest, reads)
    if isinstance(version, bool) or version not in SOURCE_VERSIONS:
        return
    path = f"{located.path}/{_SNAPSHOT_PRODUCT}"
    raise _refusal(
        PROTOTYPE_SEALED,
        label,
        f"The version {label} was sealed at the prototype's record_version {version}, and the prototype's sealed "
        "history is no longer read.",
        "Build a new version of the current record, then read its parts.",
        path,
    )


@dataclass(frozen=True)
class _Version:
    """One version read: its label, where it lies, its parsed manifest and its version digest."""

    label: str
    located: _Located
    manifest: BundleManifest
    digest: str


def _collided(layout: ProjectLayout, label: str, reads: dict[str, str]) -> None:
    """Add the files the collision check read to `reads`; a collision of `label` refuses the read."""
    check = check_label_collisions_reading(layout)
    reads.update(check.reads)
    if found := [finding for finding in check.findings if finding.subject == label]:
        raise PartsRefusedError(*found)


def _checked(label: str, located: _Located, digest: str, reads: dict[str, str]) -> None:
    """Refuse a sealed version whose manifest, as read for the payload with the sha256 `digest`, isn't the one the
    collision check read for its label: its claim was checked against those bytes only. Then the manifest is in
    `reads`. A prototype version has no claim."""
    path = f"{located.path}/{MANIFEST}"
    if not located.prototype and reads.get(path) != digest:
        raise _unreadable(label, located.path, "changed while it was read")
    reads[path] = digest


def _verified(
    layout: ProjectLayout,
    read: _Version,
    keys: set[str],
    choice: SealedBinaries | None,
    reads: dict[str, str],
) -> set[str]:
    """The keys of `keys` whose bytes this clone doesn't hold; each file the verification hashed is added to
    `reads`. Nothing is verified, and nothing hashed, when `keys` is empty. The read refuses on any finding that
    names no path or the manifest, on an output that is missing or changed, and when the manifest that was verified
    isn't the manifest that was read."""
    if not keys:
        return set()
    version = read.located
    manifest_path = f"{version.path}/{MANIFEST}"
    wanted = {f"{version.path}/{key}": key for key in keys}
    verified = verify_bundle_hashing(layout, version.path, choice)
    reads.update({path: sha256 for path, sha256 in verified.hashed.items() if path != manifest_path})
    absent: set[str] = set()
    refused: list[Finding] = []
    for finding in verified.findings:
        if finding.path is None or finding.path == manifest_path:
            refused.append(finding)
        elif finding.path in wanted and finding.code == BYTES_ABSENT:
            absent.add(wanted[finding.path])
        elif finding.path in wanted and finding.severity is Severity.error:
            refused.append(finding)
    if not refused and verified.hashed.get(manifest_path) != read.digest:
        refused.append(_unreadable(read.label, version.path, "changed while it was read").findings[0])
    if refused:
        raise PartsRefusedError(*refused)
    return absent


def _selected(
    label: str, listed: dict[str, list[str]], manifest: BundleManifest, pn: str | None
) -> tuple[dict[str, list[str]], list[str] | None]:
    """The parts to show, and the assembly-wide keys (None when `pn` names one part)."""
    if pn is None:
        taken = {key for keys in listed.values() for key in keys}
        return listed, sorted(key for key in manifest.files if key.startswith(_BUILD) and key not in taken)
    if pn not in listed:
        raise _refusal(
            PART_UNKNOWN,
            label,
            f"The version {label} has no part {escaped(pn)}.",
            "Name a part of the version, or leave the part out to read them all.",
        )
    return {pn: listed[pn]}, None


def _payload(
    version: _Version, shown: tuple[dict[str, list[str]], list[str] | None], absent: set[str]
) -> VersionPartsPayload:
    chosen, assembly = shown
    manifest = version.manifest

    def output(key: str) -> PartOutput:
        return PartOutput(path=key, sha256=manifest.files[key], present=key not in absent)

    try:
        return VersionPartsPayload(
            version=version.label,
            path=version.located.path,
            manifest_sha256=version.digest,
            build_digest=None if version.located.prototype else manifest.build_digest,
            parts=[
                SealedPart(
                    pn=pn,
                    rev=(manifest.parts or {})[pn].rev,
                    source_sha256=(manifest.parts or {})[pn].source_sha256,
                    outputs=[output(key) for key in keys],
                )
                for pn, keys in chosen.items()
            ],
            assembly_outputs=None if assembly is None else [output(key) for key in assembly],
        )
    except ValidationError:
        raise _unreadable(
            version.label, version.located.path, "doesn't hold parts and outputs this tool can list"
        ) from None


BeforeHashing = Callable[[VersionPartsPayload, int], None]
"""What `read_version_parts` calls before it hashes: the payload, with every output present but a binary that isn't on
disk under a choice that keeps binaries out of a clone, and the bytes to hash."""


def _unheld(
    layout: ProjectLayout,
    located: _Located,
    manifest: BundleManifest,
    keys: set[str],
    choice: SealedBinaries | None,
) -> set[str]:
    """The keys of `keys` that are binaries with no file on disk, under a choice whose verification gives such a
    binary `version.bytes_absent` (`ignored`, the default): from their metadata, none read."""
    if choice not in (None, SealedBinaries.ignored):
        return set()
    unheld: set[str] = set()
    for key in keys & set(manifest.binaries or ()):
        try:
            os.stat(layout.root / located.path / key)
        except (FileNotFoundError, NotADirectoryError):
            unheld.add(key)
        except (OSError, ValueError):
            continue
    return unheld


def _bundle_bytes(layout: ProjectLayout, located: _Located, manifest: BundleManifest) -> int:
    """The size on disk of each file the manifest lists, which the verification hashes: from their metadata, none
    read. A file that can't be stat'ed counts 0; the verification gives it its finding."""
    total = 0
    for key in manifest.files:
        try:
            total += os.stat(layout.root / located.path / key).st_size
        except (OSError, ValueError):
            continue
    return total


def read_version_parts(
    layout: ProjectLayout,
    *,
    version: str | None = None,
    pn: str | None = None,
    sealed_binaries: SealedBinaries | None = None,
    before_hashing: BeforeHashing | None = None,
) -> VersionParts:
    """The parts of the sealed version `version`, the latest when it is None, or of the one part `pn`, under the
    storage choice `sealed_binaries` (`None` is the default, `ignored`). `before_hashing` is called before the
    outputs are hashed (the module docstring). Nothing is written. A refusal raises `PartsRefusedError`; the module
    docstring lists them."""
    reads: dict[str, str] = {}
    try:
        return _read(layout, (version, pn), sealed_binaries, reads, before_hashing)
    except PartsRefusedError as refused:
        refused.files_read = dict(reads)
        raise


def _read(
    layout: ProjectLayout,
    named: tuple[str | None, str | None],
    sealed_binaries: SealedBinaries | None,
    reads: dict[str, str],
    before_hashing: BeforeHashing | None,
) -> VersionParts:
    """`read_version_parts` of the version and part `named`, each file read added to `reads` as it is read."""
    version, pn = named
    label = version or _latest_label(layout)
    _collided(layout, label, reads)
    located = _locate(layout, label)
    digest = hashlib.sha256(located.raw).hexdigest()
    _checked(label, located, digest, reads)
    manifest = _manifest(label, located)
    _unprototype(layout, label, located, manifest, reads)
    read = _Version(label, located, manifest, digest)
    shown = _selected(label, _part_outputs(label, located, manifest), manifest, pn)
    keys = {key for kept in shown[0].values() for key in kept} | set(shown[1] or ())
    hashed = _bundle_bytes(layout, located, manifest) if keys else 0
    if before_hashing is not None:
        before_hashing(
            _payload(read, shown, _unheld(layout, located, manifest, keys, sealed_binaries)), hashed
        )
    absent = _verified(layout, read, keys, sealed_binaries, reads)
    return VersionParts(_payload(read, shown, absent), dict(reads), hashed)
