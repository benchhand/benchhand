# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/trials.py: a trial's revision and specimen are bound to seals that verify (spec 001, FR-073). Also
covered: design/trials.yaml read and saved against record/trial, and a requirement's verification.trial read against
record/requirements. Each trial binds its revision to the version digest of its version, and its specimen to a
sealed bundle bound to that version. A trial naming an unknown revision digest or specimen is refused. Until
bhn-sqtk serves seals, validate() reads every seal as absent and refuses every trial."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record import documents, store
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import Finding
from benchhand_core.record.model import Trials
from benchhand_core.record.rules import trials
from benchhand_core.record.rules.trials import BundleSeal, SealUnread, VersionSeal
from benchhand_core.record.store import read_record
from benchhand_core.record.validate import validate
from store_support import patch_store

VERSION_SHA = "a" * 64
OTHER_VERSION_SHA = "b" * 64
BUNDLE_SHA = "c" * 64
OTHER_BUNDLE_SHA = "d" * 64
BUNDLE = ".benchhand/sealed/drawings/v3/print-set"
SECRETS = (VERSION_SHA, OTHER_VERSION_SHA, BUNDLE_SHA, OTHER_BUNDLE_SHA, BUNDLE, "v3", "unit 1")


@dataclass
class FakeSeals:
    """Seals by version and bundle path; anything unlisted reads absent."""

    versions: dict[str, VersionSeal | SealUnread] = field(default_factory=dict)
    bundles: dict[str, BundleSeal | SealUnread] = field(default_factory=dict)

    def version_manifest(self, version: str) -> VersionSeal | SealUnread:
        return self.versions.get(version, SealUnread.absent)

    def bundle_manifest(self, bundle: str) -> BundleSeal | SealUnread:
        return self.bundles.get(bundle, SealUnread.absent)


def verified_seals(bound_to: str | None = VERSION_SHA) -> FakeSeals:
    return FakeSeals(
        versions={"v3": VersionSeal(VERSION_SHA)},
        bundles={BUNDLE: BundleSeal(BUNDLE_SHA, bound_to)},
    )


def trial(trial_id: str = "TRL-001", **changes: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": trial_id,
        "requirement": "REQ-001",
        "version": "v3",
        "revision": {"id": "A", "manifest_sha256": VERSION_SHA},
        "specimen": {"id": "unit 1", "made_from": {"bundle": BUNDLE, "manifest_sha256": BUNDLE_SHA}},
        "conditions": "11 N static load for 10 minutes",
        "observed": "no crack",
        "result": "pass",
    }
    return entry | changes


def write_trials(root: Path, *entries: dict[str, Any]) -> None:
    text = yaml.safe_dump({"trials": list(entries)}, sort_keys=False, allow_unicode=True)
    (root / "design/trials.yaml").write_text(text, encoding="utf-8")


def read_trials(root: Path) -> Trials:
    read = read_record(root)
    assert read.trials is not None
    return read.trials


def trial_findings(root: Path, seals: trials.TrialSeals) -> list[Finding]:
    return trials.check(read_trials(root), seals, ())


def assert_quotes_none(finding: Finding) -> None:
    """No serialized field of the finding holds a sha256, a path, a version or a specimen id."""
    serialized = finding.model_dump_json()
    for value in SECRETS:
        assert value not in serialized, value


def test_a_trial_whose_revision_and_specimen_verify_gives_no_finding(lamp_arm: Path) -> None:
    write_trials(lamp_arm, trial())
    assert trial_findings(lamp_arm, verified_seals()) == []


def test_a_trial_naming_an_unknown_revision_is_refused(lamp_arm: Path) -> None:
    write_trials(lamp_arm, trial(revision={"id": "A", "manifest_sha256": OTHER_VERSION_SHA}))
    [finding] = trial_findings(lamp_arm, verified_seals())
    assert (finding.code, finding.severity.value, finding.path, finding.pointer, finding.subject) == (
        "trial.revision_unknown",
        "error",
        "design/trials.yaml",
        "/trials/0/revision/manifest_sha256",
        "TRL-001",
    )
    assert_quotes_none(finding)


def test_a_trial_naming_an_unknown_specimen_is_refused(lamp_arm: Path) -> None:
    made_from = {"bundle": BUNDLE, "manifest_sha256": OTHER_BUNDLE_SHA}
    write_trials(lamp_arm, trial(specimen={"id": "unit 1", "made_from": made_from}))
    [finding] = trial_findings(lamp_arm, verified_seals())
    assert (finding.code, finding.pointer, finding.subject) == (
        "trial.specimen_unknown",
        "/trials/0/specimen/made_from/manifest_sha256",
        "TRL-001",
    )
    assert_quotes_none(finding)


@pytest.mark.parametrize("bound_to", [OTHER_VERSION_SHA, None], ids=["another version", "no version"])
def test_a_specimen_made_from_a_bundle_bound_to_another_version_is_refused(
    lamp_arm: Path, bound_to: str | None
) -> None:
    write_trials(lamp_arm, trial())
    [finding] = trial_findings(lamp_arm, verified_seals(bound_to))
    assert (finding.code, finding.pointer) == (
        "trial.specimen_unknown",
        "/trials/0/specimen/made_from/bundle",
    )
    assert "isn't bound to the trial's version" in finding.message
    assert_quotes_none(finding)


def test_a_seal_that_fails_verification_is_an_integrity_error_not_unverified(lamp_arm: Path) -> None:
    write_trials(lamp_arm, trial())
    seals = FakeSeals(
        versions={"v3": SealUnread.verification_failed},
        bundles={BUNDLE: SealUnread.verification_failed},
    )
    findings = trial_findings(lamp_arm, seals)
    assert [(f.code, f.severity.value, f.pointer) for f in findings] == [
        ("trial.seal_integrity", "error", "/trials/0/revision"),
        ("trial.seal_integrity", "error", "/trials/0/specimen/made_from"),
    ]
    for finding in findings:
        assert_quotes_none(finding)


def test_an_absent_seal_refuses_the_trial_as_unverified(lamp_arm: Path) -> None:
    write_trials(lamp_arm, trial())
    findings = trial_findings(lamp_arm, FakeSeals(versions={"v3": VersionSeal(VERSION_SHA)}))
    assert [(f.code, f.severity.value, f.pointer) for f in findings] == [
        ("trial.identity_unverified", "error", "/trials/0/specimen/made_from"),
    ]


def test_a_repeated_trial_id_is_one_finding_at_its_first_repeat(lamp_arm: Path) -> None:
    write_trials(lamp_arm, trial(), trial("TRL-002"), trial(), trial())
    [finding] = trial_findings(lamp_arm, verified_seals())
    assert (finding.code, finding.pointer, finding.subject) == (
        "trial.duplicate_id",
        "/trials/2/id",
        "TRL-001",
    )


def test_validate_refuses_every_trial_until_seals_are_served(lamp_arm: Path) -> None:
    # The stated limit: UNSERVED_SEALS reads every seal as absent, so no trial counts (STUB(bhn-sqtk)).
    write_trials(lamp_arm, trial(), trial("TRL-002"))
    findings = [f for f in validate(lamp_arm) if f.code.startswith("trial.")]
    assert [(f.code, f.severity.value, f.subject, f.pointer) for f in findings] == [
        ("trial.identity_unverified", "error", "TRL-001", "/trials/0/revision"),
        ("trial.identity_unverified", "error", "TRL-001", "/trials/0/specimen/made_from"),
        ("trial.identity_unverified", "error", "TRL-002", "/trials/1/revision"),
        ("trial.identity_unverified", "error", "TRL-002", "/trials/1/specimen/made_from"),
    ]


def test_without_trials_yaml_validate_gives_no_trial_finding(lamp_arm: Path) -> None:
    assert not (lamp_arm / "design/trials.yaml").exists()
    assert read_record(lamp_arm).trials is None
    assert [f for f in validate(lamp_arm) if f.code.startswith("trial.")] == []


@pytest.mark.parametrize(
    "changes",
    [
        {"specimen": {"id": " ", "made_from": {"bundle": BUNDLE, "manifest_sha256": BUNDLE_SHA}}},
        {"specimen": {"id": "unit 1", "made_from": {"bundle": BUNDLE}}},
        {"revision": {"id": "A"}},
        {"revision": {"id": "I", "manifest_sha256": VERSION_SHA}},
        {"result": "passed"},
    ],
    ids=["blank specimen", "specimen without sha256", "revision without sha256", "not a revision", "result"],
)
def test_a_trial_that_breaks_record_trial_is_a_contract_finding(
    lamp_arm: Path, changes: dict[str, Any]
) -> None:
    write_trials(lamp_arm, trial(**changes))
    read = read_record(lamp_arm)
    assert read.trials is None
    assert [error.path for error in read.errors] == ["design/trials.yaml"]


@pytest.mark.parametrize("missing", ["revision", "specimen", "conditions", "observed"])
def test_a_trial_without_a_required_field_is_a_contract_finding(lamp_arm: Path, missing: str) -> None:
    entry = trial()
    del entry[missing]
    write_trials(lamp_arm, entry)
    read = read_record(lamp_arm)
    assert read.trials is None
    assert [error.path for error in read.errors] == ["design/trials.yaml"]


def test_a_trial_citing_a_missing_decision_names_the_trial_and_not_the_decision(lamp_arm: Path) -> None:
    write_trials(lamp_arm, trial(), trial("TRL-002", decision="DR-999"))
    [finding] = [
        f for f in validate(lamp_arm) if f.path == "design/trials.yaml" and f.code.startswith("decision.")
    ]
    assert (finding.code, finding.severity.value, finding.pointer, finding.subject) == (
        "decision.reference",
        "error",
        "/trials/1/decision",
        "TRL-002",
    )
    assert "DR-999" not in finding.model_dump_json()


def test_a_trial_citing_a_readable_decision_gives_no_decision_finding(lamp_arm: Path) -> None:
    write_trials(lamp_arm, trial(decision="DR-004"))
    assert trials.check(read_trials(lamp_arm), verified_seals(), {"DR-004"}) == []


def test_the_revision_id_is_not_matched_at_validate_time(lamp_arm: Path) -> None:
    # Trials are due before freeze too, before any revision is issued. The release step matches revision.id to
    # flow.release_purpose.revision for a trial due before issue (bhn-9fbb), so any well-formed id verifies here.
    write_trials(lamp_arm, trial(revision={"id": "X2", "manifest_sha256": VERSION_SHA}))
    assert trial_findings(lamp_arm, verified_seals()) == []


@pytest.mark.parametrize("name", ["conditions", "observed"])
def test_a_text_past_the_length_limit_is_refused_and_one_at_it_is_not(lamp_arm: Path, name: str) -> None:
    write_trials(lamp_arm, trial(**{name: "x" * trials.MAX_TEXT_LENGTH}))
    assert trial_findings(lamp_arm, verified_seals()) == []
    write_trials(lamp_arm, trial(**{name: "x" * (trials.MAX_TEXT_LENGTH + 1)}))
    [finding] = trial_findings(lamp_arm, verified_seals())
    assert (finding.code, finding.pointer, finding.subject) == (
        "trial.text_too_long",
        f"/trials/0/{name}",
        "TRL-001",
    )


def test_a_file_past_the_trial_count_limit_is_one_finding_and_no_trial_is_checked(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(trials, "MAX_TRIALS", 2)
    write_trials(lamp_arm, trial(), trial("TRL-002"), trial())
    [finding] = trial_findings(lamp_arm, verified_seals())
    assert (finding.code, finding.pointer) == ("trial.too_many", "/trials")
    write_trials(lamp_arm, trial(), trial("TRL-002"))
    assert trial_findings(lamp_arm, verified_seals()) == []


def test_a_folder_at_trials_yaml_is_refused_as_not_a_regular_file_with_no_host_path(lamp_arm: Path) -> None:
    (lamp_arm / "design/trials.yaml").mkdir()
    read = read_record(lamp_arm)
    assert read.trials is None
    [refusal] = [error for error in read.errors if error.path == "design/trials.yaml"]
    [finding] = refusal.findings()
    assert finding.code == "record.unreadable"
    assert finding.message == "cannot be read: it is not a regular file"
    assert str(lamp_arm) not in finding.model_dump_json()


def trials_model(observed: str = "no crack") -> Trials:
    return Trials.model_validate({"trials": [trial(observed=observed)]})


def test_save_document_creates_trials_yaml_with_the_new_document_mode(lamp_arm: Path) -> None:
    store.save_document(lamp_arm, documents.TRIALS, trials_model())
    assert stat.S_IMODE((lamp_arm / "design/trials.yaml").stat().st_mode) == store.NEW_DOCUMENT_MODE
    assert read_trials(lamp_arm) == trials_model()


def test_save_record_replaces_trials_yaml_and_keeps_its_mode(lamp_arm: Path) -> None:
    store.save_document(lamp_arm, documents.TRIALS, trials_model())
    target = lamp_arm / "design/trials.yaml"
    target.chmod(0o640)
    record = store.load_record(lamp_arm)
    record.trials = trials_model("a hairline crack at the clip root")
    store.save_record(lamp_arm, record)
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert read_trials(lamp_arm) == trials_model("a hairline crack at the clip root")


@pytest.mark.parametrize("bulk", [False, True], ids=["save_document", "save_record"])
def test_a_trials_yaml_linked_outside_the_root_is_refused_and_left_alone(
    lamp_arm: Path, tmp_path: Path, bulk: bool
) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_text("trials: []\n", encoding="utf-8")
    record = store.load_record(lamp_arm)
    (lamp_arm / "design/trials.yaml").symlink_to(outside)
    with pytest.raises(RecordError) as refused:
        if bulk:
            record.trials = trials_model()
            store.save_record(lamp_arm, record)
        else:
            store.save_document(lamp_arm, documents.TRIALS, trials_model())
    assert refused.value.code == "record.path_refused"
    assert outside.read_text(encoding="utf-8") == "trials: []\n"
    assert os.path.islink(lamp_arm / "design/trials.yaml")


@pytest.mark.parametrize("bulk", [False, True], ids=["save_document", "save_record"])
def test_a_linked_trials_yaml_with_unchanged_contents_is_refused_and_not_read(
    lamp_arm: Path, tmp_path: Path, bulk: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The file outside states exactly what the save would write, so a compare-before-write would skip the write
    # and never reach the link refusal.
    target = lamp_arm / "design/trials.yaml"
    store.save_document(lamp_arm, documents.TRIALS, trials_model())
    outside = tmp_path / "outside.yaml"
    target.rename(outside)
    record = store.load_record(lamp_arm)
    record.trials = trials_model()
    target.symlink_to(outside)
    reads: list[str] = []
    read_text = store.read_text

    def spy(root: Path, path: str) -> str:
        reads.append(path)
        return read_text(root, path)

    patch_store(monkeypatch, "read_text", spy)
    before = outside.read_bytes()
    with pytest.raises(RecordError) as refused:
        if bulk:
            store.save_record(lamp_arm, record)
        else:
            store.save_document(lamp_arm, documents.TRIALS, trials_model())
    assert refused.value.code == "record.path_refused"
    assert documents.TRIALS.path not in reads
    assert outside.read_bytes() == before
    assert target.is_symlink()


def set_trial_due(root: Path, due: str) -> None:
    file = root / "design/requirements.yaml"
    requirements = yaml.safe_load(file.read_text(encoding="utf-8"))
    requirements["requirements"][0]["verification"]["trial"] = due
    file.write_text(yaml.safe_dump(requirements, sort_keys=False, allow_unicode=True), encoding="utf-8")


@pytest.mark.parametrize("due", ["freeze", "issue"])
def test_a_requirement_names_the_commitment_its_trial_is_due_before(lamp_arm: Path, due: str) -> None:
    set_trial_due(lamp_arm, due)
    read = read_record(lamp_arm)
    assert read.requirements is not None
    assert read.requirements.requirements[0].verification.trial is not None
    assert read.requirements.requirements[0].verification.trial.value == due


def test_a_trial_due_before_anything_but_freeze_or_issue_is_a_contract_finding(lamp_arm: Path) -> None:
    set_trial_due(lamp_arm, "release")
    read = read_record(lamp_arm)
    assert read.requirements is None
    assert [error.path for error in read.errors] == ["design/requirements.yaml"]
