# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record snapshot of a built version (see `record.evidence.reader`)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any

from benchhand_contracts.base import ContractModel

from benchhand_core.record import documents
from benchhand_core.record.errors import (
    RECORD_VERSION,
    SOURCE_VERSIONS,
    RecordError,
    RecordMissingError,
    RecordReadError,
    RecordTooLargeError,
)
from benchhand_core.record.evidence.reading.errors import SNAPSHOT_MANUFACTURING, SnapshotUpgradeError
from benchhand_core.record.evidence.source import (
    FileReader,
)
from benchhand_core.record.finding import Finding
from benchhand_core.record.formats import MAX_TEXT_BYTES, FormatError, parse_yaml
from benchhand_core.record.model import MANUFACTURING_MODELS, Record
from benchhand_core.record.store import byte_limit, check_version, decoded_text, document_from_text
from benchhand_core.storage.inside import (
    FileOverCapError,
)
from benchhand_core.storage.legacy import (
    PATH_REFUSED,
    EntryKind,
    LegacyPathRefusedError,
)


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
