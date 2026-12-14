# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Trials in design/trials.yaml (spec 001, FR-073): each trial's revision and specimen must be bound to seals that
verify. The revision's manifest_sha256 must be the verified version digest of the trial's version, which binds
the build the revision names; its id needs only to be a well-formed revision, which the contract checks. The
specimen's bundle must verify, have the sha256 that made_from names and be bound to that same version. A trial
that cites a decision needs its readable record, and the file stays within the trial count and text length
limits. A finding names the trial by its id as the subject, and its pointer locates the field. It never quotes a
sha256, a path, a version or a decision id.

The seals come through TrialSeals. Two stated limits:
- Until bhn-sqtk serves seals from the verified reader, validate() passes UNSERVED_SEALS, which reads every seal
  as absent, so every trial is refused as trial.identity_unverified. That fails closed: a trial whose identity
  can't be verified never counts.
- No sealed manifest records a specimen id, so the rule binds the specimen by its bundle's digest and that
  bundle's version only. A trial that changes only specimen.id still verifies.

Trials are due before freeze as well as before issue, so validation can't tie revision.id to an issued
revision. A trial due before issue must name the exact revision being issued, flow.release_purpose.revision,
and the release step checks that (bhn-9fbb; FR-073, FR-057 as amended)."""

from __future__ import annotations

from collections.abc import Collection, Iterator
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from benchhand_contracts.models.record.trial_schema import Trial

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.model import Trials

# A fixed bound, not a setting: the most trials one record holds.
MAX_TRIALS = 1_000
# A fixed bound, not a setting: the longest conditions or observed text.
MAX_TEXT_LENGTH = 4_000

TRIALS = documents.TRIALS.path


@dataclass(frozen=True)
class VersionSeal:
    """A version whose sealed manifest verified, with its version digest."""

    sha256: str


@dataclass(frozen=True)
class BundleSeal:
    """A bundle whose seal verified: the sha256 of its manifest.json and the version digest it is bound to, None
    for a bundle bound to no version."""

    sha256: str
    version_manifest_sha256: str | None


class SealUnread(Enum):
    """Why a seal gave no verified sha256: there is none, or it failed verification."""

    absent = "absent"
    verification_failed = "verification_failed"


class TrialSeals(Protocol):
    """The seals the trial rule reads, each verified before it is returned."""

    def version_manifest(self, version: str) -> VersionSeal | SealUnread: ...

    def bundle_manifest(self, bundle: str) -> BundleSeal | SealUnread: ...


class _UnservedSeals:
    """No seal reader yet: every seal reads absent."""

    def version_manifest(self, version: str) -> VersionSeal | SealUnread:
        return SealUnread.absent

    def bundle_manifest(self, bundle: str) -> BundleSeal | SealUnread:
        return SealUnread.absent


UNSERVED_SEALS: TrialSeals = _UnservedSeals()  # STUB(bhn-sqtk): the verified reader serves TrialSeals


def _unread(index: int, trial_id: str, side: str, read: SealUnread, *at: str) -> Finding:
    location = pointer("trials", index, *at)
    if read is SealUnread.verification_failed:
        message = (
            f"the trial at trials/{index} binds its {side} to a seal that fails verification; "
            "a trial counts only on a seal that verifies"
        )
        code = "trial.seal_integrity"
    else:
        message = (
            f"the trial at trials/{index} binds its {side} to a seal that can't be read; "
            "a trial whose identity can't be verified never counts"
        )
        code = "trial.identity_unverified"
    return error(code, TRIALS, message, pointer=location, subject=trial_id)


def _unknown(code: str, index: int, trial_id: str, side: str, reason: str, *at: str) -> Finding:
    message = f"the trial at trials/{index} names {reason}; a trial of an unknown {side} never counts"
    location = pointer("trials", index, *at)
    return error(code, TRIALS, message, pointer=location, subject=trial_id)


def _revision_findings(index: int, trial: Trial, version: VersionSeal | SealUnread) -> Iterator[Finding]:
    if isinstance(version, SealUnread):
        yield _unread(index, trial.id, "revision", version, "revision")
    elif version.sha256 != trial.revision.manifest_sha256:
        reason = "a revision whose manifest_sha256 isn't the verified version digest of its version"
        yield _unknown(
            "trial.revision_unknown", index, trial.id, "revision", reason, "revision", "manifest_sha256"
        )


def _specimen_findings(
    index: int, trial: Trial, version: VersionSeal | SealUnread, seals: TrialSeals
) -> Iterator[Finding]:
    made_from = trial.specimen.made_from
    bundle = seals.bundle_manifest(made_from.bundle)
    if isinstance(bundle, SealUnread):
        yield _unread(index, trial.id, "specimen", bundle, "specimen", "made_from")
    elif bundle.sha256 != made_from.manifest_sha256:
        reason = "a specimen whose bundle manifest sha256 isn't the verified sha256 of that bundle"
        yield _unknown(
            "trial.specimen_unknown",
            index,
            trial.id,
            "specimen",
            reason,
            "specimen",
            "made_from",
            "manifest_sha256",
        )
    elif isinstance(version, VersionSeal) and bundle.version_manifest_sha256 != version.sha256:
        reason = "a specimen made from a bundle that isn't bound to the trial's version"
        yield _unknown(
            "trial.specimen_unknown", index, trial.id, "specimen", reason, "specimen", "made_from", "bundle"
        )


def _text_findings(index: int, trial: Trial) -> Iterator[Finding]:
    for name, text in (("conditions", trial.conditions), ("observed", trial.observed)):
        if len(text) > MAX_TEXT_LENGTH:
            message = (
                f"the trial at trials/{index} has {name} longer than {MAX_TEXT_LENGTH} characters, "
                "the limit trials.max_text_length"
            )
            location = pointer("trials", index, name)
            yield error("trial.text_too_long", TRIALS, message, pointer=location, subject=trial.id)


def _decision_findings(index: int, trial: Trial, decisions: Collection[str]) -> Iterator[Finding]:
    """A cited decision without a readable record. The message is fixed: it never names the decision id."""
    if trial.decision is not None and trial.decision not in decisions:
        message = (
            f"the trial cites a decision that has no readable record in {documents.DECISIONS_DIR}/; "
            "the pointer locates the citation"
        )
        location = pointer("trials", index, "decision")
        yield error("decision.reference", TRIALS, message, pointer=location, subject=trial.id)


def _duplicate_ids(trials: Trials) -> Iterator[Finding]:
    """One finding per trial id the file repeats, at its first repeat."""
    seen: set[str] = set()
    reported: set[str] = set()
    for index, trial in enumerate(trials.trials):
        if trial.id in seen and trial.id not in reported:
            reported.add(trial.id)
            message = f"the trial at trials/{index} repeats an earlier trial's id; each trial id appears once"
            location = pointer("trials", index, "id")
            yield error("trial.duplicate_id", TRIALS, message, pointer=location, subject=trial.id)
        seen.add(trial.id)


def _too_many(count: int) -> Finding:
    message = (
        f"the file holds {count} trials, more than {MAX_TRIALS}, the limit trials.max_trials; "
        "no trial in it is checked or counts"
    )
    return error("trial.too_many", TRIALS, message, pointer=pointer("trials"))


def check(trials: Trials, seals: TrialSeals, decisions: Collection[str]) -> list[Finding]:
    """The trial findings on a contract-valid design/trials.yaml, against `seals` and the ids of the record's
    readable `decisions`. A file past MAX_TRIALS gives one finding, and none of its trials is checked."""
    if len(trials.trials) > MAX_TRIALS:
        return [_too_many(len(trials.trials))]
    findings = list(_duplicate_ids(trials))
    for index, trial in enumerate(trials.trials):
        version = seals.version_manifest(trial.version)
        findings.extend(_revision_findings(index, trial, version))
        findings.extend(_specimen_findings(index, trial, version, seals))
        findings.extend(_text_findings(index, trial))
        findings.extend(_decision_findings(index, trial, decisions))
    return findings
