# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The built version and the reads of it (see `record.evidence.reader`)."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.record import documents
from benchhand_core.record.evidence.built import (
    BuiltVersion,
)
from benchhand_core.record.evidence.digest import (
    MANIFEST,
)
from benchhand_core.record.evidence.guideline_files import (
    Layer,
    ShippedGuidelines,
    holds_shipped_copies,
    load_shipped,
)
from benchhand_core.record.evidence.guideline_files import discover as discover_guidelines
from benchhand_core.record.evidence.reading.files import ledger_queries
from benchhand_core.record.evidence.reading.folder import (
    SealedFolder,
    VersionRef,
    _acceptance_files,
    _unstored_citations,
    _working_tree,
    checked_folder,
    sealed_check_files,
    sealed_folder,
)
from benchhand_core.record.evidence.reading.geometry import (
    _geometry,
    _Sides,
    _staleness,
    _unlisted,
    version_geometry,
)
from benchhand_core.record.evidence.reading.packets import _collect, carried_checks
from benchhand_core.record.evidence.reading.snapshot import _prototype_gaps
from benchhand_core.record.evidence.source import (
    FileSource,
    WorkingTree,
)
from benchhand_core.record.evidence.view import view
from benchhand_core.record.model import Record, as_json
from benchhand_core.record.rules.assembly import refuse_too_large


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
