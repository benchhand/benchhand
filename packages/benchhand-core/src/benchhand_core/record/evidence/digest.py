# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The acceptance inventory and its digest: what a freeze records and a release checks.

A port of the prototype's evidence.py (skills/cad-record/scripts/evidence.py at release.toml reference_commit
412b5d9): `acceptance_inventory` (lines 1283-1317), `acceptance_digest` (1320-1323), `expected_digest`
(306-308). Their canonical JSON is `fingerprints.digest`. The inventory maps a project path to sha256 for the
verification table, the evidence ledger and finding dispositions, every relied-on bundle manifest (cited
evidence bundles, dispositioned producer bundles and the version's packets), every cited evidence artifact,
every source artifact the record names and every file under design/manufacturing/sources/. Workflow state,
decision records, timestamps and the release itself are never part of it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_core.record import documents
from benchhand_core.record.evidence.built import FileState
from benchhand_core.record.evidence.fingerprints import digest, record_artifacts
from benchhand_core.record.evidence.names import UNSAFE_PROBLEM
from benchhand_core.record.evidence.paths import SEALED_ROOTS
from benchhand_core.record.evidence.view import RecordView, items, mapping
from benchhand_core.record.rules.assembly import refuse_too_large

INVENTORY_SCHEMA = "cad-acceptance-inventory/1"
LEDGER_FILES = (
    documents.VERIFICATION.path,
    f"{documents.MANUFACTURING_DIR}/evidence.yaml",
    f"{documents.MANUFACTURING_DIR}/findings.yaml",
)
SOURCES_DIR = f"{documents.MANUFACTURING_DIR}/sources"
MANIFEST = "manifest.json"
# A path in the check folder of one version: <sealed root>/checks/<V>, or a file below it.
_CHECK_OF = re.compile(rf"^(?:{'|'.join(map(re.escape, SEALED_ROOTS))})/checks/(v[1-9][0-9]*)(?:/|$)")


def expected_digest(expected: Iterable[Mapping[str, Any]]) -> str:
    """sha256 of the expected obligations in their contract form (evidence.py:306)."""
    return digest(list(expected))


def acceptance_digest(inventory: Mapping[str, str]) -> str:
    """evidence_sha256: sha256 of the sorted [path, sha256] pairs, framed by the inventory schema name
    (evidence.py:1320)."""
    pairs = sorted([path, sha] for path, sha in inventory.items())
    return digest({"schema": INVENTORY_SCHEMA, "files": pairs})


def cited_paths(record: RecordView, bundles: Iterable[str]) -> set[str]:
    """The project paths the inventory needs beside the ledger files and the sources directory: cited
    artifacts and bundle manifests, dispositioned and packet bundle manifests, and named source artifacts."""
    found: set[object] = set()
    for entry in record.evidence:
        found.update(mapping(a).get("path") for a in items(entry.get("artifacts")))
        if isinstance(entry.get("bundle"), Mapping):
            found.add(f"{entry['bundle'].get('path')}/{MANIFEST}")
    for disposition in record.dispositions:
        found.add(f"{mapping(disposition.get('producer')).get('bundle')}/{MANIFEST}")
    found.update(f"{bundle}/{MANIFEST}" for bundle in bundles)
    found.update(f"{documents.DESIGN}/{rel}" for rel in record_artifacts(record))
    return {path for path in found if isinstance(path, str)}


def inventory_paths(record: RecordView, bundles: Iterable[str], files: Mapping[str, FileState]) -> set[str]:
    """Every project path of the acceptance inventory, given the files the reader found (it lists the ledger
    files that exist and every file below the sources directory)."""
    present = {path for path in LEDGER_FILES if path in files}
    sources = {path for path in files if path == SOURCES_DIR or path.startswith(f"{SOURCES_DIR}/")}
    return cited_paths(record, bundles) | present | sources


@dataclass(frozen=True)
class CitationMismatch:
    """A ledger entry's bundle citation that the manifest the reader read does not bear out (FR-039): `read` is
    the sha256 the manifest read as, or None when it did not read, and `problem` then says why."""

    path: str
    cited: object
    read: str | None
    problem: str

    def message(self) -> str:
        if self.read is None:
            return f"{self.path} with sha256 {self.cited}, but it cannot be read: it {self.problem}"
        return f"{self.path} with sha256 {self.cited}, but it reads as {self.read}"


def citation_mismatch(entry: Mapping[str, Any], files: Mapping[str, FileState]) -> CitationMismatch | None:
    """How the manifest of the bundle a ledger entry cites, as the reader read it, differs from the entry's
    `bundle.manifest_sha256`, whatever the entry's result; None when it matches or the entry cites no bundle.
    The assessment's ledger judgement and the acceptance inventory both apply this one rule (FR-039, FR-046)."""
    bundle = entry.get("bundle")
    if not isinstance(bundle, Mapping):
        return None
    path = f"{bundle.get('path')}/{MANIFEST}"
    state = files.get(path) or FileState(problem="was not read")
    cited = bundle.get("manifest_sha256")
    if state.sha256 is not None and state.sha256 == cited:
        return None
    return CitationMismatch(path, cited, state.sha256, state.problem or "")


def mismatched_citations(record: RecordView, files: Mapping[str, FileState]) -> list[str]:
    """Why each ledger entry whose cited bundle manifest read with another sha256 refuses the inventory. A cited
    manifest that did not read refuses it as any inventory path that does not read."""
    found = [(entry.get("id"), citation_mismatch(entry, files)) for entry in record.evidence]
    return [f"{ident} cites {c.message()}" for ident, c in found if c is not None and c.read is not None]


def _cited_checks(entry: Mapping[str, Any], *, from_legacy: bool) -> list[tuple[str, str]]:
    """(path, owning version) of each artifact or bundle `entry` cites in a check folder, at its read place."""
    cited = [mapping(a).get("path") for a in items(entry.get("artifacts"))]
    cited.append(mapping(entry.get("bundle")).get("path"))
    paths = [documents.legacy(p) if from_legacy else p for p in cited if isinstance(p, str)]
    matches = [(path, _CHECK_OF.match(path)) for path in paths]
    return [(path, match.group(1)) for path, match in matches if match]


def foreign_checks(record: RecordView, label: str, *, from_legacy: bool = False) -> list[str]:
    """Why each ledger entry citing a check folder of another version than the built `label`, under either sealed
    root, refuses the inventory. Only the built version's check bundles are re-hashed against their seal, so a
    live hash of another version's check file confirms nothing."""
    return [
        f"{entry.get('id')} cites {path}, a check of {owner}, not the built {label}"
        for entry in record.evidence
        for path, owner in _cited_checks(entry, from_legacy=from_legacy)
        if owner != label
    ]


def acceptance_inventory(
    record: RecordView,
    bundles: Iterable[str],
    files: Mapping[str, FileState],
    *,
    label: str,
    from_legacy: bool = False,
) -> tuple[dict[str, str] | None, str | None]:
    """(inventory, None), or (None, why it cannot be formed): a path the reader could not read, or a ledger
    citation of a bundle manifest that read with another sha256 (`mismatched_citations`) or of a check of
    another version than the built `label` (`foreign_checks`). The files of a
    `from_legacy` record were read at their place under hw/, and the inventory names them there, as the
    prototype's does.
    AssemblyTooLargeError, before any citation is scanned, for a record past the size budget (FR-055)."""
    refuse_too_large(record.assembly)
    inventory, problems = {}, []
    for path in sorted(inventory_paths(record, bundles, files)):
        state = files.get(path)
        if state is not None and state.problem == UNSAFE_PROBLEM:
            problems.append(UNSAFE_PROBLEM)  # whole: it names no path, which would carry the bad name
        elif state is None or state.sha256 is None:
            problems.append(f"{path} {state.problem if state is not None else 'was not read'}")
        else:
            inventory[path] = state.sha256
    problems += mismatched_citations(record, files)
    problems += foreign_checks(record, label, from_legacy=from_legacy)
    if from_legacy:
        inventory = {documents.legacy(path): sha for path, sha in inventory.items()}
    return (None, "; ".join(problems)) if problems else (inventory, None)
