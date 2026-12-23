# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The errors of reading a built version, and the reads of its manifest and of a packet (see `record.evidence.reader`)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_core.flow.expected import storage_subject
from benchhand_core.record import contracts
from benchhand_core.record.errors import (
    SOURCE_VERSIONS,
    RecordError,
    RecordReadError,
    described,
)
from benchhand_core.record.evidence.built import (
    FileState,
)
from benchhand_core.record.evidence.digest import (
    MANIFEST,
)
from benchhand_core.record.evidence.reading.files import MISSING
from benchhand_core.record.evidence.source import (
    FileReader,
    FileSource,
)
from benchhand_core.record.finding import Finding
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.storage.legacy import (
    PATH_REFUSED,
    LegacyPathRefusedError,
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
