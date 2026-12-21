# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Read what the evidence rules need about a built version, from <sealed root>/versions/<V>/ and <sealed root>/checks/<V>/.

This is the only module of the evidence service with I/O, and it only reads. It ports the prototype's
evidence.py `build_assessment` (skills/cad-record/scripts/evidence.py at release.toml reference_commit
412b5d9, lines 1686-1715), `collect_packets` (1207-1228), `_bundle_problems` (1185-1204) and `built_version`
(layout.py 942-957). It reads each manifest and cited file once, through the fixed read cap. Before a check
bundle's packet counts, it re-hashes the result.json bytes it parsed, and streams every other file the bundle manifest
lists but a binary the clone lacks, against that manifest, and refuses a mismatch as packet.invalid (ADR-0026,
amendment of 2026-12-16). A check bundle is credited only when the version manifest's `carried` list names it, the
list the host's seal wrote when it carried the check (audit G2, bhn-nshgn): a bundle sealed by hand, or one under
the prototype's hw/, whose manifests list no carried check, is refused as packet.invalid. The list is the authority,
and one rule decides each bundle it names: it is credited only when it is read, its manifest binds it to this build
and names its path, kind, version and, when it records one, its check, its files re-hash, and its result.json
parses and validates as a packet. Any other outcome, an error included, makes it stale, never absent, whatever
finding explains it. A version manifest that is there but doesn't read or breaks its contract, such as a malformed
`carried` list, is no absent version either (`BuiltVersionManifestError`).
`sealed_folder` re-hashes the version folder against its manifest (`version_folder.verified_snapshot`), and the
record snapshot is parsed from the bytes it hashed. A folder that doesn't match refuses the version as changed
(`BuiltVersionChangedError`), which no consumer reads as not built (audit G3).
`version.verify` also checks every check bundle's unlisted files and links. The manifest digest an approval
binds (#205) and the acceptance digest stay separate. Phase 2's snapshot, seal and verify service owns version
directories; it can replace this reader without touching the rules.

A version is sealed under `.benchhand/sealed/` (FR-012) and read as any file of the project, or lies in the
prototype's history under hw/, where it was left: that is read only with `legacy_record`, the record-migration
flag the edge decided (spec 003, FR-002, FR-005, research R13). With it off, no file under hw/ is opened and a
version that lies there reads as not built. Every read under hw/ goes through `storage.legacy`, which
resolves it with `inside` under hw/, so a link in the prototype tree whose target leaves hw/ is refused with
`storage.path_refused`, and one whose target stays inside is read there. A file under design/
is read through `inside`, except for a record read `from_legacy`, the prototype's under hw/ with no design/: each
design/ path is then read at its place under hw/ through the same legacy tree, and only with `legacy_record`.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.flow.activation_schema import CheckId
from benchhand_contracts.models.record.common_schema import Version
from pydantic import ValidationError

from benchhand_core.flow.expected import storage_subject
from benchhand_core.record import contracts, documents
from benchhand_core.record.errors import (
    RECORD_VERSION,
    SOURCE_VERSIONS,
    RecordError,
    RecordMissingError,
    RecordReadError,
    RecordTooLargeError,
    described,
)
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.built import (
    FULL_CHECK_BUNDLE,
    BuiltVersion,
    BundleKind,
    ChangedSinceBuild,
    DigestRefusal,
    FileState,
    NotComputed,
    Packet,
    StaleBundle,
    VersionDigest,
)
from benchhand_core.record.evidence.digest import (
    LEDGER_FILES,
    MANIFEST,
    SOURCES_DIR,
    acceptance_digest,
    acceptance_inventory,
    cited_paths,
    mismatched_citations,
)
from benchhand_core.record.evidence.guideline_files import (
    Layer,
    ShippedGuidelines,
    holds_shipped_copies,
    load_shipped,
)
from benchhand_core.record.evidence.guideline_files import discover as discover_guidelines
from benchhand_core.record.evidence.guidelines import GuidelineCatalog, with_guideline_digests
from benchhand_core.record.evidence.ledger import entry_citations, unsealed_check_file
from benchhand_core.record.evidence.names import UNSAFE_PROBLEM, safe_name
from benchhand_core.record.evidence.paths import (
    LEGACY_ROOT,
    SEALED_ROOT,
    SEALED_ROOTS,
    PathQuery,
    ProbedEntry,
    claim_version_root,
    disposition_queries,
    entry_queries,
    version_components,
)
from benchhand_core.record.evidence.source import (
    TEXT_CAPPED,
    UNLISTED,
    FileReader,
    FileSource,
    FixedFiles,
    SealedNotReadError,
    WorkingTree,
)
from benchhand_core.record.evidence.version_folder import (
    VerifiedFolder,
    VersionFolderMismatchError,
    refuse_links,
    verified_snapshot,
)
from benchhand_core.record.evidence.view import RecordView, view
from benchhand_core.record.finding import Finding
from benchhand_core.record.formats import MAX_TEXT_BYTES, FormatError, parse_yaml
from benchhand_core.record.model import MANUFACTURING_MODELS, Record, as_json
from benchhand_core.record.rules.assembly import TOO_LARGE, inventory, refuse_too_large, too_large
from benchhand_core.record.store import byte_limit, check_version, decoded_text, document_from_text
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
)
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.legacy import (
    PATH_REFUSED,
    EntryKind,
    LegacyPathRefusedError,
    LegacyTree,
    legacy_tree,
)
from benchhand_core.storage.verify import FILE_CHANGED

SNAPSHOT_MANUFACTURING = ("capabilities", "materials", "selection")


class BuiltVersionError(RecordError):
    """The version is not built, or its manifest does not read: build it again."""

    code = "evidence.version_unbuilt"


class BuiltVersionRefusedError(BuiltVersionError):
    """A path of the version's manifest under hw/ that is refused, one that resolves outside hw/ or anything but a
    regular file or folder: the version is not read (FR-063)."""

    code = PATH_REFUSED

    def __init__(self, where: str, refused: LegacyPathRefusedError) -> None:
        finding = refused.finding
        super().__init__(finding.path or where, finding.message)


class BuiltVersionChangedError(BuiltVersionError):
    """A built version whose folder doesn't match its manifest: a listed file is missing (a binary the clone lacks
    aside), doesn't read or differs, or a file stands in the record snapshot that the manifest doesn't list. Nothing
    of the version is read, and it is never read as not built: each of its check bundles is stale (ADR-0026,
    amendment of 2026-12-16). `manifest_sha256` is None when the folder or its manifest is a link, so the manifest
    was never read."""

    code = FILE_CHANGED

    def __init__(self, where: str, message: str, manifest_sha256: str | None) -> None:
        super().__init__(where, message)
        self.manifest_sha256 = manifest_sha256


class BuiltVersionManifestError(BuiltVersionError):
    """A built version whose manifest.json is there but does not read or breaks its contract, a malformed `carried`
    list included. Nothing of the version is read, and it is never read as not built: the version exists, so each
    of its check bundles is stale and an approval on it stays void (review delta1 of bhn-nshgn, P1)."""


class SnapshotUpgradeError(RecordReadError):
    """A snapshot that is not read as the current record version: the prototype's (`PROTOTYPE_SEALED`), which is no
    longer upgraded in memory (owner, 2026-12-21). Its read failure (`read`), then the finding that names the gap
    (`gaps`), at its pointer in the document. `upgrade_gaps` names the gap, or the typed read failure when there
    is no finding for it."""

    def __init__(
        self, path: str, message: str, gaps: tuple[Finding, ...], read: tuple[Finding, ...] = ()
    ) -> None:
        super().__init__(path, message)
        self.gaps = tuple(gap.model_copy(update={"path": path}) for gap in gaps)
        self.read = read or tuple(super().findings())

    @property
    def upgrade_gaps(self) -> tuple[Finding, ...]:
        return self.gaps or self.read

    def findings(self) -> list[Finding]:
        return [*self.read, *self.gaps]


def _path_refusal(refused: LegacyPathRefusedError, where: str) -> Finding:
    """The `storage.path_refused` finding of `refused`, naming `where` when the refusal named no path."""
    finding = refused.finding
    return finding if finding.path else finding.model_copy(update={"path": where})


@dataclass(frozen=True)
class _Manifest:
    """A manifest.json read once: its parsed data and the sha256 of the bytes it was parsed from."""

    data: dict[str, Any]
    sha256: str


# The state of a bundle manifest that packet collection read but could not parse or check against its contract.
UNREAD_MANIFEST = "does not read as a bundle manifest"
# `_manifest`'s problem for a manifest.json that was there at the kind probe and gone at the read.
_MANIFEST_GONE = f"cannot read {MANIFEST}: it disappeared"


def _manifest(tree: FileReader, directory: str) -> tuple[_Manifest | None, str | None]:
    """The manifest.json of the sealed project directory `directory`, checked against record/bundle-manifest, or
    why it is none. It is read once; the files it lists are checked by the caller. A refused path raises its
    LegacyPathRefusedError."""
    try:
        raw = tree.read(f"{directory}/{MANIFEST}", MAX_TEXT_BYTES)
        data = json.loads(raw.decode("utf-8"))
    except LegacyPathRefusedError:
        raise
    except FileNotFoundError:
        return None, _MANIFEST_GONE
    except (OSError, ValueError) as error:
        return None, f"cannot read {MANIFEST}: {error}"
    found = contracts.violations("bundle-manifest", data)
    if found:
        return None, f"{MANIFEST} breaks its contract at {found[0].pointer or '/'}: {described(found[0])}"
    return _Manifest(data, hashlib.sha256(raw).hexdigest()), None


def _refusal_recorded(
    tree: FileReader, bundle: str, read: dict[str, FileState]
) -> tuple[_Manifest | None, str | None]:
    """`_manifest`, with a refused read recorded in `read` before the refusal propagates, so the inventory and
    the ledger never read that manifest again and credit what collection refused (FR-039)."""
    try:
        return _manifest(tree, bundle)
    except LegacyPathRefusedError:
        read[f"{bundle}/{MANIFEST}"] = FileState(problem=UNREAD_MANIFEST)
        raise


def _staged(tree: FileReader, bundle: str) -> str | None:
    """Why the check bundle folder `bundle` is no sealed bundle, as the host's own write path leaves one: it holds no
    manifest.json, a check whose result is staged or still being written (lead 007-Q1). None when it holds one, which
    seals it. A manifest deleted from a bundle the version's `carried` list names reads the same here; the caller
    makes that bundle stale (`_collect_bundle`). A refused path raises its LegacyPathRefusedError."""
    if tree.kind(f"{bundle}/{MANIFEST}") is not None:
        return None
    return (
        "it has no result.json" if tree.kind(f"{bundle}/result.json") != "file" else f"it has no {MANIFEST}"
    )


def _bound(  # noqa: PLR0913 - the bundle, its binding and the read record, each its own argument
    tree: FileReader,
    bundle: str,
    version: str,
    version_sha: str,
    read: dict[str, FileState],
    carried: bool,
) -> tuple[_Manifest | None, str | None]:
    """A sealed check bundle's manifest, or why the bundle's sealed content can't be confirmed: its manifest does
    not read, it is bound to another build (evidence.py:1185-1204) or, for a bundle the version lists as `carried`,
    it isn't the bundle the list names (`_misplaced`). The manifest read is recorded in `read`, its sha256 or that
    it does not read, for the inventory and the ledger citations to use (FR-039)."""
    manifest, problem = _refusal_recorded(tree, bundle, read)
    if manifest is not None:
        read[f"{bundle}/{MANIFEST}"] = FileState(sha256=manifest.sha256)
    elif problem == _MANIFEST_GONE:  # named as missing by the anchor (FR-046), not as unread
        read[f"{bundle}/{MANIFEST}"] = FileState(problem=MISSING)
    else:
        read[f"{bundle}/{MANIFEST}"] = FileState(problem=UNREAD_MANIFEST)
    if manifest is not None and manifest.data.get("version_manifest_sha256") != version_sha:
        return None, f"stale: it is bound to another build of {version}"
    if (
        manifest is not None
        and carried
        and (misplaced := _misplaced(manifest.data, bundle, version)) is not None
    ):
        return None, misplaced
    return manifest, problem


def _misplaced(data: Mapping[str, Any], bundle: str, version: str) -> str | None:
    """Why the manifest `data` of the carried check bundle `bundle` isn't the bundle the version's `carried` list
    names: the seal writes each carried bundle's own project-relative path, its kind and its version into its
    manifest, so a bundle copied or moved to the folder of another carried check, every byte of which still
    re-hashes, records another path (audit G2, bhn-nshgn; `storage.verify` refuses a moved bundle the same way). A
    `check` the manifest records is the check id its run ran as (`flow.expected`), so one whose storage subject
    (`expected.storage_subject`: its id, or the folder its pin names, such as `process` for `form_check.due`) isn't
    the carried subject names another check (review delta1 of bhn-nshgn, P1); an absent one leaves the subject the
    identity. None when all of them are the list's."""
    expected = {"path": bundle, "kind": "checks", "version": version}
    wrong = [key for key, value in expected.items() if data.get(key) != value]
    subject = bundle.rsplit("/", 1)[-1]
    check = data.get("check", subject)
    if not isinstance(check, str) or subject not in {check, storage_subject(check)}:
        wrong.append("check")
    if not wrong:
        return None
    return f"stale: its {MANIFEST} records another {' and '.join(wrong)} than the carried check it stands for"


def _result_bytes(tree: FileReader, bundle: str) -> tuple[bytes | None, str | None]:
    """The bytes of a sealed check bundle's result.json, read once through the text cap, or why it does not read
    (an OSError, a file past the text cap included). A refused path raises its LegacyPathRefusedError."""
    try:
        return tree.read(f"{bundle}/result.json", MAX_TEXT_BYTES), None
    except LegacyPathRefusedError:
        raise
    except OSError as error:
        return None, f"cannot read result.json: {error}"


def _unsealed_member(
    source: FileSource, bundle: str, manifest: _Manifest, result: bytes, hashed: dict[str, FileState]
) -> str | None:
    """Why a check bundle's files do not match its manifest, or None when they do (evidence.py:1185-1204): the
    result.json bytes read for the packet must be the ones `files` lists, and every other listed file must be there
    with its listed sha256, streamed whatever its size, and no link or other spelling (`_unsealed_spelling`, checked
    first), but a binary (`binaries`) the clone lacks, which no gate reads. Each hash is recorded in `hashed`, so the
    inventory and the ledger citations hash no listed file again (FR-039). A listed file that does not read raises
    its OSError; a refused path its LegacyPathRefusedError."""
    files: dict[str, str] = manifest.data["files"]
    hashed[f"{bundle}/result.json"] = FileState(sha256=hashlib.sha256(result).hexdigest())
    if "result.json" not in files:
        return f"stale: result.json is not listed in {MANIFEST}"
    if hashed[f"{bundle}/result.json"].sha256 != files["result.json"]:
        return "stale: result.json changed after it was sealed"
    binaries = set(manifest.data.get("binaries") or ())
    for key, sha256 in sorted(files.items()):
        if key == "result.json":
            continue
        if (linked := _unsealed_spelling(source, [f"{bundle}/{key}"])) is not None:
            return linked  # before the absent-binary exemption: a dangling link is no absent file
        try:
            actual = source.sha256(f"{bundle}/{key}")
        except (FileNotFoundError, NotADirectoryError):
            if key in binaries:
                continue
            return f"stale: {key} is listed but missing"
        hashed[f"{bundle}/{key}"] = FileState(sha256=actual)
        if actual != sha256:
            return f"stale: {key} changed after it was sealed"
    return None


def _unsealed_spelling(source: FileSource, paths: list[str]) -> str | None:
    """Why a sealed check bundle is stale, as sealing writes only regular files by their own names: the first of
    `paths` that goes through a link or is named by another spelling (`FileSource.unstored`), or None."""
    return next(
        (f"stale: {path} {why}" for path in paths if (why := source.unstored(path)) is not None), None
    )


def _parsed_packet(raw: bytes) -> tuple[Any, str | None]:
    """The parsed result.json of a bound, sealed check bundle, or why it is not collected: it is no required-check
    packet (no `expected` and `outcomes`; evidence.py:1185-1196). Only a collected packet enters the acceptance
    inventory, whatever its contract check says. ValueError when it does not parse."""
    data = json.loads(raw.decode("utf-8"))
    if not (isinstance(data, dict) and "expected" in data and "outcomes" in data):
        return None, "result.json is not a required-check packet: it has no expected and outcomes"
    return data, None


def _checked_packet(bundle: str, data: Any) -> tuple[Any, Finding | None]:
    """The packet as it is, and why it cannot be counted: it is the prototype's, at a record_version this release
    no longer upgrades in memory (packet.unupgradable, owner 2026-12-21), or it breaks the
    manufacturing-check-result contract (packet.invalid)."""
    version = data.get("record_version") if isinstance(data, dict) else None
    if not isinstance(version, bool) and version in SOURCE_VERSIONS:
        shown = (
            f"result.json is record_version {version}, the prototype's, which is no longer upgraded in memory"
        )
        return data, _packet_invalid(bundle, shown, "packet.unupgradable")
    found = contracts.violations("manufacturing-check-result", data)
    if not found:
        return data, None
    problem = (
        f"result.json breaks manufacturing-check-result at {found[0].pointer or '/'}: {described(found[0])}"
    )
    return data, _packet_invalid(bundle, problem)


def _packet_invalid(bundle: str, message: str, code: str = "packet.invalid") -> Finding:
    data = {"code": code, "severity": "error", "path": f"{bundle}/result.json"}
    return Finding.model_validate({**data, "message": f"{bundle}: {message}"})


def _bundle_folders(tree: FileReader, checks: str) -> tuple[list[str], str | None]:
    """The entry names below the project folder `checks`, or why it is refused and nothing below it is read. A
    refused path raises its LegacyPathRefusedError."""
    kind = tree.kind(checks)
    if kind is None:
        return [], None  # an absent checks folder holds no packets
    if kind != "folder":
        return [], "is not a folder"
    try:
        return tree.names(checks), None
    except LegacyPathRefusedError:
        raise
    except FileNotFoundError:
        return [], None
    except OSError as error:
        return [], f"cannot be listed: {error}"


@dataclass
class _Collection:
    carried: frozenset[str] = frozenset()  # the subjects of the check bundles the version lists as carried
    packets: list[Packet] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    bound: list[str] = field(default_factory=list)
    refusals: list[DigestRefusal] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)
    manifests: dict[str, FileState] = field(default_factory=dict)  # each bundle manifest collection read
    # each file a bound bundle's manifest lists that collection hashed, result.json included
    members: dict[str, FileState] = field(default_factory=dict)
    # each check bundle whose sealed content can't be confirmed: refused, and never read as having no packet
    stale: list[StaleBundle] = field(default_factory=list)

    def refuse(self, finding: Finding, kind: DigestRefusal, unread: str | None = None) -> None:
        self.findings.append(finding)
        self.refusals.append(kind)
        self.unread += [unread] if unread is not None else []

    def is_carried(self, bundle: str) -> bool:
        return bundle.rsplit("/", 1)[-1] in self.carried

    def credited(self, bundle: str) -> bool:
        return any(packet.bundle == bundle for packet in self.packets)

    def refuse_stale(self, bundle: str, problem: str, kind: DigestRefusal, unread: str | None = None) -> None:
        self.stale.append(StaleBundle(bundle, _bundle_kind(bundle)))
        self.refuse(_packet_invalid(bundle, problem), kind, unread)

    def stale_if_carried(self, bundle: str) -> None:
        """Make `bundle` stale, once, when the version lists it as carried: one that can't be inspected is never
        read as absent."""
        if self.is_carried(bundle) and all(stale.path != bundle for stale in self.stale):
            self.stale.append(StaleBundle(bundle, _bundle_kind(bundle)))

    def refuse_unsealed(self, bundle: str, problem: str) -> None:
        """Refuse `bundle`, which holds no sealed bundle: stale when the version lists it as carried, as the seal
        sealed every bundle it carried (audit G2, bhn-nshgn), else a staged or hand-written check."""
        result = f"{bundle}/result.json"
        if self.is_carried(bundle):
            self.refuse_stale(bundle, f"stale: {CARRIED_GONE}, but {problem}", DigestRefusal.UNSEALED, result)
        else:
            self.refuse(_packet_invalid(bundle, problem), DigestRefusal.UNSEALED, result)


def carried_checks(root: str, manifest: Mapping[str, Any]) -> frozenset[str]:
    """The subjects of the check bundles the version manifest `manifest`, read from the sealed root `root`, lists
    as carried: the only check bundles a gate or the evidence credits (audit G2). Empty under the prototype's hw/,
    whose versions no host seal wrote, and for a manifest with no list."""
    if root != SEALED_ROOT:
        return frozenset()
    listed = manifest.get("carried") or ()
    return frozenset(item["subject"] for item in listed if item["kind"] == "checks")


# Why a sealed check bundle under checks/<V>/ earns no credit: no seal carried it into the version.
NOT_CARRIED = "the version's manifest doesn't list it as carried, so no seal carried it"
# The start of why a check bundle the version lists as carried is stale, followed by what is missing.
CARRIED_GONE = "the version's manifest lists it as carried"


def _bundle_kind(bundle: str) -> BundleKind:
    """What `bundle` is by its folder name: the full check, a fast check named by a check id, or a partial one."""
    name = bundle.rsplit("/", 1)[-1]
    if name == FULL_CHECK_BUNDLE:
        return BundleKind.full
    try:
        CheckId(name)
    except ValidationError:
        return BundleKind.partial
    return BundleKind.fast


def _collect_bundle(
    source: FileSource, bundle: str, version: str, version_sha: str, found: _Collection
) -> None:
    """Collect the bundle folder `bundle`. Below a folder holding a manifest.json, a path refused or a file that does
    not read makes the bundle stale before its refusal propagates. A bundle the version lists as carried that is
    gone, no folder or holds no manifest.json is stale too (`_Collection.refuse_unsealed`)."""
    kind = source.kind(bundle)
    if kind != "folder":
        found.refuse_unsealed(bundle, "it is gone" if kind is None else "it has no result.json")
        return
    try:
        staged = _staged(source, bundle)
    except OSError:  # a manifest.json whose path is refused or can't be inspected is present, not absent
        found.stale.append(StaleBundle(bundle, _bundle_kind(bundle)))
        raise
    if staged is not None:
        found.refuse_unsealed(bundle, staged)
        return
    try:
        _collect_sealed(source, bundle, version, version_sha, found)
    except OSError:  # LegacyPathRefusedError included
        found.stale.append(StaleBundle(bundle, _bundle_kind(bundle)))
        raise


def _collect_sealed(
    source: FileSource, bundle: str, version: str, version_sha: str, found: _Collection
) -> None:
    """Collect the sealed bundle `bundle`, one holding a manifest.json: stale unless its manifest reads, binds it to
    this build and every file it lists matches, nothing in it is a link or named by another spelling, and its
    result.json parses. A bundle whose content is confirmed but that the version doesn't list as `carried` is
    refused, never credited (audit G2)."""
    result = f"{bundle}/result.json"
    manifest, problem = _bound(
        source, bundle, version, version_sha, found.manifests, found.is_carried(bundle)
    )
    if manifest is None:
        found.refuse_stale(bundle, str(problem), DigestRefusal.UNSEALED, result)
        return
    if source.kind(result) is None:
        found.refuse_stale(bundle, "it has no result.json", DigestRefusal.UNSEALED, result)
        return
    raw, problem = _result_bytes(source, bundle)
    if raw is None:
        found.refuse_stale(bundle, str(problem), DigestRefusal.MALFORMED, result)
        return
    problem = _unsealed_spelling(source, [bundle, f"{bundle}/{MANIFEST}", result]) or _unsealed_member(
        source, bundle, manifest, raw, found.members
    )
    if problem is not None:
        found.refuse_stale(bundle, problem, DigestRefusal.UNSEALED, result)
        return
    try:
        data, problem = _parsed_packet(raw)
    except ValueError as error:
        found.refuse_stale(bundle, f"stale: cannot read result.json: {error}", DigestRefusal.MALFORMED)
        return
    if not found.is_carried(bundle):
        found.refuse(_packet_invalid(bundle, NOT_CARRIED), DigestRefusal.UNSEALED, result)
        return
    if problem is not None:
        found.refuse(_packet_invalid(bundle, problem), DigestRefusal.MALFORMED)
        return
    found.bound.append(bundle)
    data, refusal = _checked_packet(bundle, data)
    if refusal is not None:
        found.refuse(refusal, DigestRefusal.MALFORMED)
        return
    found.packets.append(Packet(bundle, manifest.sha256, data))


def _collect(
    source: FileSource, root: str, version: str, version_sha: str, carried: frozenset[str]
) -> _Collection:
    """collect_packets, with one typed refusal per packet finding: UNSEALED for a checks folder that is refused,
    a bundle with no result.json or manifest, a manifest that does not read, a bundle bound to another build, a
    bundle whose files no longer match its manifest, a bundle `carried` doesn't name or a path the walk refuses
    (storage.path_refused); MALFORMED for a result.json that does not read or parse, is no packet, or breaks its
    contract. Each refused bundle that holds a manifest.json is stale (`_Collection.stale`), but a sealed one no seal
    carried, which no gate reads. One rule decides a carried bundle, the only kind a gate credits: it is credited
    only when its packet is collected, and stale on any other outcome, an error included, whatever finding explains
    it (review delta1 of bhn-nshgn). Every bundle `carried` names is visited, listed or not, so one that is gone is
    stale; when the checks folder is refused, each of them is stale unread."""
    checks = f"{root}/checks/{version}"
    found = _Collection(carried)
    names, listed = _listed_bundles(source, checks, found)
    if not listed:
        found.stale += [StaleBundle(f"{checks}/{name}", _bundle_kind(name)) for name in sorted(carried)]
    names += [name for name in sorted(carried) if listed and name not in names]
    for name in names:
        bundle = f"{checks}/{name}"
        try:
            _collect_bundle(source, bundle, version, version_sha, found)
        except LegacyPathRefusedError as error:
            finding = _path_refusal(error, bundle)
            found.refuse(finding, DigestRefusal.UNSEALED, finding.path)
        except (OSError, PathOutsideRootError) as error:
            finding = _packet_invalid(bundle, f"cannot be read: {error}")
            found.refuse(finding, DigestRefusal.UNSEALED, finding.path)
        if not found.credited(bundle):
            found.stale_if_carried(bundle)  # a carried check earns credit only as a collected packet
    return found


def _listed_bundles(source: FileSource, checks: str, found: _Collection) -> tuple[list[str], bool]:
    """The entry names below the checks folder `checks`, and whether it was listed: an absent folder lists none. A
    folder that is refused is refused in `found` and lists none."""
    try:
        names, refused = _bundle_folders(source, checks)
    except LegacyPathRefusedError as error:
        finding = _path_refusal(error, checks)
        found.refuse(finding, DigestRefusal.UNSEALED, finding.path)  # the refused path, so acceptance sees it
        return [], False
    except (OSError, PathOutsideRootError) as error:  # a checks folder linked out of the project included
        names, refused = [], f"cannot be listed: {error}"
    if refused is None:
        return list(names), True
    message = f"{checks}: {refused}; no packet is read from it"
    packet = {"code": "packet.invalid", "severity": "error", "path": checks, "message": message}
    found.refuse(Finding.model_validate(packet), DigestRefusal.UNSEALED, checks)
    return [], False


def collect_packets(
    source: FileSource, root: str, version: str, version_sha: str, carried: frozenset[str]
) -> tuple[tuple[Packet, ...], tuple[Finding, ...], tuple[str, ...], tuple[str, ...]]:
    """The packets sealed for `version` under <root>/checks/<V>/<S>/result.json, and a packet.invalid finding for
    each bundle that has no result.json or manifest, is unreadable, no packet, bound to another build or holds a
    file that no longer matches its manifest (evidence.py:1207), or a storage.path_refused finding for a path in it
    the walk refuses. The prototype skips a
    bundle without result.json; here a damaged packet cannot disappear that way. Also returns every sealed, bound
    bundle holding a collected packet, which the inventory holds whether or not the packet meets its contract, and
    the paths of the findings for the bundles it did not bind or whose result.json does not read. Only a bundle
    `carried` names, a subject the version's manifest lists as carried (`carried_checks`), is credited."""
    found = _collect(source, root, version, version_sha, carried)
    return tuple(found.packets), tuple(found.findings), tuple(found.bound), tuple(found.unread)


@dataclass(frozen=True)
class _Snapshot:
    """A version's record snapshot, the project folder `path` below a sealed root, read through the file source as
    the store reads a record document: past its byte bound (`byte_limit`) RecordTooLargeError, an absent one
    RecordMissingError, a refused path or one that does not read RecordReadError."""

    tree: FileReader
    path: str

    def text(self, rel: str) -> str:
        limit = byte_limit(f"{documents.DESIGN}/{rel}")
        try:
            data = self.tree.read(f"{self.path}/{rel}", limit.value)
        except FileNotFoundError:
            raise RecordMissingError(rel) from None
        except FileOverCapError:
            raise RecordTooLargeError(rel, limit) from None
        except LegacyPathRefusedError as error:
            raise RecordReadError(rel, error.finding.message, code=PATH_REFUSED) from None
        except OSError:
            raise RecordReadError(rel, "cannot be read") from None
        return decoded_text(rel, data)

    def is_file(self, rel: str) -> bool:
        return self.kind(rel) == "file"

    def kind(self, rel: str) -> EntryKind | None:
        try:
            return self.tree.kind(f"{self.path}/{rel}")
        except LegacyPathRefusedError as error:
            raise RecordReadError(rel, error.finding.message, code=PATH_REFUSED) from None
        except OSError:
            raise RecordReadError(rel, "cannot be read") from None

    def parts(self) -> list[str]:
        """The part folders that hold a part.yaml, in name order; an entry that is no folder, such as a
        .DS_Store, is no part."""
        try:
            names = self.tree.names(f"{self.path}/parts")
        except LegacyPathRefusedError as error:
            raise RecordReadError("parts", error.finding.message, code=PATH_REFUSED) from None
        except FileNotFoundError:
            return []
        except OSError:
            raise RecordReadError("parts", "cannot be listed") from None
        return [
            name
            for name in names
            if self.kind(f"parts/{name}") == "folder" and self.is_file(f"parts/{name}/part.yaml")
        ]


PROTOTYPE_SEALED = "evidence.prototype_sealed"
_PROTOTYPE_SEALED = "the version was sealed at the prototype's record_version, and the prototype's sealed history is no longer read"


def _snapshot_document(snapshot: _Snapshot, rel: str, contract: str, model: type[ContractModel]) -> Any:
    """One document of a sealed snapshot."""
    return document_from_text(documents.DocumentSpec(rel, contract, "yaml", model), snapshot.text(rel))


def _refuse_prototype_snapshot(product_text: str, *, strict: bool = False) -> None:
    """SnapshotUpgradeError, with the `evidence.prototype_sealed` gap, when the snapshot's product.yaml says the
    snapshot was built at a record version the prototype wrote (`SOURCE_VERSIONS`). A text that doesn't parse
    passes (the read of product.yaml names it), or with `strict` raises its FormatError; so does `strict` for a
    document without a recognised integer record_version (a source version or the current one)."""
    try:
        found = parse_yaml(product_text)
    except FormatError:
        if strict:
            raise
        return
    version = found.get("record_version") if isinstance(found, dict) else None
    if isinstance(version, bool) or version not in SOURCE_VERSIONS:
        if strict and (isinstance(version, bool) or version != RECORD_VERSION):
            raise FormatError("product.yaml has no recognised integer record_version")
        return
    gap = Finding.model_validate(
        {
            "code": PROTOTYPE_SEALED,
            "severity": "error",
            "path": "product.yaml",
            "pointer": "/record_version",
            "message": f"{_PROTOTYPE_SEALED}: record_version {version}",
        }
    )
    raise SnapshotUpgradeError("product.yaml", _PROTOTYPE_SEALED, (gap,))


SNAPSHOT_UNREADABLE = "evidence.snapshot_unreadable"
_SNAPSHOT_PRODUCT = "record/product.yaml"


def _unreadable_snapshot(path: str) -> Finding:
    return Finding.model_validate(
        {
            "code": SNAPSHOT_UNREADABLE,
            "severity": "error",
            "path": path,
            "message": "the version lists a record snapshot whose product.yaml is missing, past the read cap or "
            "does not parse, so whether the prototype sealed it can't be told",
        }
    )


def _prototype_gaps(tree: FileReader, snapshot: str, manifest: Mapping[str, Any]) -> tuple[Finding, ...]:
    """The `PROTOTYPE_SEALED` gap, at its path under the snapshot folder `snapshot`, when the version's snapshot was
    sealed at a record version the prototype wrote; the `SNAPSHOT_UNREADABLE` gap when the `manifest` lists the
    snapshot's product.yaml and it can't be told (missing, past the text cap or not YAML); none when the manifest
    lists no snapshot. product.yaml is read at the fixed text cap, as the seal verified it, so a product past the
    record's own byte limit still names its version. The check every digest and assessment makes before it forms
    anything over the version."""
    path = f"{snapshot}/product.yaml"
    listed = _SNAPSHOT_PRODUCT in (manifest.get("files") or {})
    try:
        data = tree.read(path, MAX_TEXT_BYTES)
        _refuse_prototype_snapshot(decoded_text("product.yaml", data), strict=listed)
    except SnapshotUpgradeError as refused:
        return tuple(
            gap.model_copy(update={"path": f"{snapshot}/{gap.path}"}) for gap in refused.upgrade_gaps
        )
    except (RecordError, OSError, FormatError):
        return (_unreadable_snapshot(path),) if listed else ()
    return ()


def read_snapshot(tree: FileReader, snapshot: str, current: Record) -> Record:
    """The record a version was built from, the project folder `snapshot` (<sealed root>/versions/<V>/record/), with the
    current ledgers and decisions, which a snapshot does not hold. A snapshot built at the prototype's
    record_version is refused (`PROTOTYPE_SEALED`). RecordError when a document does not read or its path is
    refused."""
    product_spec = documents.PRODUCT
    folder = _Snapshot(tree, snapshot)
    _refuse_prototype_snapshot(folder.text("product.yaml"))
    document = partial(_snapshot_document, folder)
    product_data = document("product.yaml", product_spec.contract, product_spec.model)
    check_version(f"{snapshot}/product.yaml", product_data.model_dump(mode="json", by_alias=True))
    parts = {}
    for name in folder.parts():
        parts[name] = document(f"parts/{name}/part.yaml", "part", documents.part("X").model)
    ledgers = [name for name in ("evidence", "findings") if name in current.manufacturing]
    manufacturing = {name: current.manufacturing[name] for name in ledgers}
    for name in SNAPSHOT_MANUFACTURING:
        if folder.is_file(f"manufacturing/{name}.yaml"):
            manufacturing[name] = document(
                f"manufacturing/{name}.yaml", f"manufacturing-{name}", MANUFACTURING_MODELS[name]
            )
    return Record(
        product=product_data,
        requirements=document("requirements.yaml", "requirements", documents.REQUIREMENTS.model),
        interfaces=document("interfaces.yaml", "interfaces", documents.INTERFACES.model),
        assembly=document("assembly.yaml", "assembly", documents.ASSEMBLY.model),
        bom=[],
        verification=[],
        parts=parts,
        decisions=current.decisions,
        manufacturing=manufacturing,
    )


_PARTS = f"{documents.DESIGN}/parts"
# The finding code of a model source that exists and does not read, as the impact side gives it (impact/sides.py).
UNREADABLE_MODEL = "record.unreadable"


def _current_models(source: FileSource) -> dict[str, FileState]:
    """Project path -> state of each design/parts/<PN>/model.py that exists, by `_file_state`: an absent model is
    left out, one that does not read keeps why. OSError (or PathOutsideRootError) when the parts folder exists
    and does not list."""
    try:
        names = source.names(_PARTS)
    except FileNotFoundError:
        return {}
    states = {f"{_PARTS}/{name}/model.py": _file_state(source, f"{_PARTS}/{name}/model.py") for name in names}
    return {rel: state for rel, state in states.items() if state.problem != MISSING}


def _unreadable_model(path: str, message: str) -> Finding:
    # a name a finding's path cannot hold (a backslash in a POSIX name) is reported at the parts folder
    shown = path if "\\" not in path and posixpath.normpath(path) == path and safe_name(path) else _PARTS
    return Finding.model_validate(
        {"code": UNREADABLE_MODEL, "severity": "error", "path": shown, "message": message}
    )


def _geometry(source: FileSource) -> tuple[dict[str, str | None], tuple[Finding, ...]]:
    """PN -> sha256 of each current model source that reads (impact.py:698), and a finding for each one that
    exists and does not read, or for a parts folder that does not list: an unreadable model is never taken as
    absent."""
    try:
        models = _current_models(source)
    except (OSError, PathOutsideRootError):
        return {}, (_unreadable_model(_PARTS, "the part folders cannot be listed"),)
    unread = tuple(
        _unreadable_model(rel, f"{rel} {state.problem}" if safe_name(rel) else UNSAFE_PROBLEM)
        for rel, state in models.items()
        if state.problem
    )
    found: dict[str, str | None] = {
        PurePosixPath(rel).parent.name: state.sha256
        for rel, state in models.items()
        if state.sha256 is not None
    }
    return found, unread


def _unlisted(catalog: GuidelineCatalog) -> tuple[Finding, ...]:
    """A guideline refusal of each folder of guideline sets that exists and does not list: it is never read as
    holding none, which would let a shipped set stand in for the project's."""
    return tuple(
        Finding.model_validate(
            {
                "code": "intent.guideline",
                "severity": "error",
                "path": path,
                "message": f"{path} is refused: {UNLISTED}",
            }
        )
        for path in catalog.unlisted
    )


def current_geometry(root: Path) -> dict[str, str | None]:
    """PN -> sha256 of each current design/parts/<PN>/model.py that reads as a regular file (impact.py:698)."""
    return _geometry(WorkingTree(root))[0]


def version_geometry(manifest: dict[str, Any]) -> dict[str, str | None]:
    """PN -> sha256 of the model source a version built, from its manifest `parts` (impact.py:690)."""
    return {pn: entry.get("source_sha256") for pn, entry in (manifest.get("parts") or {}).items()}


@dataclass(frozen=True)
class _Sides:
    """The built and the current record's geometry and guideline catalogs, which staleness compares."""

    built_geometry: dict[str, str | None]
    geometry: dict[str, str | None]
    built_guidelines: GuidelineCatalog
    guidelines: GuidelineCatalog
    files: Mapping[str, FileState]  # the cited files as read now, which the current `source` values take


def _staleness(
    tree: FileReader, snapshot: str, current: Record, sides: _Sides, catalog_missing: bool
) -> tuple[ChangedSinceBuild | NotComputed, frozenset[str]]:
    """What changed between the built record and the current one (evidence.py:1695-1698), guideline sets
    included (manufacturing_intent.py:1235 reads a snapshot's own copies only), and the subjects a missing
    shipped catalog affects. Those count as changed in `source` even when every hash matches: without the
    catalog the current record cannot show it resolves the sets the build did."""
    current_view = fp.with_cited_files(with_guideline_digests(view(current), sides.guidelines), sides.files)
    placed_now = inventory(current.assembly, current.parts)[0]
    affected = (
        fp.guideline_subjects(current_view, placed_now, sides.geometry) if catalog_missing else frozenset()
    )
    try:
        if tree.kind(snapshot) != "folder":
            return NotComputed(f"the version has no record snapshot at {snapshot}"), affected
        built = read_snapshot(tree, snapshot, current)
    except LegacyPathRefusedError:
        return NotComputed(f"the record snapshot {snapshot} is refused: {PATH_REFUSED}"), affected
    except OSError:
        return NotComputed(f"the record snapshot {snapshot} does not read"), affected
    except RecordError as error:
        return NotComputed(f"the record snapshot does not read: {error.path}: {error.message}"), affected
    refusal = too_large(as_json(built.assembly))
    if refusal is not None:
        # FR-055: no inventory or fingerprint is formed over a snapshot past the size budget.
        return NotComputed(f"the record snapshot is refused: {TOO_LARGE}: {refusal.message}"), affected
    built_view = with_guideline_digests(view(built), sides.built_guidelines)
    placed_before = inventory(built.assembly, built.parts)[0]
    if catalog_missing:
        affected |= fp.guideline_subjects(built_view, placed_before, sides.built_geometry)
    built_values = fp.FingerprintView(built_view, placed_before, sides.built_geometry)
    current_values = fp.FingerprintView(current_view, placed_now, sides.geometry)
    before = fp.subject_fingerprints(built_view, placed_before, sides.built_geometry, built_values)
    after = fp.subject_fingerprints(current_view, placed_now, sides.geometry, current_values)
    changed = fp.changed_domains(before, after)
    access = fp.changed_domains(
        fp.access_fingerprints(built_view, placed_before, sides.built_geometry, built_values),
        fp.access_fingerprints(current_view, placed_now, sides.geometry, current_values),
    )
    for key in affected:
        # a subject a guideline set may reach, whose sets aren't read now: its `source` is unproved, in its family
        # projection too
        for found in (changed, access):
            shown = {*found.get(key, ()), "source"}
            found[key] = tuple(domain for domain in fp.DOMAINS if domain in shown)
    return ChangedSinceBuild(changed, access), affected


MISSING = "is missing"
# The placeholder path of a refused name. A real file with this exact name would be shadowed by it: accepted
# gap (ADR-0026), only a crafted name can trigger it.
UNSAFE_SOURCE = f"{SOURCES_DIR}/<a source name that is not valid UTF-8>"
# Why a cited file under hw/ is not read: its path is refused, or the legacy record is not read.
REFUSED = f"is refused ({PATH_REFUSED})"
NOT_LEGACY = f"lies under {LEGACY_ROOT}/, which is read only with legacy_record"


def file_state(root: Path, path: str, tree: LegacyTree | None = None) -> FileState:
    """`_file_state` of the working tree at `root`; a file under hw/ is read through `tree`, so a link on its path
    is refused (storage.path_refused); with no tree it is not read."""
    return _file_state(WorkingTree(root, tree), path)


def _file_state(source: FileSource, path: str) -> FileState:
    """The sha256 of the regular file at the project path `path`, or why it cannot be read: an unnormalized
    path, one that resolves outside the project, a file that is not regular, a manifest or result.json past the
    text cap, or a missing one (evidence.py:1261). The file is read once."""
    inside_record = path.startswith((f"{documents.DESIGN}/", *(f"{root}/" for root in SEALED_ROOTS)))
    if not inside_record or "\\" in path or posixpath.normpath(path) != path:
        shown = " or ".join(f"{folder}/" for folder in (documents.DESIGN, SEALED_ROOT, LEGACY_ROOT))
        return FileState(problem=f"is not a normalized path inside {shown}")
    try:
        return FileState(sha256=source.inventory_sha256(path))
    except (FileNotFoundError, NotADirectoryError):
        return FileState(problem=MISSING)
    except SealedNotReadError:
        return FileState(problem=NOT_LEGACY)
    except LegacyPathRefusedError:
        return FileState(problem=REFUSED)
    except PathOutsideRootError:
        return FileState(problem="resolves outside the project")
    except NotRegularFileError:
        return FileState(problem="is not a regular file")
    except FileOverCapError as error:
        return FileState(problem=f"is larger than {error.cap} bytes")
    except OSError:
        return FileState(problem="does not read")


def _sources(source: FileSource, *, strict: bool = False) -> tuple[list[str], bool, list[str]]:
    """(every file below the sources directory (evidence.py:1306-1313), whether the walk met an unsafe name, the
    folders below it that exist and do not list, which the inventory then refuses). `strict` raises OSError for
    such a folder instead. A sources directory that resolves outside the project, or can't be resolved, is not
    listed: it is itself the one path returned, which the inventory then refuses. A file or folder whose name
    `safe_name` refuses is not listed or entered; the walk reports it, and `_acceptance_files` records
    `UNSAFE_SOURCE`, which the inventory refuses."""
    found: list[str] = []
    unsafe = False
    unlisted: list[str] = []
    try:
        for rel, folders, names in source.walk(SOURCES_DIR, unlisted.append):
            refused = [name for name in (*folders, *names) if not safe_name(name)]
            folders[:] = [name for name in folders if safe_name(name)]
            found += [f"{rel}/{name}" for name in names if safe_name(name)]
            unsafe = unsafe or bool(refused)
    except PathOutsideRootError:
        return [SOURCES_DIR], False, []
    if strict and unlisted:
        raise OSError(f"{unlisted[0]} {UNLISTED}")
    return found, unsafe, unlisted


def ledger_queries(record: RecordView) -> set[PathQuery]:
    """Every path the evidence and findings ledgers cite, structured or in prose."""
    found: set[PathQuery] = set()
    for entry in record.evidence:
        found |= entry_queries(entry)
    for disposition in record.dispositions:
        found |= disposition_queries(disposition)
    return found


def _probed(source: FileSource, path: str) -> ProbedEntry:
    """What `source` holds at `path` by lstat (`EntryProbe`): a link is never followed. A path below hw/ without the
    legacy record is nothing, so hw/ is not opened; one that can't be probed is no folder, so it claims its root."""
    try:
        return "link" if source.is_symlink(path) else source.kind(path)
    except SealedNotReadError:
        return None
    except OSError:  # a refused or unreadable path: sealed_folder reports it where it reads it
        return "file"


def version_root(source: FileSource, version: str) -> str:
    """The sealed root that holds built `version`, a version label, chosen by `claim_version_root`: `.benchhand/sealed/`,
    else the prototype's hw/ when `source` reads it and the version lies there. A link or a file on the version's
    path claims its root, so `sealed_folder` refuses it there (`refuse_linked_version`), never another root."""
    return claim_version_root(lambda path: _probed(source, path), version).root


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


def _built_version(
    source: FileSource,
    record: Record,
    version: VersionRef,
    shipped_guidelines: ShippedGuidelines | None,
    *,
    from_legacy: bool = False,
) -> BuiltVersion:
    checked = checked_folder(source, version)
    manifest, version, root = checked.manifest, checked.version, checked.root
    geometry, unread_models = _geometry(source)
    collected = _collect(source, root, version, manifest.sha256, carried_checks(root, manifest.data))
    files = _acceptance_files(source, view(record), collected, sealed=checked, from_legacy=from_legacy)
    verdicts = source.verdicts(ledger_queries(view(record)))
    layers: list[Layer | ShippedGuidelines] = [
        Layer(Path(documents.GUIDELINES_DIR), documents.GUIDELINES_DIR, tree=source)
    ]
    layers += [shipped_guidelines] if shipped_guidelines is not None else []
    guidelines = discover_guidelines(layers)
    snapshot = f"{root}/versions/{version}/record"
    snapshot_guidelines = Path(snapshot) / documents.GUIDELINES_DIR.removeprefix(f"{documents.DESIGN}/")
    built_guidelines = discover_guidelines([Layer(snapshot_guidelines, copies=True, tree=checked.snapshot)])
    sides = _Sides(version_geometry(manifest.data), geometry, built_guidelines, guidelines, files)
    catalog_missing = (
        holds_shipped_copies(snapshot_guidelines, checked.snapshot) and not guidelines.has_shipped
    )
    staleness, affected = _staleness(checked.snapshot, snapshot, record, sides, catalog_missing)
    return BuiltVersion(
        label=version,
        manifest_sha256=manifest.sha256,
        staleness=staleness,
        packets=tuple(collected.packets),
        packet_findings=tuple(collected.findings),
        bound_bundles=tuple(collected.bound),
        stale_bundles=tuple(collected.stale),
        current_geometry=geometry,
        unread_inputs=(
            *unread_models,
            *_unlisted(guidelines),
            *_unlisted(built_guidelines),
            *_prototype_gaps(checked.snapshot, snapshot, manifest.data),
        ),
        files=files,
        path_verdicts=verdicts,
        unstored_citations=_unstored_citations(source, view(record)),
        guidelines=guidelines,
        guideline_catalog_missing=catalog_missing,
        catalog_missing_subjects=affected,
        from_legacy=from_legacy,
        sealed_version_files=frozenset({*checked.hashes, f"{root}/versions/{version}/{MANIFEST}"}),
        sealed_check_files=sealed_check_files(collected),
    )


def _read_built(
    files: WorkingTree,
    record: Record,
    version: VersionRef,
    shipped_guidelines: Path | None,
    *,
    from_legacy: bool,
) -> BuiltVersion:
    refuse_too_large(as_json(record.assembly))
    shipped = load_shipped(shipped_guidelines) if shipped_guidelines is not None else None
    return _built_version(files, record, version, shipped, from_legacy=from_legacy)


def read_sealed_folder(root: Path, version: str, *, legacy_record: bool = False) -> SealedFolder:
    """`sealed_folder` of built `version` in the working tree at `root`, for a call that reads the version more than
    once to pass on (`VersionRef`). BuiltVersionError as read_built_version."""
    with _working_tree(root, legacy_record=legacy_record) as files:
        return sealed_folder(files, version)


def read_built_version(
    root: Path,
    record: Record,
    version: VersionRef,
    *,
    shipped_guidelines: Path | None,
    legacy_record: bool = False,
) -> BuiltVersion:
    """`read_built_version_from` the working tree at `root`, the current record's project, whose versions are
    sealed under `.benchhand/sealed/` or lie under hw/, which is read only with `legacy_record`, the
    record-migration flag the edge decided: with it off, nothing under hw/ is opened and a version that lies
    there is not built. BuiltVersionError as there.

    `shipped_guidelines` is the directory of the shipped guideline sets, read from disk (`load_shipped`); None
    reads the project's sets only. TODO: the shipped sets become a benchhand package asset when the guideline
    catalog is ported (docs/design-plan.md, open items); until then the caller names the directory."""
    refuse_too_large(as_json(record.assembly))
    with _working_tree(root, legacy_record=legacy_record) as files:
        return _read_built(files, record, version, shipped_guidelines, from_legacy=False)


def read_legacy_built_version(
    root: Path, record: Record, version: str, *, shipped_guidelines: Path | None
) -> BuiltVersion:
    """`read_built_version` for the prototype record under hw/ with no design/, read with the record-migration
    flag on: its models, sources, ledgers and guideline sets are read at their place under hw/, the path rules
    judge them there, and the acceptance inventory names them there. The caller decided the flag; with it off
    nothing under hw/ is read, so it does not call this."""
    refuse_too_large(as_json(record.assembly))
    with _working_tree(root, legacy_record=True, from_legacy=True) as files:
        return _read_built(files, record, version, shipped_guidelines, from_legacy=True)


def read_built_version_from(
    source: FileSource, record: Record, version: str, *, shipped_guidelines: ShippedGuidelines | None
) -> BuiltVersion:
    """What the evidence of `record` (the current record of the project `source` holds) reads about built
    `version` from `source` alone (bhn-mol-opew.5; spec 013, FR-071): an edit to the working tree, or to any
    file `source` does not serve, changes nothing. BuiltVersionError when it is not built or its manifest does not
    read, BuiltVersionRefusedError when the walk refuses its manifest's path. AssemblyTooLargeError, before
    anything is read, when `record` is past the size budget (FR-055); a snapshot past it, or one whose path is
    refused, leaves the staleness not computed, with the refusal as its reason.

    `shipped_guidelines` are the shipped guideline sets the project's own sets override, as `load_shipped` read
    them before: no directory is read here. None reads the project's sets only, so a build that resolved shipped
    sets reads as changed (stale, with guideline.catalog_missing), never as unchanged."""
    refuse_too_large(as_json(record.assembly))
    return _built_version(source, record, version, shipped_guidelines)
