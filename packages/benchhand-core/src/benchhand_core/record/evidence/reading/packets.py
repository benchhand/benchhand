# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The check bundles of a built version: their collection and the packets they hold (see `record.evidence.reader`)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from benchhand_contracts.models.flow.activation_schema import CheckId
from pydantic import ValidationError

from benchhand_core.record.evidence.built import (
    FULL_CHECK_BUNDLE,
    BundleKind,
    DigestRefusal,
    FileState,
    Packet,
    StaleBundle,
)
from benchhand_core.record.evidence.digest import (
    MANIFEST,
)
from benchhand_core.record.evidence.paths import (
    SEALED_ROOT,
)
from benchhand_core.record.evidence.reading.errors import (
    _bound,
    _bundle_folders,
    _checked_packet,
    _packet_invalid,
    _parsed_packet,
    _path_refusal,
    _result_bytes,
    _staged,
    _unsealed_member,
    _unsealed_spelling,
)
from benchhand_core.record.evidence.source import (
    FileSource,
)
from benchhand_core.record.finding import Finding
from benchhand_core.storage.inside import (
    PathOutsideRootError,
)
from benchhand_core.storage.legacy import (
    LegacyPathRefusedError,
)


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
