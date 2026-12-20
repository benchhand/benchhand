# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Version labels and their claims (spec 003, FR-016, FR-024, FR-059, FR-060; research R8 and R9; owner answer 003-Q1).

`next_label` is one more than the highest label among the entries of `sealed/versions/`, the version folders and
the label claims. With `legacy_record` the prototype's `hw/versions/` entries count too. A label is never reused,
so an empty folder, an unsealed one and a claim whose folder is gone each hold their label.

`published_labels` gives the labels a seal published, a claim or a version folder's manifest, never one only an
empty or unsealed folder reserves.

`write_label_claim` writes `sealed/versions/<V>.<sha12>.claim.json` once a version has published. Its fields come
from the generated `LabelClaim` model: the label, the version digest (FR-059, the sha256 of the raw bytes of
`<V>/manifest.json`, whose first 12 hex digits are in the file name) and the build digest of the staged build the
seal sealed, which the version's manifest carries.

`claimed_build_digests` gives the build digests those seals name, so the seal never seals a staged build twice.

`check_label_collisions` reports `version.label_collision` for each label with two different seals, naming each
seal's version digest, build digest and claim path. A version folder without a claim still holds a seal, with the
claim computed from its manifest (FR-060), named by the path where its claim would stand. The user resolves a
collision by deleting the losing claim in git; it is resolved once `<V>/` verifies against the one claim left, that is,
once the sha256 of the raw bytes of `<V>/manifest.json` is the `manifest_sha256` that claim names. With one claim left
and a manifest that is missing, unreadable, mid-merge or of another digest, the check still reports
`version.label_collision`, naming the claim. Only that digest is compared here: checking the other files of a
mixed merge against the manifest belongs to `verify_bundle`, which validation also runs. The check only reads. A claim
file that is malformed or whose name doesn't match its content is no seal, but its name still holds its label.
`check_label_collisions_strictly`, the seal's preflight, reads through `strict_read`: a claim file or manifest that
can't be read for another reason than its absence raises `Indeterminate` rather than counting as no seal.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import stat
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import (
    BundleKind,
    BundleManifest,
)
from benchhand_contracts.models.record.label_claim_schema import (
    LabelClaim,
)

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.storage.atomic import write_new
from benchhand_core.storage.bundles import MANIFEST, MANIFEST_CAP
from benchhand_core.storage.inside import read_regular
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.legacy import legacy_tree
from benchhand_core.storage.strict_read import Absent, lstat_strict, names_strict, read_strict

LABEL_COLLISION = "version.label_collision"

_CLAIM_SUFFIX = ".claim.json"
_LEGACY_VERSIONS = "hw/versions"


class LabelClaimUnavailableError(ValueError):
    """A version folder whose manifest is missing or invalid, or has no version label or build digest of its own, so
    no claim can be computed from it."""


@dataclass(frozen=True)
class _Seal:
    """One seal of a label: its claim, and the project-relative path of the claim file (for a claim computed from a
    folder, where the file would stand)."""

    claim: LabelClaim
    path: str
    from_file: bool = True


def _is_label(layout: ProjectLayout, name: str) -> bool:
    try:
        layout.sealed_version(name)
    except ValueError:
        return False
    return True


def _claim_parts(layout: ProjectLayout, name: str) -> tuple[str, str] | None:
    """The label and the 12 digest digits of a claim file name `<V>.<sha12>.claim.json`, None for any other name."""
    stem = name.removesuffix(_CLAIM_SUFFIX)
    if stem == name:
        return None
    label, _, sha12 = stem.partition(".")
    try:
        layout.label_claim(label, sha12)
    except ValueError:
        return None
    return label, sha12


def _names(folder: Path) -> list[str]:
    try:
        return sorted(os.listdir(folder))
    except FileNotFoundError:
        return []


def _label_of(layout: ProjectLayout, name: str) -> str | None:
    """The label that the entry `name` of `sealed/versions/` holds: a version folder's name, or a claim's label."""
    if (parts := _claim_parts(layout, name)) is not None:
        return parts[0]
    return name if _is_label(layout, name) else None


def _legacy_labels(layout: ProjectLayout) -> Iterator[str]:
    """The labels in the prototype's `hw/versions/`; nothing with `legacy_record` off or no such folder."""
    with legacy_tree(layout) as tree:
        if tree is None:
            return
        if tree.unopened is not None:
            raise tree.unopened
        try:
            names = tree.names(_LEGACY_VERSIONS)
        except FileNotFoundError:
            return
    yield from (name for name in names if _is_label(layout, name))


def taken_labels(layout: ProjectLayout) -> Iterator[str]:
    """Each label that `sealed/versions/` holds as a folder or a claim and, with `legacy_record`, `hw/versions/` holds."""
    for name in _names(layout.sealed(BundleKind.versions)):
        if (label := _label_of(layout, name)) is not None:
            yield label
    yield from _legacy_labels(layout)


def _confirmed_unsealed(manifest: Path) -> bool:
    """Whether `manifest` is confirmed absent: `FileNotFoundError`, or `NotADirectoryError` for a folder that is
    a file. Any other failure (`EACCES`, ...) is indeterminate, not absence."""
    try:
        os.lstat(manifest)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        pass
    return False


def published_labels(layout: ProjectLayout) -> frozenset[str]:
    """Each label of `sealed/versions/` that a seal published: one a claim file names, or whose version folder holds
    a `manifest.json` entry, whether or not it reads or can be probed (only a confirmed absence skips it). An empty or unsealed folder only reserves its label
    (`taken_labels`), and publishes nothing. A damaged seal stays published, so a reader of it refuses it: a claim
    whose folder is gone or doesn't verify (`check_label_collisions`), or a manifest that doesn't read. The prototype's
    `hw/versions/` is not read. Only reads."""
    versions = layout.sealed(BundleKind.versions)
    found: set[str] = set()
    for name in _names(versions):
        if (parts := _claim_parts(layout, name)) is not None:
            found.add(parts[0])
        elif _is_label(layout, name) and not _confirmed_unsealed(versions / name / MANIFEST):
            found.add(name)
    return frozenset(found)


def next_label(layout: ProjectLayout) -> str:
    """One more than the highest taken label, `v1` when none is taken (FR-016). Reads `sealed/versions/` and, with
    `legacy_record`, `hw/versions/`; a prototype folder that can't be opened or read is raised, not skipped."""
    highest = max((int(label[1:]) for label in taken_labels(layout)), default=0)
    return f"v{highest + 1}"


Reads = dict[str, str]
"""The sha256 of each file a check read, by project-relative path."""


def _lenient_bytes(path: Path) -> bytes:
    return read_regular(path, MANIFEST_CAP)


def _strict_bytes(path: Path) -> bytes:
    """The bytes of the regular file `path` through `strict_read`: a confirmed absence is `FileNotFoundError`, which
    the readers here take for a missing file, and any other failure raises `Indeterminate`."""
    try:
        return read_strict(path, MANIFEST_CAP)
    except Absent:
        raise FileNotFoundError(errno.ENOENT, "absent", str(path)) from None


@dataclass(frozen=True)
class _Look:
    """How a check looks at `sealed/versions/`: its reader of a file, its listing of a folder, and the files it read,
    noted in `reads` when that is kept. The lenient look takes any failure for a missing file; the strict one, the
    seal's preflight, raises `Indeterminate` for any failure but a confirmed absence."""

    read_bytes: Callable[[Path], bytes] = _lenient_bytes
    names: Callable[[Path], list[str]] = _names
    reads: Reads | None = None

    def read(self, layout: ProjectLayout, path: Path) -> bytes:
        """The bytes of the regular file `path`, noted in `reads` once read."""
        raw = self.read_bytes(path)
        if self.reads is not None:
            self.reads[_project_path(layout, path)] = hashlib.sha256(raw).hexdigest()
        return raw


_LENIENT = _Look()
_STRICT = _Look(_strict_bytes, names_strict)


def _manifest_digest(layout: ProjectLayout, label: str, look: _Look) -> str | None:
    """The sha256 of the raw bytes of `<label>/manifest.json` (the version digest, FR-059), None where it can't be
    read."""
    try:
        return hashlib.sha256(look.read(layout, layout.sealed_version(label) / MANIFEST)).hexdigest()
    except OSError:
        return None


def _claim_of(label: str, raw: bytes) -> LabelClaim | None:
    """The claim that the bytes `raw` of `<label>/manifest.json` imply, or None where they give none."""
    try:
        manifest = BundleManifest.model_validate_json(raw)
    except ValueError:
        return None
    if manifest.version != label or manifest.build_digest is None:
        return None
    return LabelClaim(
        version=label, manifest_sha256=hashlib.sha256(raw).hexdigest(), build_digest=manifest.build_digest
    )


def _computed_claim(layout: ProjectLayout, label: str, look: _Look = _LENIENT) -> LabelClaim | None:
    """The claim that the version folder `label` implies, or None where its manifest gives none."""
    try:
        raw = look.read(layout, layout.sealed_version(label) / MANIFEST)
    except OSError:
        return None
    return _claim_of(label, raw)


def write_label_claim(layout: ProjectLayout, label: str, manifest: bytes | None = None) -> Path:
    """Write the claim of the published version `label` beside its folder, by a synced temporary file linked into
    place, and return its path. `manifest` is the bytes of `<label>/manifest.json` the caller read before it wrote
    anything, so the claim names the version it judged without a read after; None reads them now. A claim already
    standing at that name stays. A manifest that gives no claim raises `LabelClaimUnavailableError`."""
    claim = _computed_claim(layout, label) if manifest is None else _claim_of(label, manifest)
    if claim is None:
        raise LabelClaimUnavailableError(
            f"{label}/manifest.json is missing, invalid, or names another version or no build digest"
        )
    path = layout.label_claim(label, claim.manifest_sha256[:12])
    with contextlib.suppress(FileExistsError):
        write_new(path, canonical_json(claim.model_dump(mode="json")))
    return path


def _read_claim(layout: ProjectLayout, path: Path, label: str, sha12: str, look: _Look) -> LabelClaim | None:
    """The claim in the file `path`, None where it is unreadable, invalid, or doesn't match its own name."""
    try:
        claim = LabelClaim.model_validate_json(look.read(layout, path))
    except (OSError, ValueError):
        return None
    return claim if claim.version == label and claim.manifest_sha256.startswith(sha12) else None


def _project_path(layout: ProjectLayout, path: Path) -> str:
    return path.relative_to(layout.root).as_posix()


def _claim_seals(layout: ProjectLayout, names: list[str], look: _Look) -> dict[str, list[_Seal]]:
    versions = layout.sealed(BundleKind.versions)
    seals: dict[str, list[_Seal]] = {}
    for name in names:
        parts = _claim_parts(layout, name)
        if parts is not None and (claim := _read_claim(layout, versions / name, *parts, look)) is not None:
            seals.setdefault(claim.version, []).append(_Seal(claim, _project_path(layout, versions / name)))
    return seals


def _seals(layout: ProjectLayout, look: _Look) -> dict[str, list[_Seal]]:
    """The seals of each label: its claim files, and the claim computed from its folder when no claim file names
    that folder's version digest."""
    names = look.names(layout.sealed(BundleKind.versions))
    seals = _claim_seals(layout, names, look)
    for name in names:
        if not _is_label(layout, name) or (computed := _computed_claim(layout, name, look)) is None:
            continue
        held = seals.setdefault(name, [])
        if all(seal.claim.manifest_sha256 != computed.manifest_sha256 for seal in held):
            claim_path = layout.label_claim(name, computed.manifest_sha256[:12])
            held.append(_Seal(computed, _project_path(layout, claim_path), from_file=False))
    return seals


def _collision(label: str, seals: list[_Seal]) -> Finding:
    ordered = sorted(seals, key=lambda seal: seal.claim.manifest_sha256)
    described = "; ".join(
        f"manifest sha256 {seal.claim.manifest_sha256}, build digest {seal.claim.build_digest}, claim {seal.path}"
        for seal in ordered
    )
    return Finding.model_validate(
        {
            "code": LABEL_COLLISION,
            "severity": Severity.error,
            "subject": label,
            "path": ordered[0].path,
            "message": f"The label {label} has {len(ordered)} different seals: {described}.",
            "action": (
                f"Delete the claim of the seal you are dropping in git, so one claim of {label} is left and "
                f"{label}/ verifies against it."
            ),
        }
    )


def _unverified(layout: ProjectLayout, label: str, seal: _Seal, look: _Look) -> Finding | None:
    """A `version.label_collision` finding for the one claim of `label`, when `<label>/manifest.json` doesn't have the
    digest the claim names; None when it does. A seal computed from the folder matches by construction."""
    if not seal.from_file:
        return None
    digest = _manifest_digest(layout, label, look)
    if digest == seal.claim.manifest_sha256:
        return None
    found = "is missing or unreadable" if digest is None else f"has the digest {digest}"
    return Finding.model_validate(
        {
            "code": LABEL_COLLISION,
            "severity": Severity.error,
            "subject": label,
            "path": seal.path,
            "message": (
                f"The label {label} is left with one claim, {seal.path}, which names the manifest sha256 "
                f"{seal.claim.manifest_sha256}, but {label}/manifest.json {found}, so {label}/ doesn't verify "
                "against it."
            ),
            "action": (
                f"Bring {label}/ to the seal that the claim names, or delete the claim of a seal you dropped "
                f"and keep the claim that {label}/ verifies against."
            ),
        }
    )


@dataclass(frozen=True)
class CollisionCheck:
    """The findings of a collision check, and each file it read, by project-relative path, with its sha256."""

    findings: list[Finding]
    reads: Reads


def _collisions(layout: ProjectLayout, look: _Look) -> list[Finding]:
    findings: list[Finding] = []
    for label, held in sorted(_seals(layout, look).items(), key=_by_number):
        finding = _collision(label, held) if len(held) > 1 else _unverified(layout, label, held[0], look)
        if finding is not None:
            findings.append(finding)
    return findings


def check_label_collisions_reading(layout: ProjectLayout) -> CollisionCheck:
    """`check_label_collisions`, with the claim files and version manifests it read (FR-051)."""
    reads: Reads = {}
    return CollisionCheck(_collisions(layout, _Look(reads=reads)), reads)


def check_label_collisions_strictly(layout: ProjectLayout) -> list[Finding]:
    """`check_label_collisions` for the seal's preflight: the listing and each read go through `strict_read`, so a
    claim file or version manifest that can't be read for another reason than its absence raises `Indeterminate`
    instead of being passed over as no seal. Nothing is written."""
    return _collisions(layout, _STRICT)


def claimed_manifest_digests(layout: ProjectLayout) -> dict[str, frozenset[str]]:
    """The version digests that the claim files name, by label: the sha256 of the raw bytes of the manifest each
    claim seals. A claim computed from a folder is no claim file and names none. Nothing is written."""
    claims = _claim_seals(layout, _names(layout.sealed(BundleKind.versions)), _LENIENT)
    return {label: frozenset(seal.claim.manifest_sha256 for seal in held) for label, held in claims.items()}


def read_claims_strictly(layout: ProjectLayout) -> list[tuple[LabelClaim, Path]]:
    """Each valid claim file of `sealed/versions/`, with its path, in name order, for the seal's recovery: the
    listing and each read go through `strict_read`, so one that fails otherwise than by absence raises
    `Indeterminate` instead of passing the claim over. A claim that doesn't parse, or doesn't match its own name,
    is no claim. Nothing is written."""
    versions = layout.sealed(BundleKind.versions)
    found: list[tuple[LabelClaim, Path]] = []
    for name in names_strict(versions):
        if (parts := _claim_parts(layout, name)) is None:
            continue
        try:
            claim = LabelClaim.model_validate_json(read_strict(versions / name, MANIFEST_CAP))
        except (Absent, ValueError):  # a ValidationError is a ValueError
            continue
        if claim.version == parts[0] and claim.manifest_sha256.startswith(parts[1]):
            found.append((claim, versions / name))
    return found


def _is_folder_strictly(path: Path) -> bool:
    """Whether `path` itself stands as a folder; False when it is confirmed gone, as one removed since its listing
    is."""
    try:
        return stat.S_ISDIR(lstat_strict(path).st_mode)
    except Absent:
        return False


def version_folders_strictly(layout: ProjectLayout) -> list[str]:
    """The labels whose version folder stands in `sealed/versions/`, in name order, for the seal's recovery: the
    listing and each look go through `strict_read`, and a folder removed between the two is passed over. Nothing is
    written."""
    versions = layout.sealed(BundleKind.versions)
    return [
        name
        for name in names_strict(versions)
        if _is_label(layout, name) and _is_folder_strictly(versions / name)
    ]


def claimed_build_digests(layout: ProjectLayout) -> frozenset[str]:
    """The build digests that a seal of some label names: each valid claim file's, and each version folder's own when no
    claim file names it (FR-060). A staged build with one of these digests is sealed already. Nothing is written."""
    return frozenset(seal.claim.build_digest for held in _seals(layout, _LENIENT).values() for seal in held)


def unclaimed_versions(layout: ProjectLayout) -> frozenset[str]:
    """The labels whose version folder stands in `sealed/versions/` and that no valid claim file names: a seal that
    published the version and stopped before its claim (FR-060). Whether a claim's digest matches its folder is
    `check_label_collisions`'s. Only reads."""
    names = _names(layout.sealed(BundleKind.versions))
    claimed = _claim_seals(layout, names, _LENIENT)
    versions = layout.sealed(BundleKind.versions)
    return frozenset(
        name
        for name in names
        if _is_label(layout, name) and name not in claimed and (versions / name).is_dir()
    )


def check_label_collisions(layout: ProjectLayout) -> list[Finding]:
    """One `version.label_collision` finding for each label with two or more different seals, in label order. It
    names each seal's manifest sha256, build digest and claim path. A label left with one claim that its folder's
    manifest digest doesn't match gives the same code, naming that claim. Nothing is written."""
    return check_label_collisions_reading(layout).findings


def _by_number(item: tuple[str, list[_Seal]]) -> int:
    return int(item[0][1:])
