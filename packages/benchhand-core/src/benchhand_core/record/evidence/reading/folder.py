# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sealed version folder, its check files and the digest of a version (see `record.evidence.reader`)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts.models.record.common_schema import Version
from pydantic import ValidationError

from benchhand_core.record import documents
from benchhand_core.record.evidence.built import (
    DigestRefusal,
    FileState,
    VersionDigest,
)
from benchhand_core.record.evidence.digest import (
    LEDGER_FILES,
    MANIFEST,
    acceptance_digest,
    acceptance_inventory,
    cited_paths,
    mismatched_citations,
)
from benchhand_core.record.evidence.ledger import entry_citations, unsealed_check_file
from benchhand_core.record.evidence.names import UNSAFE_PROBLEM
from benchhand_core.record.evidence.paths import (
    SEALED_ROOT,
    version_components,
)
from benchhand_core.record.evidence.reading.errors import (
    BuiltVersionChangedError,
    BuiltVersionError,
    BuiltVersionManifestError,
    BuiltVersionRefusedError,
    _Manifest,
    _manifest,
)
from benchhand_core.record.evidence.reading.files import (
    MISSING,
    UNSAFE_SOURCE,
    _file_state,
    _sources,
    version_root,
)
from benchhand_core.record.evidence.reading.packets import _collect, _Collection, carried_checks
from benchhand_core.record.evidence.reading.snapshot import PROTOTYPE_SEALED, _prototype_gaps
from benchhand_core.record.evidence.source import (
    TEXT_CAPPED,
    UNLISTED,
    FileReader,
    FileSource,
    FixedFiles,
    WorkingTree,
)
from benchhand_core.record.evidence.version_folder import (
    VerifiedFolder,
    VersionFolderMismatchError,
    refuse_links,
    verified_snapshot,
)
from benchhand_core.record.evidence.view import RecordView, view
from benchhand_core.record.model import Record, as_json
from benchhand_core.record.rules.assembly import refuse_too_large
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.legacy import (
    LegacyPathRefusedError,
    legacy_tree,
)


@dataclass(frozen=True)
class SealedFolder:
    """Built `version`'s folder as `sealed_folder` re-hashed it once: the sealed root that holds it
    (`version_root`), its manifest, and its record snapshot as the bytes that were hashed, which each read of the
    snapshot parses (ADR-0026, amendment of 2026-12-16), and the sha256 of each listed file that matched, which
    the acceptance inventory takes. A caller that reads the version more than once in one call passes it on, so the
    folder is hashed once."""

    version: str
    manifest: _Manifest
    snapshot: FixedFiles
    hashes: Mapping[str, str]
    root: str = SEALED_ROOT


def confirm_version_folder(
    source: FileSource, folder: str, data: Mapping[str, Any], manifest_sha256: str
) -> VerifiedFolder:
    """`verified_snapshot` of the version folder `folder`; BuiltVersionChangedError when it doesn't match the
    manifest whose bytes hash to `manifest_sha256`."""
    try:
        return verified_snapshot(source, folder, data)
    except VersionFolderMismatchError as found:
        raise BuiltVersionChangedError(found.path, str(found), manifest_sha256) from None


def refuse_linked_version(source: FileSource, folder: str) -> None:
    """Refuse a link on the version folder `folder`'s path, from the project root down to the folder and its
    manifest.json (`version_components`), before either is probed or read (ADR-0026, amendment of 2026-12-16): a
    linked `.benchhand`, `sealed` or `versions` leads elsewhere as surely as a linked version folder.
    BuiltVersionChangedError with no manifest digest, since the manifest isn't read."""
    root, _, version = folder.rpartition("/versions/")
    try:
        refuse_links(source, (*version_components(root, version), f"{folder}/{MANIFEST}"))
    except VersionFolderMismatchError as found:
        raise BuiltVersionChangedError(found.path, str(found), None) from None


def is_version_label(version: str) -> bool:
    """Whether `version` is a version label (record/common `version`), which a path may be built from."""
    try:
        Version.model_validate(version)
    except ValidationError:
        return False
    return True


def sealed_folder(tree: FileSource, version: str) -> SealedFolder:
    """The manifest.json of built `version`, read once from the sealed root that holds it (`version_root`), with the
    version folder re-hashed against it (`verified_snapshot`). BuiltVersionError when `version` is no version label,
    checked before any path is built from it, or when it is not built; BuiltVersionManifestError when its manifest is
    there but does not read or breaks its contract; BuiltVersionRefusedError when the walk refuses its path;
    BuiltVersionChangedError when the folder or its manifest
    is a link (`refuse_linked_version`, before the manifest is probed) or the folder doesn't match it."""
    if not is_version_label(version):
        raise BuiltVersionError(f"{SEALED_ROOT}/versions", f"{version!r} is not a version label")
    root = version_root(tree, version)
    rel = f"{root}/versions/{version}"
    where = f"{rel}/{MANIFEST}"
    try:
        refuse_linked_version(tree, rel)
        if tree.kind(where) != "file":
            raise BuiltVersionError(where, f"{version} is not a built version")
        manifest, problem = _manifest(tree, rel)
    except LegacyPathRefusedError as refused:
        raise BuiltVersionRefusedError(where, refused) from None
    except OSError as error:
        raise BuiltVersionManifestError(
            where, f"{version}: cannot read {MANIFEST}: {error}; build it again"
        ) from None
    if manifest is None:
        raise BuiltVersionManifestError(where, f"{version}: {problem}; build a new version")
    verified = confirm_version_folder(tree, rel, manifest.data, manifest.sha256)
    return SealedFolder(version, manifest, verified.snapshot, verified.hashes, root)


type VersionRef = str | SealedFolder


"""A built version by its label, or as the folder another read of the same call already checked (`sealed_folder`),
so a call that reads one version more than once hashes its folder once."""


def label_of(version: VersionRef) -> str:
    """The label of `version`."""
    return version.version if isinstance(version, SealedFolder) else version


def checked_folder(source: FileSource, version: VersionRef) -> SealedFolder:
    """The checked folder of `version`: as passed, or re-hashed now (`sealed_folder`)."""
    return version if isinstance(version, SealedFolder) else sealed_folder(source, version)


def _uncapped(path: str) -> bool:
    return PurePosixPath(path).name not in TEXT_CAPPED


# Why a file the reader would hash from disk is refused: it lies in the built version's checks folder, but no bound
# check bundle's manifest holds it (`ledger.unsealed_check_file`)
UNSEALED_CHECK_FILE = "is in a check bundle, but no verified check manifest holds it"


def sealed_check_files(collected: _Collection) -> frozenset[str]:
    """The manifest.json of each check bundle collection bound to the build, and each file that manifest lists
    whose bytes matched (`_unsealed_member`): the files of the built version's checks folder a seal holds."""
    read = {**collected.members, **collected.manifests}
    return frozenset(
        path
        for bundle in collected.bound
        for path, state in read.items()
        if path.startswith(f"{bundle}/") and state.sha256 is not None
    )


def _unread_state(
    source: FileSource, path: str, version: str, sealed: frozenset[str], *, from_legacy: bool
) -> FileState:
    """`_file_state` of a cited file no earlier read hashed, refused (UNSEALED_CHECK_FILE) when it lies in the
    built `version`'s checks folder where it is read but no sealed check manifest holds it. A missing one stays
    missing, so a refusal names it."""
    state = _file_state(source, path)
    at = documents.legacy(path) if from_legacy else path
    if state.problem != MISSING and unsealed_check_file(at, version, sealed):
        return FileState(problem=UNSEALED_CHECK_FILE)
    return state


def _acceptance_files(  # noqa: PLR0913 - the reading's own facts, each but the first three keyword-only
    source: FileSource,
    record: RecordView,
    collected: _Collection,
    *,
    strict: bool = False,
    sealed: SealedFolder,
    from_legacy: bool = False,
) -> dict[str, FileState]:
    """The state of every file the acceptance inventory and the ledger entries cite, beside the ledger files
    that exist and every file below the sources directory (`strict` as _sources). A bundle manifest packet
    collection read, or a file it hashed against one, is taken from that read, not opened again (FR-039), and so
    is a file of the version folder the seal check hashed (`sealed.hashes`), unless its name is read through the
    text cap. Any other file of the built version's checks folder is refused (`_unread_state`): no seal holds it."""
    sources, unsafe, unlisted = _sources(source, strict=strict)
    wanted = cited_paths(record, collected.bound) | set(LEDGER_FILES) | set(sources)
    hashed = {path: FileState(sha256=sha) for path, sha in sealed.hashes.items() if _uncapped(path)}
    read = {**hashed, **collected.members, **collected.manifests}
    held = sealed_check_files(collected)
    files = {
        path: read[path]
        if path in read
        else _unread_state(source, path, sealed.version, held, from_legacy=from_legacy)
        for path in sorted(wanted)
    }
    if unsafe:
        files[UNSAFE_SOURCE] = FileState(problem=UNSAFE_PROBLEM)
    files.update({folder: FileState(problem=UNLISTED) for folder in unlisted})
    return {
        path: state
        for path, state in files.items()
        if path not in LEDGER_FILES or state.problem != MISSING  # a ledger file that is absent is not cited
    }


def _checks_refused(tree: FileReader, root: str, version: str) -> bool:
    """Whether <root>/checks or <root>/checks/<V> exists as no directory, or its path is refused: it would read as
    holding no packets."""
    try:
        for rel in (f"{root}/checks", f"{root}/checks/{version}"):
            kind = tree.kind(rel)
            if kind != "folder":
                return kind is not None
    except LegacyPathRefusedError:
        return True
    return False


def _version_digest(
    source: FileSource, record: RecordView, version: VersionRef, *, from_legacy: bool = False
) -> VersionDigest:
    """Fails closed wherever the assessment's reading drops or skips an input: a check bundle collection refuses,
    a checks folder that is no directory, an unreadable sources folder (OSError) and an inventory path that does
    not read. A missing cited file is named in the refusal, a check file the ledger cites included: a refused
    check bundle doesn't stop the other citations being read. Each file is read once; packet collection re-hashes a
    check bundle's listed files, and `sealed_folder` the version folder, unless the caller passed it checked."""
    checked = checked_folder(source, version)
    manifest, version, root = checked.manifest, checked.version, checked.root
    if gaps := _prototype_gaps(checked.snapshot, f"{root}/versions/{version}/record", manifest.data):
        sealed = any(gap.code == PROTOTYPE_SEALED for gap in gaps)
        return VersionDigest(refusal=DigestRefusal.PROTOTYPE_SEALED if sealed else DigestRefusal.UNFORMED)
    if _checks_refused(source, root, version):
        return VersionDigest(refusal=DigestRefusal.UNSEALED)
    collected = _collect(source, root, version, manifest.sha256, carried_checks(root, manifest.data))
    files = _acceptance_files(source, record, collected, strict=True, sealed=checked, from_legacy=from_legacy)
    found, _ = acceptance_inventory(record, collected.bound, files, label=version, from_legacy=from_legacy)
    place = documents.legacy if from_legacy else str
    missing = tuple(sorted(place(path) for path, state in files.items() if state.problem == MISSING))
    if collected.refusals:
        refusals = collected.refusals
        refused = DigestRefusal.MALFORMED if DigestRefusal.MALFORMED in refusals else DigestRefusal.UNSEALED
        return VersionDigest(refusal=refused, missing=missing)
    if found is None:
        return VersionDigest(refusal=_unformed(record, files), missing=missing)
    return VersionDigest(digest=acceptance_digest(found))


def _unformed(record: RecordView, files: Mapping[str, FileState]) -> DigestRefusal:
    """Why no inventory formed, once every check bundle was collected: a cited check file no seal holds
    (UNSEALED), a bundle manifest cited by another sha256 (MISMATCHED), or a file that does not read (UNFORMED)."""
    if any(state.problem == UNSEALED_CHECK_FILE for state in files.values()):
        return DigestRefusal.UNSEALED
    return DigestRefusal.MISMATCHED if mismatched_citations(record, files) else DigestRefusal.UNFORMED


@contextmanager
def _working_tree(root: Path, *, legacy_record: bool, from_legacy: bool = False) -> Iterator[WorkingTree]:
    """The working tree at `root`, whose sealed history under hw/ is read only with `legacy_record`: with it off,
    nothing under hw/ is opened. With `from_legacy`, the record's own files are read at their place under hw/
    too."""
    with legacy_tree(ProjectLayout(root, legacy_record=legacy_record)) as tree:
        yield WorkingTree(root, tree, from_legacy=from_legacy)


def version_digest(
    root: Path, record: Record, version: VersionRef, *, legacy_record: bool = False, from_legacy: bool = False
) -> VersionDigest:
    """`version_digest_from` the working tree at `root`. The sealed history under hw/ is read only with
    `legacy_record`. With `from_legacy`, the record is the prototype's under hw/ with no design/: its files are
    read there and the inventory names them there, so its frozen anchor is the prototype's digest.
    BuiltVersionError as read_built_version."""
    refuse_too_large(as_json(record.assembly))
    try:
        with _working_tree(root, legacy_record=legacy_record, from_legacy=from_legacy) as files:
            return _version_digest(files, view(record), version, from_legacy=from_legacy)
    except OSError:
        return VersionDigest(refusal=DigestRefusal.UNFORMED)
    except (ValueError, RecursionError):
        return VersionDigest(refusal=DigestRefusal.MALFORMED)


def version_digest_from(source: FileSource, record: Record, version: str) -> VersionDigest:
    """The acceptance digest (evidence_sha256) of built `version` for `record`, the current record of the project
    `source` holds: the inventory and digest `assess` forms, read with no git (FR-013). The ledger path refusals
    that git decides stay the assessment's. No digest is formed when packet collection refuses a check bundle,
    when the inventory cannot be formed, or when a file does not read, does not parse or is nested too deep
    (FR-026): the refusal says which, and no partial digest is formed. Only `source` is read.
    BuiltVersionError as read_built_version; AssemblyTooLargeError, before anything is read, past the size budget
    (FR-055)."""
    refuse_too_large(as_json(record.assembly))
    try:
        return _version_digest(source, view(record), version)
    except OSError:
        return VersionDigest(refusal=DigestRefusal.UNFORMED)
    except (ValueError, RecursionError):
        return VersionDigest(refusal=DigestRefusal.MALFORMED)


def _unstored_citations(source: FileSource, record: RecordView) -> dict[str, str]:
    """Why each path a ledger entry cites (`ledger.entry_citations`) that goes through a link or is named by another
    spelling than its own does (`FileSource.unstored`)."""
    cited = {path for entry in record.evidence for paths in entry_citations(entry) for path in paths}
    return {path: why for path in sorted(cited) if (why := source.unstored(path)) is not None}
