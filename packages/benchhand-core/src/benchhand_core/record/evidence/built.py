# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the evidence rules read about a built version, beside the record: the evidence service's only inputs.

The reader (benchhand_core.record.evidence.reader) forms a BuiltVersion from the files of
.benchhand/sealed/versions/<V>/, .benchhand/sealed/checks/<V>/ (or the prototype's hw/ equivalents) and the files
the record cites. Phase 2's snapshot service can replace that reader; the rules read only these types.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from benchhand_core.record.evidence.guidelines import GuidelineCatalog
from benchhand_core.record.evidence.paths import PathQuery, Verdict
from benchhand_core.record.finding import Finding


@dataclass(frozen=True)
class Packet:
    """A sealed required-check packet: its bundle (.benchhand/sealed/checks/<V>/<S>), the sha256 of the bundle's
    manifest.json (what a finding disposition cites) and its result.json, which met the
    manufacturing-check-result contract. `inputs` is the sha256 of each other input the run read, by its
    project-relative path, as the bundle's verified manifest records it (`BundleManifest.inputs`); empty when it
    records none. `check` is the check id the run ran as, as the verified manifest records it
    (`BundleManifest.check`); None when it records none."""

    bundle: str
    manifest_sha256: str
    data: Mapping[str, Any]
    inputs: Mapping[str, str] = field(default_factory=dict)
    check: str | None = None


# The folder name of a version's full check bundle, hw/checks/<V>/full.
FULL_CHECK_BUNDLE = "full"


class BundleKind(StrEnum):
    """What a check bundle is by its folder name alone, since a stale bundle's packet is not read: the version's
    `full` check, a `fast` check named by a check id, or a `partial` one, any other name (such as LMP-0001)."""

    full = "full"
    fast = "fast"
    partial = "partial"


@dataclass(frozen=True)
class StaleBundle:
    """A check bundle under hw/checks/<V>/ whose sealed content can't be confirmed: refused as packet.invalid, and
    a fact every consumer fails closed on, never a bundle with no packet (ADR-0026, amendment of 2026-12-16)."""

    path: str
    kind: BundleKind

    def holds(self, path: str) -> bool:
        """Whether the project path `path` is this bundle or a file below it."""
        return path == self.path or path.startswith(f"{self.path}/")


@dataclass(frozen=True)
class ChangedSinceBuild:
    """The dependency domains that changed per subject key between the built record and the current one."""

    changed: Mapping[str, tuple[str, ...]]
    # the domains that changed in the access projection of each step that cites an envelope part (FR-053)
    access: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class NotComputed:
    """Build staleness could not be computed: no producer outcome that it would decide counts."""

    reason: str


@dataclass(frozen=True)
class FileState:
    """One file of the project, below design/ or a sealed bundle under .benchhand/sealed/ or hw/: its sha256, or why it cannot be read (missing, not regular, outside the project, not normalized)."""

    sha256: str | None = None
    problem: str | None = None


@dataclass(frozen=True)
class BuiltVersion:
    """A built version and what was read about it. `current_geometry` maps each PN to the sha256 of its
    current design/parts/<PN>/model.py; `files` maps a project path to its state, for every file the acceptance
    inventory and the ledger entries cite; `path_verdicts` judges every path the ledgers
    cite against the project's filesystem and git; `packet_findings` are the bundles the reader refused: no
    acceptance digest is formed beside any of them, as validate's anchor forms none."""

    label: str
    manifest_sha256: str
    staleness: ChangedSinceBuild | NotComputed
    packets: tuple[Packet, ...] = ()
    packet_findings: tuple[Finding, ...] = ()
    # every check bundle sealed and bound to this build whose result.json is a required-check packet (it has
    # expected and outcomes), valid or not: the inventory holds them all (evidence.py:1207 collects them
    # before packet_problems refuses any)
    bound_bundles: tuple[str, ...] = ()
    # every check bundle under hw/checks/<V>/ whose sealed content can't be confirmed, with its kind: a manifest
    # that does not read or is bound to another build, a result.json that is missing, unreadable, past the text cap
    # or no JSON, a listed file that is missing (but an absent binary), unreadable or changed, or a link or a name
    # spelled otherwise. Each is refused as packet.invalid, and every consumer fails closed on it, never reading it
    # as a bundle with no packet (ADR-0026, amendment of 2026-12-16)
    stale_bundles: tuple[StaleBundle, ...] = ()
    current_geometry: Mapping[str, str | None] = field(default_factory=dict)
    # a finding for each input beside the inventory that exists and does not read (a model source, a folder of
    # guideline sets): the assessment reports them, and no acceptance digest is formed beside them
    unread_inputs: tuple[Finding, ...] = ()
    files: Mapping[str, FileState] = field(default_factory=dict)
    path_verdicts: Mapping[PathQuery, Verdict] = field(default_factory=dict)
    # each path a ledger entry cites (`ledger.entry_citations`) that goes through a link or is named by another
    # spelling than its own, with why (`FileSource.unstored`): the entry is refused (audit bhn-wg954 G6)
    unstored_citations: Mapping[str, str] = field(default_factory=dict)
    # the current guideline catalog (the project's sets over the shipped ones) the `source` fingerprints
    # resolve through; `guideline_catalog_missing` when the build copied shipped sets but none are read now,
    # and then `catalog_missing_subjects` are the subject keys whose `source` resolves a guideline set in
    # the build or now: their evidence is stale whatever the hashes show
    guidelines: GuidelineCatalog = field(default_factory=GuidelineCatalog)
    guideline_catalog_missing: bool = False
    catalog_missing_subjects: frozenset[str] = frozenset()
    # the record is the prototype's under hw/ with no design/, so the acceptance inventory names its files there
    from_legacy: bool = False
    # the built version's manifest.json and each file its manifest lists whose bytes matched the listed sha256: the
    # only paths below a versions/<V>/ folder of either sealed root a ledger entry may rest on (`ledger`)
    sealed_version_files: frozenset[str] = frozenset()
    # the manifest.json of each check bundle bound to this build and each file it lists whose bytes matched the
    # listed sha256: the only paths below a checks/<V>/ folder of either sealed root a ledger entry may rest on, or
    # the acceptance digest hold (`ledger.unsealed_check_file`)
    sealed_check_files: frozenset[str] = frozenset()
    # the sha256 of each file of the version's record snapshot, by its key in the version's manifest (record/...),
    # as the folder check matched them, without the seal's own identity, such as its label
    sealed_record: Mapping[str, str] = field(default_factory=dict)


class DigestRefusal(StrEnum):
    """Why no acceptance digest of a built version was formed, from a closed set that quotes no file or error."""

    UNFORMED = (
        "unformed"  # a file the inventory holds is missing, not regular, outside the project or unreadable
    )
    # a check bundle of the version misses its result or manifest, has a manifest that does not read, or is
    # bound to another build
    UNSEALED = "unsealed"
    # a manifest or check result does not parse, is no packet, breaks its contract or is nested too deep
    MALFORMED = "malformed"
    # a ledger entry cites a bundle manifest by a sha256 the manifest does not read as (FR-039)
    MISMATCHED = "mismatched"


@dataclass(frozen=True)
class VersionDigest:
    """The acceptance digest (evidence_sha256) of a built version, or why none was formed."""

    digest: str | None = None
    refusal: DigestRefusal | None = None
    missing: tuple[str, ...] = ()  # the project paths of the cited files a refusal found missing
