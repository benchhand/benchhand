# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The opt-in migration to the hybrid profile and its preview (spec 001, FR-075; US14), and the basis items it
binds (FR-068, FR-069), on a copy of the lamp-arm record with legacy gate decisions added."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime
import hashlib
import shutil
import subprocess
import sys
from collections.abc import Iterator, Sequence
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.flow.activation_schema import CommitmentFacts
from benchhand_contracts.models.flow.flow_schema import ApprovalScope, ApprovedItem, ApprovedItemKind
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import (
    AcceptanceScope,
    Approval,
    Channel,
    CommitmentKind,
    DesignDecision,
    GateDecision,
    MigratedGate,
    RecheckScope,
    Status,
    Status1,
)
from benchhand_contracts.models.record.product_schema import BasisItem, Commitment
from benchhand_core.flow import boundary as boundary_module
from benchhand_core.flow import decisions
from benchhand_core.flow import migration as migration_module
from benchhand_core.flow.basis import approach_items, brief_items
from benchhand_core.flow.boundary import CONFLICT, WriteBoundary
from benchhand_core.flow.decisions import DecisionUpdate, RecordStoreDecisionWriter, update_decision
from benchhand_core.flow.findings import MIGRATED_GATE
from benchhand_core.flow.migration import (
    HYBRID,
    INVALID_RESULT,
    MOVED,
    NOT_AVAILABLE,
    OTHER_PROFILE,
    OTHER_PROJECT,
    PREVIEW_CHANGED,
    SECTION_NOT_AVAILABLE,
    TRACE_UNGATED,
    JudgedCommitments,
    KeptGate,
    MigrationPreview,
    PreviewStatus,
    migrate,
    preview,
)
from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.gateflow.definition import Flow
from benchhand_core.record import documents
from benchhand_core.record.model import Decision, Record
from benchhand_core.record.rules import commitments as commitment_rules
from benchhand_core.record.store import read_decision, render_new_decision, save_decision
from benchhand_core.storage import lock as lock_module
from process_support import expect_line
from record_support import convert

from flow.legacy_loader import load_flow

from .conftest import LAMP_ARM_HW, SyntaxOnlyCel, shipped_rule_lists
from .test_flow_write import crash

PRODUCT = documents.PRODUCT.path
TODAY = datetime.date(2026, 12, 2)
SEALED = (BasisItem(item=".benchhand/sealed/v1/manifest.json", sha256="a" * 64),)
OWNER = Approval(channel=Channel.chat, by="A. Owner", quote="Yes, go on.")


@pytest.fixture(scope="module")
def hybrid() -> Flow:
    """The shipped hybrid profile, the migration's target."""
    source = (files("benchhand_core.flow") / "data" / "hybrid.yaml").read_bytes()
    load = load_flow(source, cel=SyntaxOnlyCel(), rule_lists=shipped_rule_lists())
    assert load.flow is not None, load.issues
    return load.flow.flow


def _gate(key: str, gate: str, stage: Stage, status: Status, version: str = "v1", **fields: Any) -> Decision:
    if status is Status.approved:
        fields["approval"] = OWNER
    front = GateDecision(
        id=key, kind="gate", title=f"The {gate} gate", date="2026-11-20", status=status, gate=gate,
        stage=stage, version=version, **fields,
    )  # fmt: skip
    return Decision(slug=f"{gate.replace('_', '-')}-gate", front=front, body="A legacy gate decision.\n")


# The legacy gate decisions the record gets, after lamp-arm's own DR-001 to DR-005 and DR-010 (all design).
LEGACY_GATES = (
    _gate("DR-011", "intent", Stage.intent, Status.approved),  # the INTENT route: never the brief
    _gate("DR-012", "layout_freeze", Stage.layout, Status.provisional),
    _gate("DR-013", "layout_freeze", Stage.layout, Status.approved, supersedes=["DR-012"]),  # the approach
    _gate("DR-014", "parts", Stage.parts, Status.approved),  # no commitment
    _gate("DR-015", "design_freeze", Stage.design_freeze, Status.approved),  # the freeze
    _gate("DR-016", "release", Stage.release, Status.approved),  # the issue, withdrawn by DR-017
    _gate("DR-017", "release", Stage.release, Status.void, supersedes=["DR-016"]),
)


@pytest.fixture
def legacy(lamp_arm: Path) -> Path:
    """The lamp-arm record under the legacy profile, with the legacy gate decisions."""
    for decision in LEGACY_GATES:
        save_decision(lamp_arm, decision)
    return lamp_arm


@dataclasses.dataclass
class Facts:
    """A `MigrationFacts` over synthetic facts: the record as every version's snapshot, and each commitment's
    state as FR-069 derives it for a commitment that no owner decision scopes. A field set to None is a fact the
    provider can't supply."""

    snapshot: Record | None
    sealed: tuple[BasisItem, ...] | None = SEALED
    failed: tuple[str, ...] | None = ("v1",)
    expected: tuple[str, ...] | None = ("sweep.full",)
    states: bool = True
    calls_migrated_current: bool = False
    gate_versions: dict[str, str] = dataclasses.field(default_factory=dict)

    def migrated_gate_version(self, decision: str) -> str | None:
        return self.gate_versions.get(decision)

    def version_record(self, version: str) -> Record | None:
        return self.snapshot

    def sealed_basis(self, kind: CommitmentKind, version: str) -> Sequence[BasisItem] | None:
        return self.sealed

    def commitment_states(self, commitments: Sequence[Commitment]) -> JudgedCommitments | None:
        if not self.states:
            return None
        return JudgedCommitments("v1", tuple(self._state(commitment) for commitment in commitments))

    def _state(self, commitment: Commitment) -> CommitmentFacts:
        current = self.calls_migrated_current
        return CommitmentFacts(
            kind=commitment.kind, version=commitment.version, decision=commitment.decision, current=current,
            stale=False, unconfirmed=not current, changed_count=0,
        )  # fmt: skip

    def failed_versions(self) -> Sequence[str] | None:
        return self.failed

    def newly_expected_checks(self) -> Sequence[str] | None:
        return self.expected


def facts_of(root: Path, **fields: Any) -> Facts:
    fields.setdefault("snapshot", read_evaluation_record(root).record)
    return Facts(**fields)


def boundary(root: Path) -> WriteBoundary:
    return WriteBoundary(root, RecordStoreDecisionWriter())


def files_under(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def record_files(root: Path) -> dict[str, bytes]:
    return {path: data for path, data in files_under(root).items() if path.startswith("design/")}


def product_flow(root: Path) -> dict:
    return yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))["flow"]


OWNER_NAME = "A. Owner"


def set_owner(root: Path) -> None:
    """Name the project owner in product.yaml, as a top-level key."""
    text = (root / PRODUCT).read_text(encoding="utf-8")
    (root / PRODUCT).write_text(f"{text.rstrip()}\nowner: {OWNER_NAME}\n", encoding="utf-8")


def test_the_preview_writes_nothing_and_migrates_only_the_commitment_approvals(
    legacy: Path, hybrid: Flow
) -> None:
    before = files_under(legacy)
    shown = preview(legacy, hybrid, facts_of(legacy))
    assert files_under(legacy) == before
    assert shown.status is PreviewStatus.ready and shown.findings == ()
    commitments = shown.commitments
    assert isinstance(commitments, tuple)
    # The approach and the freeze, each naming its legacy approval as its decision and its provenance. No brief
    # (INTENT never becomes one), and the withdrawn release approval gives no issue.
    assert [(c.kind, c.version, c.decision, c.migrated_from) for c in commitments] == [
        (CommitmentKind.approach, "v1", "DR-013", "DR-013"),
        (CommitmentKind.freeze, "v1", "DR-015", "DR-015"),
    ]
    assert shown.kept == (
        KeptGate("DR-011", "intent"),
        KeptGate("DR-012", "layout_freeze"),
        KeptGate("DR-014", "parts"),
        KeptGate("DR-016", "release"),
        KeptGate("DR-017", "release"),
    )
    assert commitments[1].basis == list(SEALED)
    states = shown.states
    assert isinstance(states, JudgedCommitments)
    assert all(state.unconfirmed and not state.current for state in states.states)
    assert shown.phase != NOT_AVAILABLE and shown.phase.id == "choose"  # type: ignore[union-attr]
    assert (shown.failed_versions, shown.expected_checks) == (("v1",), ("sweep.full",))
    # Every accepted lamp-arm design decision names no acceptance scope; DR-003 is superseded, so it accepts nothing.
    assert shown.unscoped_acceptances == ("DR-001", "DR-002", "DR-004", "DR-005", "DR-010")


def test_the_approach_and_brief_bind_each_named_item_on_its_own(lamp_arm: Path) -> None:
    record = read_evaluation_record(lamp_arm).record
    assert record is not None
    approach = {item.item: item.sha256 for item in approach_items(record)}
    interfaces = [i.id for i in record.interfaces.interfaces]
    assert list(approach)[0] == "variant:chosen"
    assert {f"interface:{i}" for i in interfaces} <= set(approach)
    brief = {item.item: item.sha256 for item in brief_items(record)}

    # A change to one interface changes that item only; a verification plan changes its item, not the requirement.
    changed = dataclasses.replace(record, interfaces=record.interfaces.model_copy(deep=True))
    changed.interfaces.interfaces[0].description = "a changed interface"  # type: ignore[attr-defined]
    moved = {item.item: item.sha256 for item in approach_items(changed)}
    assert {name for name in approach if approach[name] != moved[name]} == {f"interface:{interfaces[0]}"}
    first = record.requirements.requirements[0]
    replanned = dataclasses.replace(record, requirements=record.requirements.model_copy(deep=True))
    replanned.requirements.requirements[0].verification.criteria = "a changed plan"  # type: ignore[attr-defined]
    after = {item.item: item.sha256 for item in brief_items(replanned)}
    assert {name for name in brief if brief[name] != after[name]} == {f"verification:{first.id}"}


# Each approved item kind with an id, in a gate decision's scope: the brief's requirements and verification plans,
# the approach's chosen variant and candidate scores, and the five original kinds, of which only interface is in a
# basis (spec 012, FR-058 and FR-060).
# lamp-arm's selection has no candidates yet, so the scope names one the record doesn't hold.
CANDIDATE = "arm_a"
SCOPE_KINDS = (
    "requirement",
    "verification",
    "variant",
    "scores",
    "concept",
    "envelope",
    "interface",
    "joint",
    "part",
)


def _approved_scope(record: Record) -> tuple[ApprovalScope, dict[str, str]]:
    """A scope of one item of each kind, each fingerprint unlike the record's, and those fingerprints by name."""
    requirement = record.requirements.requirements[0].id  # type: ignore[attr-defined]
    ids = {"requirement": requirement, "verification": requirement, "variant": "chosen", "scores": CANDIDATE}
    ids |= {"interface": record.interfaces.interfaces[0].id}  # type: ignore[attr-defined]
    ids |= {"concept": "C1", "envelope": "LA-0001", "joint": "J1", "part": "LA-0001"}
    items = [
        ApprovedItem(
            kind=ApprovedItemKind(kind), id=ids[kind],
            fingerprint=hashlib.sha256(f"approved {kind}:{ids[kind]}".encode()).hexdigest(),
        )
        for kind in SCOPE_KINDS
    ]  # fmt: skip
    return ApprovalScope(items=items), {f"{i.kind.value}:{i.id}": i.fingerprint for i in items}


def test_migrate_writes_each_commitment_basis_from_its_gate_decision_scope(
    lamp_arm: Path, hybrid: Flow
) -> None:
    record = read_evaluation_record(lamp_arm).record
    assert record is not None
    scope, approved = _approved_scope(record)
    save_decision(lamp_arm, _gate("DR-011", "brief", Stage.specify, Status.approved, scope=scope))
    save_decision(lamp_arm, _gate("DR-012", "layout_freeze", Stage.layout, Status.approved, scope=scope))
    save_decision(lamp_arm, _gate("DR-013", "layout_freeze", Stage.layout, Status.approved, version="v2"))
    facts = facts_of(lamp_arm)
    outcome = migrate(boundary(lamp_arm), hybrid, facts, preview(lamp_arm, hybrid, facts), today=TODAY)
    assert outcome.written and outcome.findings == ()
    written = {c["decision"]: c for c in product_flow(lamp_arm)["commitments"]}
    requirement = record.requirements.requirements[0].id  # type: ignore[attr-defined]
    interface = record.interfaces.interfaces[0].id  # type: ignore[attr-defined]
    brief = [f"requirement:{requirement}", f"verification:{requirement}"]
    approach = ["variant:chosen", f"scores:{CANDIDATE}", f"interface:{interface}"]
    # A scoped approval stores its scope's fingerprints exactly, none of them the record's; no other kind is in it.
    assert written["DR-011"]["basis"] == [{"item": name, "sha256": approved[name]} for name in brief]
    assert written["DR-012"]["basis"] == [{"item": name, "sha256": approved[name]} for name in approach]
    snapshot = {item.item: item.sha256 for item in (*brief_items(record), *approach_items(record))}
    assert all(snapshot.get(name) != approved[name] for name in (*brief, *approach))
    # Only an unscoped legacy approval takes its basis from the version's record.
    assert written["DR-013"]["basis"] == [item.model_dump(mode="json") for item in approach_items(record)]


# Each fact the provider can't supply, by the preview section it leaves not available. A sealed basis that names
# one file twice isn't a basis (each item once), so it is not available either, and nor is a gate decision's scope
# that names a candidate by an id no basis item takes (`scope`, the scope of an added approach approval). The
# scope gives a valid basis item first, so a migration that skips the bad item and keeps the rest would pass.
UNAVAILABLE = {
    "no snapshot": ("commitments", {"snapshot": None}),
    "no sealed files": ("commitments", {"sealed": None}),
    "a sealed file twice": ("commitments", {"sealed": (*SEALED, *SEALED)}),
    "a scope item no basis takes": (
        "commitments",
        {
            "scope": ApprovalScope(
                items=[
                    ApprovedItem(
                        kind=ApprovedItemKind.variant, id="chosen", fingerprint="a" * 64
                    ),  # a basis item
                    ApprovedItem(kind=ApprovedItemKind.scores, id="C-A", fingerprint="b" * 64),
                ]
            )
        },
    ),
    "no states": ("states", {"states": False}),
    "no failed versions": ("failed_versions", {"failed": None}),
    "no expected checks": ("expected_checks", {"expected": None}),
}


@pytest.mark.parametrize("case", sorted(UNAVAILABLE))
def test_a_section_the_facts_cant_supply_is_not_available_and_migrate_refuses(
    legacy: Path, hybrid: Flow, case: str
) -> None:
    section, fields = UNAVAILABLE[case]
    fields = dict(fields)
    scope = fields.pop("scope", None)
    if scope is not None:
        save_decision(
            legacy, _gate("DR-018", "layout_freeze", Stage.layout, Status.approved, "v2", scope=scope)
        )
    facts = facts_of(legacy, **fields)
    shown = preview(legacy, hybrid, facts)  # it raises for none of them
    assert getattr(shown, section) is NOT_AVAILABLE  # never an empty list
    assert shown.status is PreviewStatus.incomplete
    assert SECTION_NOT_AVAILABLE in {finding.code for finding in shown.findings}
    before = files_under(legacy)
    outcome = migrate(boundary(legacy), hybrid, facts, shown, today=TODAY)
    assert not outcome.written and outcome.write is None
    assert SECTION_NOT_AVAILABLE in {finding.code for finding in outcome.findings}
    assert record_files(legacy) == {k: v for k, v in before.items() if k.startswith("design/")}


def test_a_state_that_calls_a_migrated_commitment_current_is_not_available(
    legacy: Path, hybrid: Flow
) -> None:
    shown = preview(legacy, hybrid, facts_of(legacy, calls_migrated_current=True))
    assert shown.states is NOT_AVAILABLE and shown.phase is NOT_AVAILABLE
    assert shown.status is PreviewStatus.incomplete


def test_migrate_writes_one_decision_and_the_profile_and_backfills_no_consent(
    legacy: Path, hybrid: Flow
) -> None:
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    before = record_files(legacy)
    outcome = migrate(boundary(legacy), hybrid, facts, shown, today=TODAY)
    assert outcome.written and outcome.findings == ()
    assert outcome.write is not None and outcome.write.decision_id == "DR-018"
    after = record_files(legacy)
    new = sorted(set(after) - set(before))
    assert len(new) == 1 and new[0].startswith(f"{documents.DECISIONS_DIR}/DR-018-")
    # Only product.yaml and the decision index changed: every legacy decision, an acceptance with no scope
    # included, keeps its bytes.
    assert {path for path in before if after[path] != before[path]} == {
        PRODUCT,
        f"{documents.DECISIONS_DIR}/index.md",
    }
    assert (
        f"| [DR-018]({new[0].rsplit('/', 1)[1]}) |" in after[f"{documents.DECISIONS_DIR}/index.md"].decode()
    )
    flow = product_flow(legacy)
    assert flow["definition"] == {"id": HYBRID.id, "revision": HYBRID.revision}
    assert isinstance(shown.commitments, tuple)
    assert flow["commitments"] == [c.model_dump(mode="json", exclude_none=True) for c in shown.commitments]
    front = read_decision(legacy, new[0].rsplit("/", 1)[1]).front
    assert isinstance(front, DesignDecision) and front.status is Status1.accepted
    assert (front.accepts, front.confirms) == (None, None)  # it confirms and accepts nothing
    assert not (legacy / ".benchhand/flow").exists()  # the write is a record transaction, not a flow commit


def test_running_the_migration_twice_writes_nothing_the_second_time(legacy: Path, hybrid: Flow) -> None:
    facts = facts_of(legacy)
    first = migrate(boundary(legacy), hybrid, facts, preview(legacy, hybrid, facts), today=TODAY)
    assert first.written
    before = files_under(legacy)
    again = preview(legacy, hybrid, facts_of(legacy))
    assert again.status is PreviewStatus.migrated and again.findings == ()
    second = migrate(boundary(legacy), hybrid, facts_of(legacy), again, today=TODAY)
    assert second.write is None and second.findings == ()
    assert files_under(legacy) == before


def test_migrate_refuses_a_preview_the_record_no_longer_gives(legacy: Path, hybrid: Flow) -> None:
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    save_decision(legacy, _gate("DR-018", "layout_freeze", Stage.layout, Status.approved, version="v2"))
    before = files_under(legacy)
    outcome = migrate(boundary(legacy), hybrid, facts, shown, today=TODAY)
    assert outcome.write is None and [f.code for f in outcome.findings] == [PREVIEW_CHANGED]
    assert files_under(legacy) == before
    assert isinstance(outcome.preview.commitments, tuple) and len(outcome.preview.commitments) == 3


def test_a_record_under_another_profile_is_refused(legacy: Path, hybrid: Flow) -> None:
    text = (legacy / PRODUCT).read_text(encoding="utf-8")
    (legacy / PRODUCT).write_text(
        text.replace(
            "  recheck_from: layout\n", "  recheck_from: layout\n  definition: {id: hybrid, revision: 2}\n"
        ),
        encoding="utf-8",
    )
    shown = preview(legacy, hybrid, facts_of(legacy))
    assert shown.status is PreviewStatus.refused
    assert [f.code for f in shown.findings] == [OTHER_PROFILE]
    assert all("revision" not in f.message and "hybrid" not in f.message for f in shown.findings)


def test_a_preview_judged_ready_compares_equal_to_itself(legacy: Path, hybrid: Flow) -> None:
    """migrate compares the preview it judges with the one its caller showed, so two reads of one record give
    equal previews."""
    facts = facts_of(legacy)
    first: MigrationPreview = preview(legacy, hybrid, facts)
    assert preview(legacy, hybrid, facts) == first


def test_a_commitment_the_record_holds_stays_and_its_approval_migrates_once(
    legacy: Path, hybrid: Flow
) -> None:
    held = Commitment(
        kind=CommitmentKind.approach,
        version="v1",
        decision="DR-013",
        basis=list(SEALED),
        migrated_from="DR-013",
    )
    flow = product_flow(legacy)
    text = (legacy / PRODUCT).read_text(encoding="utf-8")
    entry = yaml.safe_dump(
        {"commitments": [held.model_dump(mode="json", exclude_none=True)]}, sort_keys=False
    )
    indented = "".join(f"  {line}\n" for line in entry.splitlines())
    marker = f"  recheck_from: {flow['recheck_from']}\n"
    (legacy / PRODUCT).write_text(text.replace(marker, marker + indented, 1), encoding="utf-8")
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    assert isinstance(shown.commitments, tuple)
    assert [c.decision for c in shown.commitments] == ["DR-015"]  # DR-013 is a commitment already
    assert isinstance(shown.states, JudgedCommitments) and len(shown.states.states) == 2
    assert migrate(boundary(legacy), hybrid, facts, shown, today=TODAY).written
    assert [c["decision"] for c in product_flow(legacy)["commitments"]] == ["DR-013", "DR-015"]


@dataclasses.dataclass
class CurrentFor(Facts):
    """Facts that call the commitment citing `decision` current, and every other one unconfirmed."""

    decision: str = ""

    def _state(self, commitment: Commitment) -> CommitmentFacts:
        current = commitment.decision == self.decision
        return CommitmentFacts(
            kind=commitment.kind, version=commitment.version, decision=commitment.decision, current=current,
            stale=False, unconfirmed=not current, changed_count=0,
        )  # fmt: skip


def _hold(root: Path, held: Commitment) -> None:
    """Put `held` into product.yaml's flow.commitments by hand, as a person could."""
    flow = product_flow(root)
    text = (root / PRODUCT).read_text(encoding="utf-8")
    entry = yaml.safe_dump(
        {"commitments": [held.model_dump(mode="json", exclude_none=True)]}, sort_keys=False
    )
    indented = "".join(f"  {line}\n" for line in entry.splitlines())
    marker = f"  recheck_from: {flow['recheck_from']}\n"
    (root / PRODUCT).write_text(text.replace(marker, marker + indented, 1), encoding="utf-8")


@pytest.mark.parametrize(
    ("cited", "counted"),
    [
        pytest.param("DR-013", True, id="an approved gate"),
        pytest.param("DR-018", False, id="a recheck record"),
    ],
)
def test_a_stored_commitment_counts_as_current_only_when_its_decision_approves(
    legacy: Path, hybrid: Flow, cited: str, counted: bool
) -> None:
    """bhn-mol-g7o.18 r2: a stored commitment that cites a recheck record is never current, whatever the facts say:
    the migration judges it through the check record validation reports `decision.not_approving` by."""
    scope = RecheckScope(from_=Stage.layout, to=Stage.specify, impact="c" * 64)
    save_decision(
        legacy, _design("DR-018", Status1.accepted, recheck=scope, decision_makers=["benchhand flow engine"])
    )
    _hold(legacy, Commitment(kind=CommitmentKind.approach, version="v1", decision=cited, basis=list(SEALED)))
    shown = preview(legacy, hybrid, CurrentFor(read_evaluation_record(legacy).record, decision=cited))
    if counted:
        assert isinstance(shown.states, JudgedCommitments) and shown.states.states[0].current
        assert shown.status is PreviewStatus.ready
    else:
        assert shown.states is NOT_AVAILABLE and shown.phase is NOT_AVAILABLE
        assert shown.status is PreviewStatus.incomplete


def _design(key: str, status: Status1, **fields: Any) -> Decision:
    front = DesignDecision(
        id=key, kind="design", title=f"Design decision {key}", date="2026-11-21", status=status, **fields
    )
    return Decision(slug="a-design-decision", front=front, body="A legacy design decision.\n")


def test_the_unscoped_acceptances_come_from_the_decision_records(legacy: Path, hybrid: Flow) -> None:
    """No provider supplies them, no heuristic picks them, and apply doesn't wait on them (ruling G4, Q2)."""
    set_owner(legacy)
    scope = AcceptanceScope(
        requirement="REQ-001", obligation="sweep@REQ-001", version="v1", bundle=".benchhand/sealed/v1/sweep",
        result="b" * 64,
    )  # fmt: skip
    save_decision(legacy, _design("DR-018", Status1.accepted, accepts=scope))  # scoped
    save_decision(legacy, _design("DR-019", Status1.rejected))  # accepts nothing
    # the owner confirms DR-002
    save_decision(
        legacy, _design("DR-020", Status1.accepted, confirms=["DR-002"], decision_makers=[OWNER_NAME])
    )
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    assert shown.unscoped_acceptances == ("DR-001", "DR-004", "DR-005", "DR-010", "DR-020")
    assert shown.status is PreviewStatus.ready
    assert migrate(boundary(legacy), hybrid, facts, shown, today=TODAY).written


@pytest.mark.parametrize(
    "confirmation",
    [
        {"status": Status1.rejected, "decision_makers": [OWNER_NAME]},
        {"status": Status1.proposed, "decision_makers": [OWNER_NAME]},
        {"status": Status1.accepted, "decision_makers": ["Someone Else"]},
        {"status": Status1.accepted},
    ],
    ids=["rejected", "proposed", "not the owner", "no decision makers"],
)
def test_only_an_accepted_owner_confirmation_hides_an_acceptance(
    legacy: Path, hybrid: Flow, confirmation: dict[str, Any]
) -> None:
    set_owner(legacy)
    status = confirmation.pop("status")
    save_decision(legacy, _design("DR-018", status, confirms=["DR-002"], **confirmation))
    shown = preview(legacy, hybrid, facts_of(legacy))
    assert "DR-002" in shown.unscoped_acceptances


def test_a_confirmation_hides_nothing_when_the_record_names_no_owner(legacy: Path, hybrid: Flow) -> None:
    save_decision(
        legacy, _design("DR-018", Status1.accepted, confirms=["DR-002"], decision_makers=[OWNER_NAME])
    )
    assert "DR-002" in preview(legacy, hybrid, facts_of(legacy)).unscoped_acceptances


def test_the_engine_s_recheck_decision_is_no_unscoped_acceptance(legacy: Path, hybrid: Flow) -> None:
    """bhn-mol-g7o.18 r1: the flow engine's record of a lowered recheck threshold is audit only, so the preview
    doesn't list it as an acceptance the owner must confirm or scope."""
    set_owner(legacy)
    scope = RecheckScope(from_=Stage.layout, to=Stage.specify, impact="c" * 64)
    save_decision(
        legacy, _design("DR-018", Status1.accepted, recheck=scope, decision_makers=["benchhand flow engine"])
    )
    shown = preview(legacy, hybrid, facts_of(legacy))
    assert shown.status is PreviewStatus.ready
    assert "DR-018" not in shown.unscoped_acceptances
    assert shown.unscoped_acceptances == ("DR-001", "DR-002", "DR-004", "DR-005", "DR-010")


def test_a_preview_of_an_identical_copy_doesnt_authorize_the_other(
    legacy: Path, hybrid: Flow, tmp_path: Path
) -> None:
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    copy = Path(shutil.copytree(legacy, tmp_path / "copy"))
    before = files_under(copy)
    outcome = migrate(boundary(copy), hybrid, facts, shown, today=TODAY)
    assert outcome.write is None and [f.code for f in outcome.findings] == [OTHER_PROJECT]
    assert files_under(copy) == before
    assert migrate(boundary(copy), hybrid, facts, preview(copy, hybrid, facts), today=TODAY).written


def test_a_folder_swapped_in_after_the_anchor_never_supplies_the_judgment(
    legacy: Path, hybrid: Flow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A copy of the previewed state, put at the path once the call holds the original, doesn't make the
    original's changed state pass for the preview: the path no longer names the anchored folder, so the call
    refuses with flow.migration.moved and writes to neither."""
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    stale = Path(shutil.copytree(legacy, tmp_path / "stale"))
    save_decision(legacy, _gate("DR-018", "layout_freeze", Stage.layout, Status.approved, version="v2"))
    held = tmp_path / "held"
    lock = boundary_module._hold_lock

    def swap_then_lock(stack: contextlib.ExitStack, at: Any) -> Any:
        if not held.exists():
            legacy.rename(held)
            stale.rename(legacy)
        return lock(stack, at)

    monkeypatch.setattr(boundary_module, "_hold_lock", swap_then_lock)
    original, swapped_in = record_files(legacy), record_files(stale)
    outcome = migrate(boundary(legacy), hybrid, facts, shown, today=TODAY)
    assert outcome.write is None and [f.code for f in outcome.findings] == [MOVED]
    assert record_files(held) == original and record_files(legacy) == swapped_in


def test_a_preview_whose_folder_is_replaced_during_its_read_is_refused(
    legacy: Path, hybrid: Flow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = Path(shutil.copytree(legacy, tmp_path / "other"))
    read = migration_module.read_evaluation_record

    def replacing_read(root: Path) -> Any:
        legacy.rename(tmp_path / "held")
        other.rename(legacy)
        return read(root)

    monkeypatch.setattr(migration_module, "read_evaluation_record", replacing_read)
    shown = preview(legacy, hybrid, facts_of(legacy))
    assert shown.status is PreviewStatus.refused and [f.code for f in shown.findings] == [MOVED]


def _with_frozen(root: Path, decision: str) -> bytes:
    text = (root / PRODUCT).read_text(encoding="utf-8")
    frozen = f'  frozen: {{version: v1, manifest_sha256: "{"c" * 64}", decision: {decision}}}\n'
    (root / PRODUCT).write_text(
        text.replace("  recheck_from: layout\n", "  recheck_from: layout\n" + frozen), encoding="utf-8"
    )
    return (root / PRODUCT).read_bytes()


def test_a_freeze_approval_the_frozen_marker_doesnt_name_is_refused(legacy: Path, hybrid: Flow) -> None:
    """The migrated freeze commitment names DR-015 while the marker names DR-014: the migrated record would fail
    validation, so the preview refuses and apply leaves the marker as it is."""
    original = _with_frozen(legacy, "DR-014")
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    assert shown.status is PreviewStatus.refused and [f.code for f in shown.findings] == [INVALID_RESULT]
    assert all("DR-01" not in f.message and "v1" not in f.message for f in shown.findings)
    outcome = migrate(boundary(legacy), hybrid, facts, shown, today=TODAY)
    assert outcome.write is None and [f.code for f in outcome.findings] == [INVALID_RESULT]
    assert (legacy / PRODUCT).read_bytes() == original


def test_a_freeze_approval_the_frozen_marker_names_migrates(legacy: Path, hybrid: Flow) -> None:
    _with_frozen(legacy, "DR-015")
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    assert shown.status is PreviewStatus.ready
    assert migrate(boundary(legacy), hybrid, facts, shown, today=TODAY).written
    record = read_evaluation_record(legacy).record
    assert record is not None and commitment_rules.check(record.product) == []


@dataclasses.dataclass
class HandSaving(Facts):
    """Facts whose read of the commitment states lands a hand-written decision file, which takes no flock."""

    root: Path | None = None

    def commitment_states(self, commitments: Sequence[Commitment]) -> JudgedCommitments | None:
        if self.root is not None:
            source = (
                self.root
                / documents.DECISIONS_DIR
                / "DR-002-rebaseline-part-mass-targets-from-f3-references.md"
            )
            text = source.read_text(encoding="utf-8").replace("id: DR-002", "id: DR-030", 1)
            (self.root / documents.DECISIONS_DIR / "DR-030-a-hand-save.md").write_text(text, encoding="utf-8")
            self.root = None
        return super().commitment_states(commitments)


def test_a_decision_file_saved_while_apply_judges_refuses_the_write(legacy: Path, hybrid: Flow) -> None:
    shown = preview(legacy, hybrid, facts_of(legacy))
    facts = HandSaving(read_evaluation_record(legacy).record, root=legacy)
    outcome = migrate(boundary(legacy), hybrid, facts, shown, today=TODAY)
    assert outcome.write is None and [f.code for f in outcome.findings] == [CONFLICT]
    assert product_flow(legacy).get("definition") is None


def test_a_record_document_broken_after_the_preview_refuses_the_migration(legacy: Path, hybrid: Flow) -> None:
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    assembly = legacy / documents.ASSEMBLY.path
    assembly.write_text("occurrences: a broken value\n", encoding="utf-8")
    before = files_under(legacy)
    outcome = migrate(boundary(legacy), hybrid, facts, shown, today=TODAY)
    assert outcome.write is None and outcome.findings
    assert all(f.path == documents.ASSEMBLY.path for f in outcome.findings)
    assert all("broken" not in f.message for f in outcome.findings)
    assert files_under(legacy) == before


def test_a_product_past_the_record_yaml_limit_is_refused_at_apply_s_read(legacy: Path, hybrid: Flow) -> None:
    """The apply's session reads product.yaml bounded by `record.yaml_max_bytes` (bead bhn-kbhak), so a product
    padded past it after the preview is refused at that read, before it is judged or parsed."""
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    product = legacy / PRODUCT
    text = product.read_bytes()
    product.write_bytes(text + b"#" + b"x" * (1_048_576 - len(text) - 1) + b"\n")
    assert product.stat().st_size == 1_048_577
    before = files_under(legacy)

    outcome = migrate(boundary(legacy), hybrid, facts, shown, today=TODAY)

    assert outcome.write is None and outcome.preview.status is PreviewStatus.refused
    assert [(f.code, f.path, f.subject) for f in outcome.findings] == [
        ("record.too_large", PRODUCT, "record.yaml_max_bytes")
    ]
    assert files_under(legacy) == before


@dataclasses.dataclass
class Replacing(Facts):
    """Facts whose read of the failed versions replaces the project folder with another copy."""

    root: Path | None = None
    other: Path | None = None

    def failed_versions(self) -> Sequence[str] | None:
        if self.root is not None and self.other is not None:
            self.root.rename(self.root.with_name("held"))
            self.other.rename(self.root)
            self.root = None
        return super().failed_versions()


def test_a_folder_replaced_during_the_judgment_refuses_the_preview(
    legacy: Path, hybrid: Flow, tmp_path: Path
) -> None:
    other = Path(shutil.copytree(legacy, tmp_path / "other"))
    facts = Replacing(read_evaluation_record(legacy).record, root=legacy, other=other)
    shown = preview(legacy, hybrid, facts)
    assert shown.status is PreviewStatus.refused and [f.code for f in shown.findings] == [MOVED]


def test_a_valid_folder_swapped_in_during_apply_s_record_check_never_passes_a_broken_record(
    legacy: Path, hybrid: Flow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apply's whole-record check reads by path, so a valid copy swapped in while it reads must not vouch for
    the anchored folder, whose assembly broke after the preview."""
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    valid = Path(shutil.copytree(legacy, tmp_path / "valid"))
    (legacy / documents.ASSEMBLY.path).write_text("occurrences: a broken value\n", encoding="utf-8")
    held = tmp_path / "held"
    read = migration_module.read_evaluation_record

    def swapping_read(root: Path) -> Any:
        if not held.exists():
            legacy.rename(held)
            valid.rename(legacy)
        return read(root)

    monkeypatch.setattr(migration_module, "read_evaluation_record", swapping_read)
    outcome = migrate(boundary(legacy), hybrid, facts, shown, today=TODAY)
    assert outcome.write is None and [f.code for f in outcome.findings] == [MOVED]
    assert yaml.safe_load((held / PRODUCT).read_text(encoding="utf-8"))["flow"].get("definition") is None


def test_a_record_with_no_eligible_approval_migrates_with_no_commitments_key(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """The unmodified lamp-arm record holds no gate decision, so the migration adds no commitment; the contract
    refuses an empty list, so the migrated product.yaml has no commitments key."""
    facts = facts_of(lamp_arm)
    shown = preview(lamp_arm, hybrid, facts)
    assert shown.status is PreviewStatus.ready and shown.commitments == () and shown.findings == ()
    outcome = migrate(boundary(lamp_arm), hybrid, facts, shown, today=TODAY)
    assert outcome.written and outcome.findings == ()
    flow = product_flow(lamp_arm)
    assert flow["definition"] == {"id": HYBRID.id, "revision": HYBRID.revision} and "commitments" not in flow


# US14 scenario 1 on a record that record migrate's rules made from a prototype one: lamp-arm's hw/ with prototype MADR
# decisions shaped like the test project's. DR-024 is the test project's own layout freeze on v4, the tracked
# decision-gate fixture of the record migration; the others repeat its front matter keys with a title only. The
# INTENT route is DR-011 here, since lamp-arm's DR-001 is a design decision of its own.
DR_024 = Path(__file__).parents[1] / "record/migrate_fixtures/decision-gate/before/hw/decisions"


def _madr(status: str, title: str, edge: tuple[str, str] | None = None) -> str:
    gate = f"gate:\n  from: {edge[0]}\n  to: {edge[1]}\n" if edge else ""
    return f"---\nstatus: {status}\ndate: 2026-11-24\ndecision-makers:\n- the user\n{gate}---\n\n# {title}\n"


PROTOTYPE_DECISIONS = {
    "DR-011-intent-gate.md": _madr("accepted", "INTENT gate", ("intent", "specify")),
    "DR-022-provisional-layout-gate-on-v4.md": _madr("proposed", "Provisional LAYOUT gate on v4", ("layout", "parts")),
    "DR-023-unproved-intervals-of-the-v4-sweep-accepted.md": _madr("accepted", "Unproved intervals of v4 accepted"),
    "DR-036-unproved-intervals-of-the-v10-sweep-accepted.md": _madr("accepted", "Unproved intervals of v10 accepted"),
    "DR-037-parts-gate-on-v10.md": _madr("accepted", "PARTS gate on v10", ("parts", "detail")),
}  # fmt: skip


@pytest.fixture
def prototype_migrated(tmp_path: Path) -> Path:
    """A copy of the prototype record with the prototype gate decisions, converted by record migrate's rules."""
    prototype = tmp_path / "prototype" / "hw"
    shutil.copytree(LAMP_ARM_HW, prototype)
    shutil.copy(DR_024 / "DR-024-layout-freeze-on-v4.md", prototype / "decisions")
    for name, text in PROTOTYPE_DECISIONS.items():
        (prototype / "decisions" / name).write_text(text, encoding="utf-8")
    root = tmp_path / "test-project"
    convert(prototype, root)
    return root


def test_a_prototype_gate_decision_gives_its_approach_unconfirmed_and_nothing_more(
    prototype_migrated: Path, hybrid: Flow
) -> None:
    """US14 scenario 1: the preview writes nothing, shows no brief (the INTENT route stays as it is), an approach
    from DR-024 that is unconfirmed, and DR-023 and DR-036 as unscoped acceptances; the failed versions stay."""
    root = prototype_migrated
    front = read_decision(root, "DR-024-layout-freeze-on-v4.md").front
    assert isinstance(front, DesignDecision) and front.status is Status1.accepted
    assert front.migrated_gate == MigratedGate(from_=Stage.layout, to=Stage.parts)
    facts = facts_of(root, gate_versions={"DR-024": "v4"})
    before = files_under(root)
    shown = preview(root, hybrid, facts)
    assert files_under(root) == before
    assert shown.status is PreviewStatus.ready and shown.findings == ()
    assert isinstance(shown.commitments, tuple)
    assert [(c.kind, c.version, c.decision, c.migrated_from) for c in shown.commitments] == [
        (CommitmentKind.approach, "v4", "DR-024", "DR-024")
    ]
    assert isinstance(shown.states, JudgedCommitments)
    assert [(s.unconfirmed, s.current) for s in shown.states.states] == [(True, False)]
    assert shown.kept == (
        KeptGate("DR-011", "intent"),
        KeptGate("DR-022", "layout_freeze"),
        KeptGate("DR-037", "parts"),
    )
    assert {"DR-023", "DR-036"} <= set(shown.unscoped_acceptances)
    assert shown.failed_versions == ("v1",)
    outcome = migrate(boundary(root), hybrid, facts, shown, today=TODAY)
    assert outcome.written and outcome.findings == ()
    commitments = product_flow(root)["commitments"]
    assert [(c["kind"], c["migrated_from"]) for c in commitments] == [("approach", "DR-024")]
    assert read_decision(root, "DR-024-layout-freeze-on-v4.md").front == front  # the trace is only read


def test_a_prototype_gate_approval_that_also_records_a_recheck_gives_no_commitment_and_no_acceptance(
    prototype_migrated: Path, hybrid: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """bhn-mol-g7o.18 r1: a recheck decision is audit only. Every record write refuses `recheck` beside
    `migrated_gate` (decision.recheck_exclusive), so the judgment's parse gives DR-024 one in process: the preview still takes no gate, no commitment and no
    unscoped acceptance from it."""
    parsed = migration_module._parsed

    def with_recheck(files: Any) -> Any:
        product, decisions = parsed(files)
        scope = RecheckScope(from_=Stage.layout, to=Stage.specify, impact="c" * 64)
        front = decisions["DR-024"].front.model_copy(update={"recheck": scope})
        decisions["DR-024"] = dataclasses.replace(decisions["DR-024"], front=front)
        return product, decisions

    monkeypatch.setattr(migration_module, "_parsed", with_recheck)
    shown = preview(prototype_migrated, hybrid, facts_of(prototype_migrated, gate_versions={"DR-024": "v4"}))
    assert shown.commitments == ()
    assert "DR-024" not in {kept.decision for kept in shown.kept}
    assert "DR-024" not in shown.unscoped_acceptances
    assert {"DR-023", "DR-036"} <= set(shown.unscoped_acceptances)


def test_a_retitle_of_a_migrated_decision_keeps_its_trace_and_the_reader_still_finds_it(
    prototype_migrated: Path, hybrid: Flow
) -> None:
    """FR-053: an update that keeps the trace succeeds. The retitled file holds the trace byte for byte, and the
    preview's reader, which finds a migrated approval by its trace alone, gives the same commitment."""
    root = prototype_migrated
    trace = "migrated_gate:\n  from: layout\n  to: parts\n"
    assert trace in (root / documents.DECISIONS_DIR / "DR-024-layout-freeze-on-v4.md").read_text(
        encoding="utf-8"
    )

    outcome = update_decision(boundary(root), DecisionUpdate("DR-024", title="Layout freeze on v4, renamed"))

    assert outcome.findings == () and outcome.decision is not None
    assert not (root / documents.DECISIONS_DIR / "DR-024-layout-freeze-on-v4.md").exists()
    moved = root / documents.DECISIONS_DIR / outcome.decision.file_name
    assert trace in moved.read_text(encoding="utf-8")
    shown = preview(root, hybrid, facts_of(root, gate_versions={"DR-024": "v4"}))
    assert isinstance(shown.commitments, tuple)
    assert [(c.kind, c.version, c.decision) for c in shown.commitments] == [
        (CommitmentKind.approach, "v4", "DR-024")
    ]


def test_a_rewrite_of_a_migrated_decision_keeps_its_migrated_gate_trace_unchanged(
    prototype_migrated: Path,
) -> None:
    """FR-053 with FR-014: a rewrite of DR-024's body and fields keeps its file and its trace byte for byte; a rewrite
    whose fields remove the trace is refused with `flow.write.migrated_gate` and writes nothing."""
    root = prototype_migrated
    path = root / documents.DECISIONS_DIR / "DR-024-layout-freeze-on-v4.md"
    trace = "migrated_gate:\n  from: layout\n  to: parts\n"
    front = read_decision(root, path.name).front
    body = "\n# Layout freeze on v4\n\nThe rewrite replaces the body.\n"

    outcome = update_decision(
        boundary(root), DecisionUpdate("DR-024", body=body, fields={"consulted": ["Machinist"]})
    )

    assert outcome.findings == () and outcome.decision is not None
    assert outcome.decision.file_name == path.name and trace in path.read_text(encoding="utf-8")
    read = read_decision(root, path.name)
    assert isinstance(read.front, DesignDecision) and isinstance(front, DesignDecision)
    assert (read.front.migrated_gate, read.body) == (front.migrated_gate, body)
    before = record_files(root)
    removed = update_decision(boundary(root), DecisionUpdate("DR-024", fields={"migrated_gate": None}))
    assert [(finding.code, finding.pointer) for finding in removed.findings] == [
        (MIGRATED_GATE, "/migrated_gate")
    ]
    assert record_files(root) == before


def _without_trace(decision: Decision) -> Decision:
    fields = decision.front.model_dump(exclude={"migrated_gate"}, exclude_unset=True)
    return dataclasses.replace(decision, front=type(decision.front).model_construct(**fields))


def _with_trace(decision: Decision, trace: MigratedGate) -> Decision:
    return dataclasses.replace(decision, front=decision.front.model_copy(update={"migrated_gate": trace}))


@pytest.mark.parametrize(
    ("decision_id", "change"),
    [
        ("DR-003", lambda d: _with_trace(d, MigratedGate(from_=Stage.layout, to=Stage.parts))),
        ("DR-024", lambda d: _with_trace(d, MigratedGate(from_=Stage.specify, to=Stage.concept))),
        ("DR-024", _without_trace),
    ],
    ids=["added", "changed", "removed"],
)
def test_an_update_that_adds_changes_or_removes_the_trace_is_refused_and_writes_nothing(
    decision_id: str, change: Any, prototype_migrated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_updated` carries the file's trace over unless a rewrite's `fields` name it; the refusal is driven by an
    `_updated` that doesn't, as a bug in it would."""
    real = decisions._updated
    monkeypatch.setattr(decisions, "_updated", lambda *args: change(real(*args)))
    before = record_files(prototype_migrated)

    outcome = update_decision(
        boundary(prototype_migrated), DecisionUpdate(decision_id, title="A title that changes the slug")
    )

    assert outcome.decision is None
    [finding] = outcome.findings
    assert (finding.code, finding.pointer) == (MIGRATED_GATE, "/migrated_gate")
    assert finding.path is not None and finding.path.startswith(f"{documents.DECISIONS_DIR}/{decision_id}-")
    assert record_files(prototype_migrated) == before


def test_a_traced_approval_whose_version_the_facts_cant_supply_migrates_nothing(
    prototype_migrated: Path, hybrid: Flow
) -> None:
    """The trace names its edge, never its version, so without the facts' version the section is not available,
    never a commitment on a guessed version, and migrate refuses."""
    facts = facts_of(prototype_migrated)
    shown = preview(prototype_migrated, hybrid, facts)
    assert shown.commitments is NOT_AVAILABLE and shown.status is PreviewStatus.incomplete
    before = files_under(prototype_migrated)
    assert not migrate(boundary(prototype_migrated), hybrid, facts, shown, today=TODAY).written
    assert record_files(prototype_migrated) == {k: v for k, v in before.items() if k.startswith("design/")}


# The brief's gate is new, so a prototype gate never gives one; ground to intent is an edge with no gate.
@pytest.mark.parametrize(
    ("edge", "gate"), [((Stage.specify, Stage.concept), "brief"), ((Stage.ground, Stage.intent), None)]
)
def test_an_accepted_trace_that_names_no_commitment_stays_as_it_is(
    lamp_arm: Path, hybrid: Flow, edge: tuple[Stage, Stage], gate: str | None
) -> None:
    front = DesignDecision(
        id="DR-011", kind="design", title="A prototype gate", date="2026-11-20", status=Status1.accepted,
        migrated_gate=MigratedGate(from_=edge[0], to=edge[1]),
    )  # fmt: skip
    # the trace is what record migrate wrote, so the file is written as it does: the store refuses a save that adds one
    path, text = render_new_decision(
        Decision(slug="a-prototype-gate", front=front, body="A prototype gate.\n")
    )
    (lamp_arm / path).write_text(text, encoding="utf-8")
    shown = preview(lamp_arm, hybrid, facts_of(lamp_arm, gate_versions={"DR-011": "v1"}))
    assert shown.status is PreviewStatus.ready  # the preview stays available
    # A trace on an edge with no gate names no gate decision: the preview keeps no gate for it, and says so in a
    # warning that names the decision and quotes nothing of its trace.
    kept = () if gate is None else (KeptGate("DR-011", gate),)
    assert (shown.commitments, shown.kept) == ((), kept)
    noted = [(f.severity.value, f.code, f.path, f.subject, f.message) for f in shown.findings]
    path = f"{documents.DECISIONS_DIR}/DR-011-a-prototype-gate.md"
    assert noted == (
        [] if gate else [("warning", TRACE_UNGATED, path, "DR-011", migration_module._TRACE_UNGATED)]
    )


# --- PR #184 round 3: a journal refusal is the migration's one result -----------------------------------------

_STOPPED_RECORD_WRITER = """
import sys
from pathlib import Path

from benchhand_core.record import store
from benchhand_core.record.store import commit

root, path, text = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
real = commit._write_target

def replaced_then_wait(root, at, data):
    real(root, at, data)
    if at == path:
        print("stopped", flush=True)
        sys.stdin.read()

commit._write_target = replaced_then_wait
with store.RecordTransaction(root) as transaction:
    transaction.write(path, text)
print("committed", flush=True)
"""
"""A live record writer: it replaces `path` by `text`, says `stopped`, and holds its transaction, with the
project lock, until its input closes."""


def test_a_migration_that_meets_a_live_record_writer_gives_storage_busy_before_it_reads_or_judges(
    legacy: Path, hybrid: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #184 review r3, medium, as the policy change (spec 001 FR-061): a child holds a record transaction of
    assembly.yaml mid-way, with the project lock. `migrate` waits out the lock's bound, here shortened, and gives
    exactly one storage.busy with a refused preview and no write: its write session's lock refuses before it reads
    a file or judges the preview again. Every file is byte-identical."""
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    judged: list[str] = []
    real_judge = migration_module._judge

    def judge(*args: Any, **kwargs: Any) -> Any:
        judged.append("judged")
        return real_judge(*args, **kwargs)

    monkeypatch.setattr(migration_module, "_judge", judge)
    assembly = documents.ASSEMBLY.path
    command = [
        sys.executable,
        "-c",
        _STOPPED_RECORD_WRITER,
        str(legacy),
        assembly,
        (legacy / assembly).read_text(encoding="utf-8") + "\n",
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
        try:
            expect_line(process, "stopped\n")
            before = record_files(legacy)
            outcome = migrate(boundary(legacy), hybrid, facts, shown, today=TODAY)
            after = record_files(legacy)
            out, _ = process.communicate(timeout=60)
        finally:
            if process.poll() is None:
                process.kill()
    assert process.returncode == 0 and out == "committed\n"

    assert outcome.write is None and not outcome.written
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        ("storage.busy", ".benchhand/lock")
    ]
    assert outcome.preview.status is PreviewStatus.refused
    assert judged == []
    assert after == before


# --- PR #184 round 4: the migration lists and judges only after the record journal settled ---------------------


@contextlib.contextmanager
def stopped_record_writer(root: Path) -> Iterator[None]:
    """A live record writer of assembly.yaml, stopped mid-way with the project lock and its journal until the block
    ends; then it commits."""
    assembly = documents.ASSEMBLY.path
    text = (root / assembly).read_text(encoding="utf-8") + "\n"
    command = [sys.executable, "-c", _STOPPED_RECORD_WRITER, str(root), assembly, text]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
        try:
            expect_line(process, "stopped\n")
            yield
            out, _ = process.communicate(timeout=60)
        finally:
            if process.poll() is None:
                process.kill()
    assert process.returncode == 0 and out == "committed\n"


def killed_record_writer(root: Path, path: str, text: str) -> None:
    """A record writer of `path`, killed once it has replaced it by `text`: its journal stays for the next writer."""
    command = [sys.executable, "-c", _STOPPED_RECORD_WRITER, str(root), path, text]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
        try:
            expect_line(process, "stopped\n")
        finally:
            process.kill()
            process.wait(60)
    assert (root / ".benchhand" / "record-txn" / "journal").is_file()


def listings(monkeypatch: pytest.MonkeyPatch, module: Any) -> list[str]:
    """Each listing of the decision files through `module`, noted as it starts."""
    listed: list[str] = []
    real = module.decision_files

    def listing(*args: Any, **kwargs: Any) -> Any:
        listed.append("listed")
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "decision_files", listing)
    return listed


def unlisted_decisions(root: Path, elsewhere: Path) -> None:
    """Make the decision folder a link to a copy outside the project, which the listing refuses."""
    decisions = root / documents.DECISIONS_DIR
    shutil.copytree(decisions, elsewhere)
    shutil.rmtree(decisions)
    decisions.symlink_to(elsewhere, target_is_directory=True)


@pytest.mark.parametrize("listing", ["plain", "would-refuse"])
def test_a_migration_that_meets_a_live_record_writer_lists_no_decision_before_its_one_storage_busy(
    legacy: Path, hybrid: Flow, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, listing: str
) -> None:
    """PR #184 review r4, P1 (spec 001 FR-061, spec 005 FR-081): the migration listed the decision files before
    its write session settled the record journal, so that listing could refuse first. A child holds a record
    transaction of assembly.yaml mid-way with the project lock. `migrate` waits out the lock's bound, here
    shortened, and gives exactly one storage.busy, with a refused preview and no write, and it lists no decision
    file and judges nothing: `would-refuse` makes the decision folder a link the listing refuses, and the
    listing's refusal never stands in for storage.busy. Every file of the project is byte-identical."""
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    if listing == "would-refuse":
        unlisted_decisions(legacy, tmp_path / "decisions-elsewhere")
    listed = listings(monkeypatch, migration_module)
    judged: list[str] = []
    real_judge = migration_module._judge

    def judge(*args: Any, **kwargs: Any) -> Any:
        judged.append("judged")
        return real_judge(*args, **kwargs)

    monkeypatch.setattr(migration_module, "_judge", judge)
    with stopped_record_writer(legacy):
        before = files_under(legacy)
        outcome = migrate(boundary(legacy), hybrid, facts, shown, today=TODAY)
        after = files_under(legacy)

    assert outcome.write is None and not outcome.written
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        ("storage.busy", ".benchhand/lock")
    ]
    assert outcome.preview.status is PreviewStatus.refused
    assert (listed, judged) == ([], [])
    assert after == before


def test_a_migration_over_an_interrupted_record_journal_restores_it_judges_the_restored_record_and_moves(
    legacy: Path, hybrid: Flow
) -> None:
    """PR #184 review r4, P1: a record writer of product.yaml, a flow effect target, is killed after its replace,
    so its journal is left. The preview shown before it still binds: `migrate` settles the journal in its write
    session, restoring product.yaml, then judges the restored record, finds it the preview shown, and moves, and
    its outcome reports the restore."""
    facts = facts_of(legacy)
    shown = preview(legacy, hybrid, facts)
    original = (legacy / PRODUCT).read_text(encoding="utf-8")
    killed_record_writer(legacy, PRODUCT, original + "# an interrupted edit\n")
    assert (legacy / PRODUCT).read_text(encoding="utf-8") != original

    outcome = migrate(boundary(legacy), hybrid, facts, shown, today=TODAY)

    assert outcome.written, outcome.findings
    assert [finding.code for finding in outcome.records] == ["record.transaction_recovered"]
    assert outcome.preview == shown
    assert product_flow(legacy)["definition"] == {"id": HYBRID.id, "revision": HYBRID.revision}
    assert not (legacy / ".benchhand" / "record-txn" / "journal").exists()


def test_a_flow_write_stopped_during_the_previews_read_refuses_the_preview(
    legacy: Path, hybrid: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S13 review r1, P1 (spec 005, FR-081): while the preview reads the files it judges, a flow write publishes
    product.yaml's new text and is stopped before its commit point, its journal left open. The bytes the preview
    judges are read inside its transaction-state check, so it reads them once more and refuses with
    record.transaction_open, never judging a write that recovery rolls back."""
    facts = facts_of(legacy)
    real = migration_module._read_through
    stopped: list[bool] = []

    def read_with_a_stopped_write(*args: Any) -> dict[str, bytes | None]:
        if not stopped:
            stopped.append(True)
            text = (legacy / PRODUCT).read_text(encoding="utf-8") + "# placeholder flow effect\n"
            crash(legacy, text, "generation")
        return real(*args)

    monkeypatch.setattr(migration_module, "_read_through", read_with_a_stopped_write)
    shown = preview(legacy, hybrid, facts)

    assert stopped == [True]
    assert shown.status is PreviewStatus.refused
    assert [finding.code for finding in shown.findings] == ["record.transaction_open"]
