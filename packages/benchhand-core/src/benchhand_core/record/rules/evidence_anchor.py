# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The acceptance anchor of a freeze (FR-046): flow.frozen.evidence_sha256 is the acceptance digest of the frozen
version as it stands now.

The check runs on a frozen record only, one with `flow.frozen.evidence_sha256`, and makes one pass over the evidence
the freeze cited. A port of the prototype's validate.py `check_acceptance_anchor` (skills/cad-record/scripts/
validate.py at release.toml reference_commit 412b5d9, lines 871-898). The digest is the evidence service's
(`version_digest`, the inventory and digest `assess` forms), read with no git (FR-013). These give
`record.evidence_anchor`:

- a changed digest;
- a cited file that is missing, which the finding names by its project path (FR-040);
- a check bundle of the frozen version that packet collection refuses, for a missing result or manifest, a manifest
  that does not read, another build, a listed file that no longer matches the manifest, a result that does not
  parse, is no packet or breaks its contract;
- a checks folder, or its hw/checks parent, that is no directory, or a sources folder that does not read;
- a ledger entry citing a bundle manifest by a sha256 the manifest does not read as;
- an inventory that cannot form;
- a manifest or packet that does not parse or is nested too deep;
- a frozen version that is not built.

The reader re-hashes the version folder against its manifest before it forms the digest: a frozen version whose folder
doesn't match is `version.file_changed`, naming the first file that doesn't, never a version that is not built, and
the digest still shows a change to a cited file or manifest. A freeze whose record did not read in full is `record.evidence_anchor_unassessed`, never the
changed-digest finding: a digest over a partial record proves nothing either way. The prototype skips a frozen
version that is not built, since its check_flow reports one; nothing here does, so it is a finding. A finding quotes
no digest, version or error text (FR-040).

The reader is imported when the check runs, not with this module: the reader imports the migrate package, whose
service imports validate, which imports this module.
"""

from __future__ import annotations

from pathlib import Path

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.evidence.built import DigestRefusal, VersionDigest
from benchhand_core.record.finding import Finding, error, info, pointer
from benchhand_core.record.model import Record, as_json
from benchhand_core.record.rules.assembly import AssemblyTooLargeError, refuse_too_large
from benchhand_core.record.rules.frozen_folder import FrozenFolder
from benchhand_core.record.store import RecordRead

EVIDENCE_ANCHOR = "record.evidence_anchor"
EVIDENCE_ANCHOR_UNASSESSED = "record.evidence_anchor_unassessed"
__all__ = ["EVIDENCE_ANCHOR", "EVIDENCE_ANCHOR_UNASSESSED", "check"]

ANCHOR_POINTER = pointer("flow", "frozen", "evidence_sha256")
CANNOT_CHECK = "flow/frozen/evidence_sha256 cannot be checked: "
CHANGE_ACTION = "Re-anchor the freeze with a decision the user approves, or open an engineering change."
RESTORE_ACTION = "Restore the file, or record the change through an engineering change."
REFUSALS = {
    DigestRefusal.UNFORMED: (
        CANNOT_CHECK
        + "the acceptance inventory of the frozen version cannot be formed, as a file it holds is "
        "missing, not a regular file, outside the project or does not read",
        RESTORE_ACTION,
    ),
    DigestRefusal.UNSEALED: (
        CANNOT_CHECK
        + "a check bundle of the frozen version has no result or manifest, has a manifest that does not read, is "
        "bound to another build, or a checks folder is no directory",
        "Restore the bundle's files, or record new evidence through an engineering change.",
    ),
    DigestRefusal.MALFORMED: (
        CANNOT_CHECK
        + "a manifest or check result of the frozen version does not parse, breaks its contract or is nested too "
        "deep",
        RESTORE_ACTION,
    ),
    DigestRefusal.MISMATCHED: (
        CANNOT_CHECK + "a ledger entry cites a bundle manifest by a sha256 the manifest does not read as",
        RESTORE_ACTION,
    ),
    DigestRefusal.PROTOTYPE_SEALED: (
        CANNOT_CHECK
        + "the frozen version was sealed at the prototype's record version (evidence.prototype_sealed), which is "
        "no longer read",
        "Build a new version of the current record and record the change through an engineering change.",
    ),
}
UNBUILT = CANNOT_CHECK + "the frozen version is not built or its manifest does not read"
CHANGED = (
    "flow/frozen/evidence_sha256 is not the acceptance digest of the frozen version as it stands: the evidence, "
    "dispositions, verification, relied-on bundles or sources changed after the freeze"
)
SEAL_CHANGED = (
    CANNOT_CHECK
    + "a file of the frozen version's folder doesn't match the version's manifest, so its seal doesn't "
    "check"
)
SEAL_ACTION = "Restore the file, or build a new version and record the change through an engineering change."
UNASSESSED = (
    "flow/frozen/evidence_sha256 is not assessed: a record document did not read or is past a work bound, so no "
    "acceptance digest is formed over the record"
)


def _anchor_error(message: str, action: str) -> Finding:
    return error(EVIDENCE_ANCHOR, documents.PRODUCT.path, message, pointer=ANCHOR_POINTER, action=action)


def _seal_changed(code: str, path: str) -> Finding:
    """The finding (`version.file_changed`) of a frozen version whose folder doesn't match its manifest, naming the
    first file that doesn't."""
    return error(code, path, SEAL_CHANGED, action=SEAL_ACTION)


def _unassessed() -> Finding:
    action = "Fix the record's own findings; the anchor is checked once every document reads."
    return info(
        EVIDENCE_ANCHOR_UNASSESSED, documents.PRODUCT.path, UNASSESSED, pointer=ANCHOR_POINTER, action=action
    )


def _refused(refusal: DigestRefusal, missing: tuple[str, ...]) -> Finding:
    """The finding of a refused digest, naming the cited files that are missing."""
    message, action = REFUSALS[refusal]
    if missing:
        message += f"; missing: {', '.join(missing)}"
    return _anchor_error(message, action)


def _digest(
    root: Path, record: Record, version: str | FrozenFolder, *, legacy_record: bool, from_legacy: bool
) -> VersionDigest:
    """The acceptance digest of `version`: a label, or the folder `validate()` hashed once for every rule. A
    folder that doesn't read is refused as `version_digest` refuses a read that fails. AssemblyTooLargeError past
    FR-055's work bound, before the folder is read, so such a record is unassessed whatever the folder holds."""
    from benchhand_core.record.evidence.reader import version_digest

    refuse_too_large(as_json(record.assembly))
    try:
        checked = version.get() if isinstance(version, FrozenFolder) else version
    except OSError:
        return VersionDigest(refusal=DigestRefusal.UNFORMED)
    except (ValueError, RecursionError):
        return VersionDigest(refusal=DigestRefusal.MALFORMED)
    return version_digest(root, record, checked, legacy_record=legacy_record, from_legacy=from_legacy)


def check(
    root: Path,
    read: RecordRead,
    *,
    legacy_record: bool = False,
    from_legacy: bool = False,
    folder: FrozenFolder | None = None,
) -> list[Finding]:
    """The anchor finding of the project at `root`, whose record `read` holds: none without a frozen, anchored
    product.yaml. A product.yaml that did not read has its own finding and is not read again (FR-026). The frozen
    version's sealed history under hw/ is read only with `legacy_record`; with it off the version is not built.
    A frozen record read `from_legacy`, the prototype record under hw/ with no design/, has its digest formed over
    its own files under hw/, which the prototype's anchor names. `folder` is the frozen version's folder as
    `validate()` hashes it once for every rule; without it the version is read here."""
    from benchhand_core.record.evidence.reader import (
        BuiltVersionChangedError,
        BuiltVersionError,
    )  # see the module notes

    frozen = read.product.flow.frozen if read.product is not None else None
    if frozen is None or frozen.evidence_sha256 is None:
        return []  # a release refuses a freeze without an anchor
    try:
        record = read.record()
    except RecordError:
        return [_unassessed()]
    try:
        # FR-055: the size bound comes first, so an oversized assembly is unassessed whatever the folder read gives
        refuse_too_large(as_json(record.assembly))
        result = _digest(
            root,
            record,
            frozen.version if folder is None else folder,
            legacy_record=legacy_record,
            from_legacy=from_legacy,
        )
    except AssemblyTooLargeError:
        return [_unassessed()]  # FR-055: the size budget refuses the record; it is never read as empty
    except BuiltVersionChangedError as changed:
        return [_seal_changed(changed.code, changed.path)]
    except BuiltVersionError:
        return [_anchor_error(UNBUILT, "Build the frozen version again, or open an engineering change.")]
    if result.refusal is not None:
        return [_refused(result.refusal, result.missing)]
    if result.digest != frozen.evidence_sha256:
        return [_anchor_error(CHANGED, CHANGE_ACTION)]
    return []
