# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The approval scope of a gate approval (spec 012, AP-5, plan B6; FR-024, FR-025, FR-027, FR-057, FR-058, FR-069).

The transition cases run `transition` on a copy of the reference lamp-arm record and read the decision back from
the project. The synthetic cases build a record from the project template with one part and two interfaces, and
give the writer the scope `item_scope` reads from the project. A valid requirements.yaml holds at least one
requirement, so the synthetic record drops them in process, after it is read: it then holds no item of the
other kinds."""

from __future__ import annotations

import dataclasses
import hashlib
import os
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.flow.flow_schema import (
    ApprovalScope,
    ApprovedItem,
    ApprovedItemKind,
    GateViewIncompleteItem,
    TransitionRequest,
)
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import GateDecision
from benchhand_core.flow.approval_scope import ItemScope, item_scope
from benchhand_core.flow.decision_request import RequestContext
from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.gateflow.definition import Flow, LoadedFlow
from benchhand_core.record import documents
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.impact.sides import Side, current_side
from benchhand_core.record.model import Record, as_json
from benchhand_core.record.store import decision_from_text
from record.evidence.conftest import build_legacy as build
from record.impact.test_guideline_staleness import guideline, nozzle, put
from record_support import convert

from .conftest import LAMP_ARM_HW
from .test_decision_request import (
    APPROVAL,
    DAY,
    DIGEST,
    _policy,
    _refused,
    _request,
    _write,
    _write_policy,
    decide,
)
from .test_decision_request import hybrid as hybrid  # noqa: F401 - the fixture
from .transition_support import _approval_request, _approve, _at, _decision, _project, _state
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture

TEMPLATE_HW = LAMP_ARM_HW.parents[2] / "skills" / "cad-record" / "assets" / "project-template" / "hw"
DECISIONS = documents.DECISIONS_DIR
TRAVEL = b"Head travel: 45 degrees each way.\n"
INSERT = "design/parts/LMP-0010/sources/lampholder-insert-requirement.md"

# The lamp-arm record's items, by kind.
LAMP_ARM_KINDS = {
    "concept": 1,
    "envelope": 1,
    "interface": 5,
    "joint": 12,
    "part": 11,
    "requirement": 7,
    "verification": 7,
    "variant": 1,
}
# The lamp-arm items' fingerprints: a part, an interface and a joint equal spec 007's pinned digests of their
# per-domain fingerprints (tests/record/evidence/test_item_subjects.py, GOLDEN and the joint table).
LMP_0001 = "d826b93e29b67a43ab24b64d841fcf6bbfb56ee1255492d792c8e993f29b8b49"
LMP_0010 = "909446217f677ec08af708f98c6e2a1b3750bd3a47d57b515073f7dee34320e8"
IF_001 = "d7bd14fc6ab8228f648f27d0cd49e15ef573084018cccd964f7f674da7220ab6"
J_002 = "dcfc703e93d5be0a1d2ccc596d4f47b85a02c93568339294894399329f1ee993"
J_009 = "f93ad5e188f902e8ba06714a4ff28d7b3feb4f5a868800167d7b7361109c974f"
CONCEPT = "da4562e9a457d25d7a77b3146f13e147de7147dc1fd3b9cb803a23f727a499f5"
ENVELOPE = "5e75ba940866b09da2e32a5b51e7a58f9f49b862ae4297fbe9c6691df573d181"


def _record(root: Path) -> Record:
    read = read_evaluation_record(root)
    assert read.record is not None, read.findings
    return read.record


def _fingerprints(scope: ApprovalScope | ItemScope | None) -> dict[tuple[str, str], str]:
    assert scope is not None
    return {(item.kind.value, item.id): item.fingerprint for item in scope.items}


def _approve_intent(root: Path, flow: LoadedFlow) -> Any:
    """The intent gate's approval through `transition`, on v1 built."""
    return _approve(_state(root, flow), version="v1", request=_approval_request())


def _ready(root: Path) -> None:
    _at(root, "intent")
    build(root)


# --- the transition ------------------------------------------------------------------------------------------


def test_a_human_gate_approval_records_every_item_of_the_record_with_its_fingerprint(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _ready(lamp_arm)

    result = _approve_intent(lamp_arm, intent_flow)

    assert (result.status, result.decision_id) == (EnvelopeStatus.ok, "DR-011")
    front = _decision(lamp_arm, "DR-011")
    assert front.scope is not None
    assert Counter(item.kind.value for item in front.scope.items) == LAMP_ARM_KINDS
    found = _fingerprints(front.scope)
    assert (found[("part", "LMP-0001")], found[("interface", "IF-001")], found[("joint", "J-002")]) == (
        LMP_0001,
        IF_001,
        J_002,
    )
    assert (found[("concept", "concept")], found[("envelope", "envelope")]) == (CONCEPT, ENVELOPE)
    assert all(item.reapproves is None for item in front.scope.items)


def test_a_human_gate_approval_on_a_version_built_before_an_edit_is_refused_and_writes_nothing(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _ready(lamp_arm)  # v1 is built
    path = lamp_arm / "design/interfaces.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["interfaces"][0]["description"] = "Edited after v1 was built."
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    before = _project(lamp_arm)

    result = _approve_intent(lamp_arm, intent_flow)

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert [(f.code, f.path, f.pointer) for f in result.findings] == [
        ("approval.scope_version_mismatch", "design/decisions", "/version"),
        ("approval.scope_version_mismatch", "design/interfaces.yaml", None),
    ]
    assert result.next_actions
    assert _project(lamp_arm) == before


def test_the_request_names_no_items_and_the_approval_leaves_its_manifest_digest_to_spec_005(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    assert set(TransitionRequest.model_fields) == {"to", "version", "decision", "approval", "listing_sha256"}
    _ready(lamp_arm)

    _approve_intent(lamp_arm, intent_flow)

    front = _decision(lamp_arm, "DR-011")
    assert front.approval is not None and front.approval.manifest_sha256 is None
    assert front.scope is not None and len(front.scope.items) == 45


def test_each_fingerprint_is_the_shared_digest_over_the_evidence_fingerprints_or_the_basis_value(
    lamp_arm: Path,
) -> None:
    record = _record(lamp_arm)

    found = _fingerprints(item_scope(lamp_arm, record))

    requirement = as_json(record.requirements)["requirements"][0]
    plan = requirement.pop("verification")
    assert requirement["id"] == "REQ-001"
    assert found[("requirement", "REQ-001")] == fp.digest(requirement)
    assert found[("verification", "REQ-001")] == fp.digest(plan)
    selection = as_json(record.manufacturing["selection"])
    chosen = {
        "candidate": (selection.get("recommendation") or {}).get("primary"),
        "decision": (selection.get("assessment") or {}).get("decision"),
    }
    assert found[("variant", "chosen")] == fp.digest(chosen)
    assert (found[("part", "LMP-0001")], found[("interface", "IF-001")]) == (LMP_0001, IF_001)


def test_one_changed_byte_of_a_relied_on_file_changes_the_fingerprint_and_a_touched_mtime_keeps_it(
    lamp_arm: Path,
) -> None:
    record = _record(lamp_arm)
    before = _fingerprints(item_scope(lamp_arm, record))
    path = lamp_arm / INSERT
    stat = path.stat()
    os.utime(path, (stat.st_atime + 86_400, stat.st_mtime + 86_400))

    touched = _fingerprints(item_scope(lamp_arm, record))

    assert touched == before
    assert (before[("part", "LMP-0010")], before[("joint", "J-009")]) == (LMP_0010, J_009)
    data = path.read_bytes()
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))

    changed = _fingerprints(item_scope(lamp_arm, record))

    assert sorted(key for key in before if changed[key] != before[key]) == [
        ("joint", "J-009"),
        ("part", "LMP-0010"),
    ]


def test_a_moved_relied_on_file_changes_the_fingerprint(lamp_arm: Path) -> None:
    before = _fingerprints(item_scope(lamp_arm, _record(lamp_arm)))
    moved = "design/parts/LMP-0010/sources/insert-requirement.md"
    (lamp_arm / INSERT).rename(lamp_arm / moved)
    part = lamp_arm / "design/parts/LMP-0010/part.yaml"
    text = part.read_text(encoding="utf-8")
    part.write_text(
        text.replace(INSERT.removeprefix("design/"), moved.removeprefix("design/")), encoding="utf-8"
    )

    scope = item_scope(lamp_arm, _record(lamp_arm))

    assert scope.incomplete == ()
    after = _fingerprints(scope)
    assert sorted(key for key in before if after[key] != before[key]) == [
        ("joint", "J-009"),
        ("part", "LMP-0010"),
    ]


def test_an_approval_whose_relied_on_file_does_not_read_is_refused_and_passes_once_it_reads(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _ready(lamp_arm)
    kept = lamp_arm.parent / "kept.md"
    shutil.move(lamp_arm / INSERT, kept)
    before = _project(lamp_arm)

    refused = _approve_intent(lamp_arm, intent_flow)

    assert refused.status is EnvelopeStatus.refused and refused.decision_id is None
    assert [(f.code, f.path, f.subject) for f in refused.findings] == [
        ("approval.scope_incomplete", DECISIONS, None),
        ("approval.item_unreadable", INSERT, "joint:J-009"),
        ("approval.item_unreadable", INSERT, "part:LMP-0010"),
        # v1's snapshot holds the file, so the approval also differs from it there (FR-024, after FR-069's refusal)
        ("approval.scope_version_mismatch", DECISIONS, None),
        ("approval.scope_version_mismatch", INSERT, None),
    ]
    assert _project(lamp_arm) == before
    shutil.move(kept, lamp_arm / INSERT)

    written = _approve_intent(lamp_arm, intent_flow)

    assert (written.status, written.decision_id) == (EnvelopeStatus.ok, "DR-011")
    found = _fingerprints(_decision(lamp_arm, "DR-011").scope)
    assert (found[("part", "LMP-0010")], found[("joint", "J-009")]) == (LMP_0010, J_009)


def test_an_item_that_cannot_be_fingerprinted_is_incomplete_and_never_has_a_fingerprint(
    lamp_arm: Path,
) -> None:
    (lamp_arm / INSERT).unlink()

    scope = item_scope(lamp_arm, _record(lamp_arm))

    assert scope.incomplete == (
        GateViewIncompleteItem(kind=ApprovedItemKind.joint, id="J-009", path=INSERT),
        GateViewIncompleteItem(kind=ApprovedItemKind.part, id="LMP-0010", path=INSERT),
    )
    found = _fingerprints(scope)
    assert ("part", "LMP-0010") not in found and ("joint", "J-009") not in found
    assert len(found) == 43


def test_a_concept_whose_cited_file_does_not_read_is_incomplete_until_it_reads(lamp_arm: Path) -> None:
    # The concept's own producer is spec 007's subject (FR-048); its source domain reads each file a requirement
    # cites, so a cited file that doesn't read leaves the concept unfingerprinted.
    source = "manufacturing/sources/head-travel.md"
    (lamp_arm / "design" / source).parent.mkdir(parents=True, exist_ok=True)
    (lamp_arm / "design" / source).write_bytes(TRAVEL)
    sha = hashlib.sha256(TRAVEL).hexdigest()
    criterion = {
        "property": "head_travel",
        "operator": ">=",
        "value": 45,
        "units": "deg",
        "source": {"kind": "test", "reference": "Head travel sweep", "artifact": source, "sha256": sha},
    }
    path = lamp_arm / "design" / "requirements.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["requirements"][0]["acceptance"] = [criterion]
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    (lamp_arm / "design" / source).unlink()

    unread = item_scope(lamp_arm, _record(lamp_arm))

    assert unread.incomplete == (
        GateViewIncompleteItem(kind=ApprovedItemKind.concept, id="concept", path=f"design/{source}"),
    )
    assert ("concept", "concept") not in _fingerprints(unread)
    (lamp_arm / "design" / source).write_bytes(TRAVEL)

    restored = item_scope(lamp_arm, _record(lamp_arm))

    assert restored.incomplete == ()
    assert ("concept", "concept") in _fingerprints(restored)


def test_a_model_source_that_does_not_read_leaves_every_subject_item_incomplete(lamp_arm: Path) -> None:
    model = lamp_arm / "design/parts/LMP-0001/model.py"
    model.unlink()
    model.mkdir()

    scope = item_scope(lamp_arm, _record(lamp_arm))

    assert Counter(entry.kind.value for entry in scope.incomplete) == {
        "concept": 1,
        "envelope": 1,
        "interface": 5,
        "joint": 12,
        "part": 11,
    }
    assert {entry.path for entry in scope.incomplete} == {"design/parts/LMP-0001/model.py"}
    assert [(found.code, found.path) for found in scope.causes] == [
        ("record.unreadable", "design/parts/LMP-0001/model.py")
    ]
    assert Counter(item.kind.value for item in scope.items) == {
        "requirement": 7,
        "verification": 7,
        "variant": 1,
    }


# --- a synthetic record ------------------------------------------------------------------------------------


def _template(root: Path) -> Path:
    """The project template's design/ at `root`, with no concept selection."""
    convert(TEMPLATE_HW, root)
    (root / "design" / "manufacturing" / "selection.yaml").unlink()
    return root / "design"


def _without_requirements(record: Record) -> Record:
    return dataclasses.replace(
        record, requirements=record.requirements.model_copy(update={"requirements": []})
    )


def _place(design: Path, subassembly: dict[str, Any]) -> None:
    """The template's assembly.yaml with `subassembly` as its one subassembly."""
    path = design / "assembly.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["subassemblies"] = [subassembly]
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _subassembly(*parts: str, translation: list[float] | None = None) -> dict[str, Any]:
    found: dict[str, Any] = {"id": "main", "title": "Main assembly", "parts": list(parts)}
    return found if translation is None else {**found, "placement": {"translation_mm": translation}}


def _synthetic(root: Path, scratch: Path) -> Record:
    """The project template with one bought part, PRT-0001, and two interfaces on it, and no concept selection,
    read and then with its requirements dropped in process. The part has no model source, no STEP and no recorded
    geometry, and the assembly's one subassembly places only PRT-0002, which has no part record, so the record
    holds no envelope."""
    design = _template(root)
    _place(design, _subassembly("PRT-0002"))
    ring = convert(LAMP_ARM_HW, scratch) / "parts" / "LMP-0011" / "part.yaml"
    text = ring.read_text(encoding="utf-8").replace("LMP-0011", "PRT-0001").replace("[DR-004]", "[]")
    (design / "parts" / "PRT-0001").mkdir(parents=True)
    (design / "parts" / "PRT-0001" / "part.yaml").write_text(text, encoding="utf-8")
    bom = (scratch / "design" / "bom.csv").read_text(encoding="utf-8").splitlines()
    row = next(line for line in bom if ",LMP-0011," in line).replace("LMP-0011", "PRT-0001")
    (design / "bom.csv").write_text(f"{bom[0]}\n{row}\n", encoding="utf-8")
    interfaces = [
        {
            "id": "IF-001",
            "type": "mounting",
            "from": "PRT-0001",
            "to": "work_surface",
            "description": "Sits.",
        },
        {"id": "IF-002", "type": "mounting", "from": "PRT-0001", "to": "shaft", "description": "Grips."},
    ]
    (design / "interfaces.yaml").write_text(yaml.safe_dump({"interfaces": interfaces}), encoding="utf-8")
    return _without_requirements(_record(root))


def _approved(root: Path, flow: Flow, scope: ItemScope) -> GateDecision:
    """The concept gate's approval on v3, written through the write boundary and read back."""
    _write_policy(root, {"policy_version": 1})
    context = RequestContext(flow, _policy(root, flow), Stage.specify, [], DIGEST, DAY, scope=scope)
    decision = decide(context, _request(to="concept", version="v3", approval=APPROVAL))
    front = _write(root, decision, flow).front
    assert isinstance(front, GateDecision)
    return front


def test_an_approval_of_two_interfaces_and_one_part_records_exactly_three_items(
    tmp_path: Path, hybrid: Flow
) -> None:
    root = tmp_path / "three"
    record = _synthetic(root, tmp_path / "lamp-arm")

    front = _approved(root, hybrid, item_scope(root, record))

    assert front.scope is not None
    assert [(item.kind.value, item.id, item.fingerprint) for item in front.scope.items] == [
        ("interface", "IF-001", "e4cae68b979798bbdf8c6c2f4846280eeab2b46098a8a3090f8490a62527980a"),
        ("interface", "IF-002", "43c8ffae98afafb3b2fa56be3d96008e0c84c85e3b192643d595e1456c2426e2"),
        ("part", "PRT-0001", "7333419c41c0e5b861bbed2b994659ba4391941f00ee535559bfe01346acf37d"),
    ]


# A gate decision in the 2.0.0 shape, as a legacy record holds it: no scope key.
UNSCOPED = """---
id: DR-001
kind: gate
title: intent approved
date: 2026-12-01
status: approved
gate: intent
stage: intent
version: v1
approval: {channel: chat, by: the owner, quote: Approved.}
---

# intent approved
"""


def test_a_record_with_none_of_the_kinds_records_an_empty_scope_apart_from_a_decision_with_none(
    tmp_path: Path, hybrid: Flow
) -> None:
    root = tmp_path / "empty"
    _template(root)
    scope = item_scope(root, _without_requirements(_record(root)))
    assert scope == ItemScope(())

    front = _approved(root, hybrid, scope)

    assert front.scope == ApprovalScope(items=[])
    written = next((root / DECISIONS).glob(f"{front.id}-*.md")).read_text(encoding="utf-8")
    assert "scope:\n  items: []\n" in written
    unscoped = decision_from_text("DR-001-intent-approved.md", UNSCOPED).front
    assert isinstance(unscoped, GateDecision) and unscoped.scope is None


def test_an_approval_with_an_incomplete_item_is_refused_naming_it_and_writes_nothing(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _write_policy(lamp_arm, {"policy_version": 1})
    missing = GateViewIncompleteItem(kind=ApprovedItemKind.concept, id="concept")
    scope = ItemScope(
        (ApprovedItem(kind=ApprovedItemKind.part, id="LMP-0001", fingerprint=LMP_0001),), (missing,)
    )
    context = RequestContext(hybrid, _policy(lamp_arm, hybrid), Stage.specify, [], DIGEST, DAY, scope=scope)

    refusal = _refused(lamp_arm, context, _request(to="concept", version="v3", approval=APPROVAL))

    assert [(f.code, f.path, f.subject) for f in refusal.findings()] == [
        ("approval.scope_incomplete", DECISIONS, None),
        ("approval.item_unreadable", "design/manufacturing/selection.yaml", "concept:concept"),
    ]


def test_an_approval_with_no_scope_computed_is_refused(lamp_arm: Path, hybrid: Flow) -> None:
    _write_policy(lamp_arm, {"policy_version": 1})
    context = RequestContext(hybrid, _policy(lamp_arm, hybrid), Stage.specify, [], DIGEST, DAY)

    refusal = _refused(lamp_arm, context, _request(to="concept", version="v3", approval=APPROVAL))

    assert (refusal.finding.code, refusal.finding.pointer) == ("approval.scope_incomplete", "/approval")


def test_a_model_less_bought_part_placed_in_a_subassembly_holds_an_envelope_that_moves_with_it(
    tmp_path: Path,
) -> None:
    root = tmp_path / "placed"
    _synthetic(root, tmp_path / "lamp-arm")
    design = root / "design"
    part = design / "parts" / "PRT-0001" / "part.yaml"
    data = yaml.safe_load(part.read_text(encoding="utf-8"))
    data["intent"]["route"] = {"status": "unknown", "reason": "not chosen yet", "question": "Q-001"}
    part.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    assert not (part.parent / "model.py").exists() and "bought_geometry" not in data
    _place(design, _subassembly("PRT-0001", translation=[0.0, 0.0, 0.0]))

    placed = item_scope(root, _without_requirements(_record(root)))

    assert placed.incomplete == ()
    before = _fingerprints(placed)
    assert sorted(before) == [
        ("envelope", "envelope"),
        ("interface", "IF-001"),
        ("interface", "IF-002"),
        ("part", "PRT-0001"),
    ]
    _place(design, _subassembly("PRT-0001", translation=[10.0, 0.0, 0.0]))

    after = _fingerprints(item_scope(root, _without_requirements(_record(root))))

    assert sorted(key for key in before if after[key] != before[key]) == [("envelope", "envelope")]


GUIDELINE = "design/manufacturing/guidelines/broken.yaml"


def test_a_refused_guideline_file_names_itself_on_each_incomplete_item_and_keeps_its_finding(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _ready(lamp_arm)
    # A set that meets its contract but whose nozzle interval is reversed: discovery refuses it, the read doesn't.
    reversed_set = guideline("fdm.nozzle.reversed", nozzle_diameter=nozzle(0.6, 0.4))
    put(lamp_arm / GUIDELINE.rsplit("/", 1)[0], "broken", reversed_set)
    before = _project(lamp_arm)

    scope = item_scope(lamp_arm, _record(lamp_arm))

    assert len(scope.incomplete) == 30
    assert {entry.path for entry in scope.incomplete} == {GUIDELINE}
    assert [(found.code, found.path) for found in scope.causes] == [("intent.guideline", GUIDELINE)]
    refused = _approve_intent(lamp_arm, intent_flow)

    assert refused.status is EnvelopeStatus.refused and refused.decision_id is None
    found = [(f.code, f.path) for f in refused.findings]
    assert found[0] == ("approval.scope_incomplete", DECISIONS)
    assert set(found[1:-3]) == {("approval.item_unreadable", GUIDELINE)}
    # the guideline file v1's snapshot doesn't hold follows FR-069's refusal (FR-024)
    assert found[-3:] == [
        ("intent.guideline", GUIDELINE),
        ("approval.scope_version_mismatch", DECISIONS),
        ("approval.scope_version_mismatch", GUIDELINE),
    ]
    assert _project(lamp_arm) == before


def test_a_refused_assembly_inventory_names_its_file_on_each_incomplete_item_and_keeps_its_finding(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _ready(lamp_arm)
    path = lamp_arm / "design" / "assembly.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["subassemblies"][0]["parent"] = "nowhere"
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    before = _project(lamp_arm)

    scope = item_scope(lamp_arm, _record(lamp_arm))

    assert len(scope.incomplete) == 30
    assert {entry.path for entry in scope.incomplete} == {"design/assembly.yaml"}
    assert scope.causes and all(found.path == "design/assembly.yaml" for found in scope.causes)
    refused = _approve_intent(lamp_arm, intent_flow)

    assert refused.status is EnvelopeStatus.refused and refused.decision_id is None
    causes = [(f.code, f.path) for f in scope.causes]
    mismatch = [
        ("approval.scope_version_mismatch", DECISIONS),
        ("approval.scope_version_mismatch", "design/assembly.yaml"),
    ]
    assert [(f.code, f.path) for f in refused.findings][-len(causes) - 2 :] == [*causes, *mismatch]
    assert _project(lamp_arm) == before


SCORES_PRINTED = "fa79ac5ad278223e633e533fea8df6bfaccacbfb1bb7aac78fdb3a8c5704037e"
SCORES = [
    {"preference": "PRF-001", "score": 90.0, "note": "Quiet."},
    {"preference": "PRF-002", "score": 10.5},
]


def test_a_candidate_with_scores_is_a_scores_item_fingerprinted_by_its_preference_scores(
    lamp_arm: Path,
) -> None:
    record = _record(lamp_arm)
    selection = record.manufacturing["selection"]
    data = as_json(selection)
    candidate = {
        "id": "printed",
        "title": "Printed arm",
        "architecture": "one printed arm",
        "parts": [
            {"PN": "LMP-0001", "material_profile": "petg", "route": [{"kind": "fdm", "capability": "h2d"}]}
        ],
        "evaluations": [{"requirement": "REQ-001", "outcome": "unknown", "method": "no data"}],
        "pros": ["cheap"],
        "cons": ["slow"],
        "tradeoffs": ["cost against time"],
        "preference_scores": SCORES,
    }
    data.update(
        status="assessed",
        assessment={"input_sha256": "a" * 64, "method": "selection 1", "date": "2026-01-01"},
        candidates=[candidate],
    )
    manufacturing = {**record.manufacturing, "selection": type(selection).model_validate(data)}

    found = _fingerprints(item_scope(lamp_arm, dataclasses.replace(record, manufacturing=manufacturing)))

    # The sha256 of the scores' canonical JSON, sorted keys and no spaces, as the shared digest forms it.
    assert found[("scores", "printed")] == SCORES_PRINTED


def _edit_design(root: Path, rel: str, change: Any) -> None:
    path = root / "design" / rel
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _moved(before: dict[tuple[str, str], str], after: dict[tuple[str, str], str]) -> list[tuple[str, str]]:
    return sorted(key for key in before if after[key] != before[key])


def test_the_concept_envelope_and_joint_items_are_the_digest_of_spec_007s_per_domain_fingerprints(
    lamp_arm: Path,
) -> None:
    record = _record(lamp_arm)
    side = current_side(lamp_arm, record, shipped_guidelines=None)
    assert isinstance(side, Side)
    subjects = fp.item_subject_fingerprints(side.record_view(), side.inventory, side.geometry)

    found = _fingerprints(item_scope(lamp_arm, record))

    assert (found[("concept", "concept")], found[("envelope", "envelope")], found[("joint", "J-002")]) == (
        fp.digest(subjects["concept"]),
        fp.digest(subjects["envelope"]),
        fp.digest(subjects["joint:J-002"]),
    )
    assert (found[("concept", "concept")], found[("envelope", "envelope")], found[("joint", "J-002")]) == (
        CONCEPT,
        ENVELOPE,
        J_002,
    )


def _set_text(data: Any) -> None:
    data["requirements"][0]["text"] = (
        "The lamp head shall pivot through at least 50 degrees in each direction."
    )


def _move_ring(data: Any) -> None:
    data["occurrences"][0]["placement"]["translation_mm"] = [0, 0, 22.0]


def _widen_elbow(data: Any) -> None:
    data["joints"][1]["max"] = 5


def test_changing_one_domain_of_the_concept_moves_only_the_concept_item(lamp_arm: Path) -> None:
    before = _fingerprints(item_scope(lamp_arm, _record(lamp_arm)))
    _edit_design(lamp_arm, "requirements.yaml", _set_text)

    after = _fingerprints(item_scope(lamp_arm, _record(lamp_arm)))

    assert _moved(before, after) == [("concept", "concept"), ("requirement", "REQ-001")]


def test_changing_one_domain_of_the_envelope_moves_the_envelope_item_and_the_items_that_reach_it(
    lamp_arm: Path,
) -> None:
    before = _fingerprints(item_scope(lamp_arm, _record(lamp_arm)))
    _edit_design(lamp_arm, "assembly.yaml", _move_ring)

    after = _fingerprints(item_scope(lamp_arm, _record(lamp_arm)))

    assert _moved(before, after) == [
        ("envelope", "envelope"),
        ("interface", "IF-001"),
        ("interface", "IF-003"),
        ("interface", "IF-005"),
        ("part", "LMP-0001"),
        ("part", "LMP-0002"),
        ("part", "LMP-0003"),
        ("part", "LMP-0004"),
        ("part", "LMP-0005"),
        ("part", "LMP-0006"),
        ("part", "LMP-0007"),
        ("part", "LMP-0011"),
    ]


def test_changing_one_domain_of_one_joint_moves_that_joint_item_and_the_items_that_reach_it(
    lamp_arm: Path,
) -> None:
    before = _fingerprints(item_scope(lamp_arm, _record(lamp_arm)))
    _edit_design(lamp_arm, "assembly.yaml", _widen_elbow)

    after = _fingerprints(item_scope(lamp_arm, _record(lamp_arm)))

    assert _moved(before, after) == [
        ("envelope", "envelope"),
        ("interface", "IF-001"),
        ("interface", "IF-003"),
        ("interface", "IF-005"),
        ("joint", "J-002"),
        ("part", "LMP-0001"),
        ("part", "LMP-0002"),
        ("part", "LMP-0003"),
        ("part", "LMP-0004"),
        ("part", "LMP-0005"),
        ("part", "LMP-0006"),
        ("part", "LMP-0007"),
    ]
