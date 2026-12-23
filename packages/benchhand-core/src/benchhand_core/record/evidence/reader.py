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

# Re-exports: the sections live in `record/evidence/reading/`; this module keeps the names other code reads.
from benchhand_core.record.evidence.built import FileState as FileState
from benchhand_core.record.evidence.reading.built import read_built_version as read_built_version
from benchhand_core.record.evidence.reading.built import read_built_version_from as read_built_version_from
from benchhand_core.record.evidence.reading.built import (
    read_legacy_built_version as read_legacy_built_version,
)
from benchhand_core.record.evidence.reading.built import read_sealed_folder as read_sealed_folder
from benchhand_core.record.evidence.reading.errors import SNAPSHOT_MANUFACTURING as SNAPSHOT_MANUFACTURING
from benchhand_core.record.evidence.reading.errors import BuiltVersionChangedError as BuiltVersionChangedError
from benchhand_core.record.evidence.reading.errors import BuiltVersionError as BuiltVersionError
from benchhand_core.record.evidence.reading.errors import (
    BuiltVersionManifestError as BuiltVersionManifestError,
)
from benchhand_core.record.evidence.reading.errors import BuiltVersionRefusedError as BuiltVersionRefusedError
from benchhand_core.record.evidence.reading.errors import SnapshotUpgradeError as SnapshotUpgradeError
from benchhand_core.record.evidence.reading.files import MISSING as MISSING
from benchhand_core.record.evidence.reading.files import _file_state as _file_state
from benchhand_core.record.evidence.reading.files import file_state as file_state
from benchhand_core.record.evidence.reading.folder import SealedFolder as SealedFolder
from benchhand_core.record.evidence.reading.folder import VersionRef as VersionRef
from benchhand_core.record.evidence.reading.folder import checked_folder as checked_folder
from benchhand_core.record.evidence.reading.folder import confirm_version_folder as confirm_version_folder
from benchhand_core.record.evidence.reading.folder import is_version_label as is_version_label
from benchhand_core.record.evidence.reading.folder import label_of as label_of
from benchhand_core.record.evidence.reading.folder import refuse_linked_version as refuse_linked_version
from benchhand_core.record.evidence.reading.folder import sealed_folder as sealed_folder
from benchhand_core.record.evidence.reading.folder import version_digest as version_digest
from benchhand_core.record.evidence.reading.folder import version_digest_from as version_digest_from
from benchhand_core.record.evidence.reading.geometry import current_geometry as current_geometry
from benchhand_core.record.evidence.reading.geometry import version_geometry as version_geometry
from benchhand_core.record.evidence.reading.packets import carried_checks as carried_checks
from benchhand_core.record.evidence.reading.packets import collect_packets as collect_packets
from benchhand_core.record.evidence.reading.snapshot import (
    read_snapshot as read_snapshot,
)
