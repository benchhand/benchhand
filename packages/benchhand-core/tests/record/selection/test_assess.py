# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The selection assessment (spec 013 FR-006, FR-008, FR-018, FR-050, FR-064, FR-066, FR-067, FR-075; SC-005,
SC-006): `selection.assess` over the lamp-arm record, rewritten per case as a user's edit would.

Ported from the prototype's `test_selection.py` (reference/skills/cad-record/tests):
`an_unassessed_use_case_allows_only_a_conditional_report`, `the_report_is_read_only`,
`the_report_is_deterministic_and_renders_every_column`, `findings_and_recommendations_follow_the_record_schemas`,
`an_invalid_or_missing_record_exits_2` and `a_record_of_an_unsupported_version_is_invalid_and_not_assessed`.
Every case runs through `run`, which checks that the record tree is byte-identical after it (SC-005)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.record.selection_assessment_schema import (
    MissingFact1,
    MissingFact2,
    Outcome,
    Status,
    Status13,
)
from benchhand_contracts.validation import violations
from benchhand_core.record.evidence.fingerprints import digest
from benchhand_core.record.selection.assess import SelectionAssessment, SelectionRun, assess
from benchhand_core.record.selection.digest import ASSESSMENT_STALE, input_digest
from benchhand_core.record.selection.reader import read_typed
from benchhand_core.record.selection.rules.eligibility import CHOICE_ELIMINATED

from .support import (
    DESIGN,
    FIRST_PART,
    SECOND_PART,
    Fixture,
    approval,
    candidate,
    capability,
    confirmed,
    cpart,
    criterion,
    edit_yaml,
    evaluation,
    known,
    material,
    requirement,
    set_part,
    step,
    tree_digest,
    write_record,
)

SCHEMA = "https://benchhand.github.io/benchhand/contracts/record/selection-assessment.schema.json"
STRENGTH = criterion("yield_strength", ">=", 100, "MPa")
STIFFNESS = criterion("youngs_modulus", ">=", 2, "GPa")


def run(root: Path) -> SelectionRun:
    """`assess(root)`, checking that the record tree is byte-identical after it (FR-006, SC-005)."""
    before = tree_digest(root)
    found = assess(root)
    assert tree_digest(root) == before, "selection.assess never writes the record"
    return found


def report_of(root: Path) -> SelectionAssessment:
    found = run(root)
    assert found.report is not None, found.findings
    assert found.findings == ()
    return found.report


def payload(report: SelectionAssessment) -> dict[str, Any]:
    return report.model_dump(mode="json", by_alias=True, exclude_none=True)


def printed(ident: str, pn: str, outcome: str, crit: dict[str, Any] = STRENGTH) -> dict[str, Any]:
    return candidate(
        ident,
        [cpart(pn, "tst_polymer_g", step("fdm", "tst_printer", "local"))],
        evaluations=[evaluation(crit_requirement(crit), outcome, crit)],
    )


def machined(ident: str, pn: str, outcome: str, crit: dict[str, Any] = STRENGTH) -> dict[str, Any]:
    return candidate(
        ident,
        [cpart(pn, "tst_metal_h", step("cnc", "tst_mill", "outsourced"))],
        evaluations=[evaluation(crit_requirement(crit), outcome, crit)],
    )


def crit_requirement(crit: dict[str, Any]) -> str:
    return "REQ-001" if crit is STRENGTH else "REQ-002"


def bracket(*candidates: dict[str, Any], **selection: Any) -> Fixture:
    """A strength requirement on the first part and a stiffness requirement on the second, with a printer, a
    mill and their approvals. Each candidate states its own authored result."""
    return Fixture(
        requirements=[
            requirement("REQ-001", subjects=[{"PN": FIRST_PART}], acceptance=[STRENGTH]),
            requirement("REQ-002", subjects=[{"PN": SECOND_PART}], acceptance=[STIFFNESS]),
        ],
        materials=[material("tst_polymer_g"), material("tst_metal_h", "wrought")],
        capabilities=[
            capability("tst_printer", "fdm", [approval("tst_polymer_g", operations=["print"])]),
            capability("tst_mill", "cnc", [approval("tst_metal_h", operations=["machine"])], "outsourced"),
        ],
        candidates=list(candidates),
        selection=selection,
    )


def ready_use_case(root: Path) -> None:
    """Make the lamp-arm use case support a final choice: confirmed by a decision, with a known service class,
    and none of its open questions material to the choice or to safety."""

    def confirm(data: dict[str, Any]) -> None:
        data["use_case"].update(
            status="confirmed", decision="DR-001", service_class=known("working_prototype")
        )

    def settle(data: dict[str, Any]) -> None:
        for question in data["open_questions"]:
            question.update(material_to_choice=False, safety_relevant=False)

    edit_yaml(root / DESIGN / "product.yaml", confirm)
    edit_yaml(root / DESIGN / "requirements.yaml", settle)


def set_question(root: Path, ident: str, **flags: bool) -> None:
    def change(data: dict[str, Any]) -> None:
        next(q for q in data["open_questions"] if q["id"] == ident).update(flags)

    edit_yaml(root / DESIGN / "requirements.yaml", change)


def selection_yaml(root: Path, change: Callable[[Any], None]) -> None:
    edit_yaml(root / DESIGN / "manufacturing/selection.yaml", change)


def record_current_digest(root: Path) -> None:
    """Record the digest of the current inputs in selection.yaml, as an assessment made now would."""
    read = read_typed(root)
    assert read.record is not None, read.findings
    current = input_digest(read.record)
    selection_yaml(root, lambda data: data["assessment"].update(input_sha256=current))


def test_an_unassessed_use_case_allows_only_a_conditional_report(lamp_arm: Path) -> None:
    """`test_selection.py` lines 126 to 149 (FR-008): the lamp arm's use case is unconfirmed, its service class
    unknown and its open questions material, so a print that meets REQ-001 is only a conditional primary, and
    each missing fact names the question that tracks it."""
    write_record(lamp_arm, bracket(printed("convenient_print", FIRST_PART, "pass")))

    report = report_of(lamp_arm)

    [decision] = report.decisions
    [entry] = decision.candidates
    assert (entry.id, entry.status) == ("convenient_print", Status13.final), "the print itself meets REQ-001"
    recommendation = decision.recommendation
    assert (recommendation.primary, recommendation.conditional) == ("convenient_print", True)
    assert (
        recommendation.reason == "the use case is incomplete: only a conditional recommendation is possible"
    )
    assert report.use_case.ready is False
    missing = {m.fact: m for m in report.use_case.missing}
    service = missing["service_class"]
    assert (service.question, service.safety_relevant) == ("Q-001", True)
    temperature = missing["environment.temperature"]
    assert temperature.question == "Q-003"
    assert temperature.material_to_choice or temperature.safety_relevant
    assert report.use_case.open_questions[:2] == ["Q-001", "Q-002"]


def test_a_ready_use_case_lets_a_final_candidate_be_the_final_primary(lamp_arm: Path) -> None:
    write_record(lamp_arm, bracket(machined("machined", FIRST_PART, "pass")))
    ready_use_case(lamp_arm)

    report = report_of(lamp_arm)

    assert report.use_case.ready is True
    assert report.use_case.open_questions == []
    [decision] = report.decisions
    assert (decision.recommendation.primary, decision.recommendation.conditional) == ("machined", False)


def test_a_must_requirement_on_a_renamed_occurrence_keeps_the_recommendation_conditional(
    lamp_arm: Path,
) -> None:
    """A must requirement scoped to a PN and an occurrence that no longer resolves (it was renamed) is never
    dropped: whether it is on the candidate part is unknown, so the candidate and the recommendation are
    conditional, even with a ready use case, every other constraint met and an authored pass on it."""
    chosen = machined("machined", FIRST_PART, "pass")
    chosen["evaluations"].append(evaluation("REQ-003", "pass", STRENGTH))
    fixture = bracket(chosen)
    renamed = requirement(
        "REQ-003", subjects=[{"PN": FIRST_PART, "occurrence": "@renamed-away"}], acceptance=[STRENGTH]
    )
    fixture.requirements.append(renamed)
    write_record(lamp_arm, fixture)
    ready_use_case(lamp_arm)

    found = run(lamp_arm)

    assert found.report is not None, found.findings
    assert found.report.use_case.ready is True
    [decision] = found.report.decisions
    [entry] = decision.candidates
    assert (entry.id, entry.status) == ("machined", Status13.conditional)
    assert (decision.recommendation.primary, decision.recommendation.conditional) == ("machined", True)
    assert "REQ-003" in decision.recommendation.reason
    assert "selection.occurrence_unresolved" in {f.code for f in found.report.findings}


def test_a_must_requirement_also_scoped_to_a_known_part_stays_conditional_when_one_occurrence_is_renamed(
    lamp_arm: Path,
) -> None:
    """A second subject that names the part directly makes the requirement apply, but the renamed occurrence
    still leaves its scope unknown: the authored pass doesn't make the candidate or the recommendation final."""
    chosen = machined("machined", FIRST_PART, "pass")
    chosen["evaluations"].append(evaluation("REQ-003", "pass", STRENGTH))
    fixture = bracket(chosen)
    mixed = requirement(
        "REQ-003",
        subjects=[{"PN": FIRST_PART}, {"PN": FIRST_PART, "occurrence": "@renamed-away"}],
        acceptance=[STRENGTH],
    )
    fixture.requirements.append(mixed)
    write_record(lamp_arm, fixture)
    ready_use_case(lamp_arm)

    found = run(lamp_arm)

    assert found.report is not None, found.findings
    [decision] = found.report.decisions
    [entry] = decision.candidates
    assert (entry.id, entry.status) == ("machined", Status13.conditional)
    assert (decision.recommendation.primary, decision.recommendation.conditional) == ("machined", True)
    assert "selection.occurrence_unresolved" in {f.code for f in found.report.findings}


@pytest.mark.parametrize("flag", ["material_to_choice", "safety_relevant"])
def test_an_open_question_material_to_the_choice_or_safety_keeps_the_recommendation_conditional(
    lamp_arm: Path, flag: str
) -> None:
    """FR-066: one open question with either flag set holds back an otherwise final choice and is named. Q-003
    tracks the operating temperature and the heat sources."""
    write_record(lamp_arm, bracket(machined("machined", FIRST_PART, "pass")))
    ready_use_case(lamp_arm)
    set_question(lamp_arm, "Q-003", **{flag: True})

    report = report_of(lamp_arm)

    assert report.use_case.ready is False
    assert report.use_case.open_questions == ["Q-003"]
    tracked = sorted(m.fact for m in report.use_case.missing if m.question == "Q-003")
    assert tracked == ["environment.heat_sources", "environment.temperature"]
    assert all(getattr(m, flag) is True for m in report.use_case.missing if m.question == "Q-003")
    [decision] = report.decisions
    assert (decision.recommendation.primary, decision.recommendation.conditional) == ("machined", True)


def test_a_missing_fact_no_question_tracks_holds_the_use_case_back(lamp_arm: Path) -> None:
    """An unknown fact with no question can't be settled, so the use case is not ready."""
    write_record(lamp_arm, bracket(machined("machined", FIRST_PART, "pass")))
    ready_use_case(lamp_arm)
    edit_yaml(
        lamp_arm / DESIGN / "product.yaml",
        lambda data: data["use_case"]["environment"].update(
            uv={"status": "unknown", "reason": "TST: untracked"}
        ),
    )

    report = report_of(lamp_arm)

    assert report.use_case.ready is False
    [untracked] = [m for m in report.use_case.missing if m.fact == "environment.uv"]
    assert isinstance(untracked, MissingFact2)
    assert untracked.question is None
    assert report.decisions[0].recommendation.conditional is True


def test_a_missing_fact_no_question_tracks_could_change_the_choice_and_safety(lamp_arm: Path) -> None:
    """FR-008, FR-066: a fact no question tracks has no flags to read, so the report sets both, as the
    prototype's `could_change_choice_or_safety` does, and the payload still meets its contract."""
    write_record(lamp_arm, bracket(machined("machined", FIRST_PART, "pass")))
    ready_use_case(lamp_arm)
    edit_yaml(
        lamp_arm / DESIGN / "product.yaml",
        lambda data: data["use_case"]["environment"].update(
            uv={"status": "unknown", "reason": "TST: untracked"}
        ),
    )

    report = report_of(lamp_arm)

    [untracked] = [m for m in report.use_case.missing if m.fact == "environment.uv"]
    assert untracked == MissingFact2(fact="environment.uv", material_to_choice=True, safety_relevant=True)
    dumped = payload(report)
    assert {"fact": "environment.uv", "material_to_choice": True, "safety_relevant": True} in dumped["use_case"][
        "missing"
    ]
    assert violations(SCHEMA, dumped) == []


def test_a_missing_fact_whose_question_is_not_in_the_record_could_change_the_choice(lamp_arm: Path) -> None:
    """A fact that names a question the record doesn't hold has no flags to read, so both are set."""
    write_record(lamp_arm, bracket(machined("machined", FIRST_PART, "pass")))
    edit_yaml(
        lamp_arm / DESIGN / "product.yaml",
        lambda data: data["use_case"]["environment"].update(
            uv={"status": "unknown", "reason": "TST: dangling", "question": "Q-999"}
        ),
    )

    report = report_of(lamp_arm)

    [dangling] = [m for m in report.use_case.missing if m.fact == "environment.uv"]
    assert dangling == MissingFact1(
        fact="environment.uv", question="Q-999", material_to_choice=True, safety_relevant=True
    )


def test_the_report_is_read_only(lamp_arm: Path) -> None:
    """`test_selection.py` lines 151 to 158 (FR-006): the record tree is byte-identical after the assessment, of
    the unassessed record and of a stale confirmed one."""
    write_record(lamp_arm, bracket(printed("convenient_print", FIRST_PART, "pass")))
    before = tree_digest(lamp_arm)

    assert run(lamp_arm).report is not None
    selection_yaml(lamp_arm, lambda data: data.update(confirmed("convenient_print")))
    assert run(lamp_arm).report is not None

    assert tree_digest(lamp_arm) != before, "the second case edits selection.yaml itself"


def test_the_report_is_deterministic_and_sorted(lamp_arm: Path) -> None:
    """`test_selection.py` lines 482 to 494 (FR-018, FR-050): two runs give byte-identical payloads with the same
    report_sha256, the digest of the payload without it. Decisions come by part, candidates by id and
    evaluations by subject, whatever order the record lists them in."""
    write_record(
        lamp_arm,
        bracket(
            printed("second_print", SECOND_PART, "pass", STIFFNESS),
            printed("printed", FIRST_PART, "fail"),
            machined("machined", FIRST_PART, "pass"),
        ),
    )

    first, second = report_of(lamp_arm), report_of(lamp_arm)

    assert json.dumps(payload(first)) == json.dumps(payload(second))
    assert first.report_sha256 == second.report_sha256
    unhashed = {key: value for key, value in payload(first).items() if key != "report_sha256"}
    assert first.report_sha256 == digest(unhashed)
    assert [d.part for d in first.decisions] == [FIRST_PART, SECOND_PART]
    assert [c.id for c in first.decisions[0].candidates] == ["machined", "printed"]
    assert [c.status for c in first.decisions[0].candidates] == [Status13.final, Status13.eliminated]
    for entry in (c for d in first.decisions for c in d.candidates):
        subjects = [e.subject.id for e in entry.evaluations]
        assert subjects == sorted(subjects)


def test_the_report_follows_its_contract(lamp_arm: Path) -> None:
    """`test_selection.py` lines 469 to 479: the payload validates against `record/selection-assessment`, with a
    recorded choice eliminated and a stale assessment so that the findings are not empty."""
    write_record(
        lamp_arm,
        bracket(
            printed("printed", FIRST_PART, "fail"),
            machined("machined", FIRST_PART, "pass"),
            **confirmed("printed"),
        ),
    )

    report = report_of(lamp_arm)

    assert violations(SCHEMA, payload(report)) == []
    assert sorted(f.code for f in report.findings) == [ASSESSMENT_STALE, CHOICE_ELIMINATED]


def test_the_recorded_assessment_is_reported_with_its_currency(lamp_arm: Path) -> None:
    write_record(lamp_arm, bracket(machined("machined", FIRST_PART, "pass"), **confirmed("machined")))
    record_current_digest(lamp_arm)

    report = report_of(lamp_arm)

    recorded = report.recorded
    assert (recorded.status, recorded.decision, recorded.current) == (Status.confirmed, "DR-001", True)
    assert recorded.input_sha256 == report.input_sha256
    assert report.findings == []


def test_a_record_with_no_selection_document_reports_it_absent(lamp_arm: Path) -> None:
    (lamp_arm / DESIGN / "manufacturing/selection.yaml").unlink()

    report = report_of(lamp_arm)

    assert (report.recorded.status, report.recorded.input_sha256, report.recorded.current) == (
        Status.absent,
        None,
        False,
    )
    assert report.decisions == []


def test_a_value_of_the_wrong_shape_gives_one_schema_finding_and_no_report(lamp_arm: Path) -> None:
    """SC-006, IR-080: a list where `recommendation.primary` is one id is the loader's finding, not a crash."""
    write_record(lamp_arm, bracket(machined("machined", FIRST_PART, "pass"), **confirmed("machined")))
    selection_yaml(lamp_arm, lambda data: data["recommendation"].update(primary=["machined", "printed"]))

    found = run(lamp_arm)

    assert found.report is None
    [finding] = found.findings
    assert (finding.code, finding.path) == ("record.schema", "design/manufacturing/selection.yaml")


def test_a_document_with_several_violations_gives_only_the_loaders_first_finding(lamp_arm: Path) -> None:
    """SC-006: `selection.yaml` holding `{}` lacks both `status` and `candidates`. The loader reports each
    violation; `assess()` returns exactly one finding, the loader's first."""
    (lamp_arm / DESIGN / "manufacturing/selection.yaml").write_text("{}\n", encoding="utf-8")
    loaded = read_typed(lamp_arm)
    assert len(loaded.findings) >= 2, loaded.findings

    found = run(lamp_arm)

    assert found.report is None
    assert found.findings == loaded.findings[:1]
    [finding] = found.findings
    assert (finding.code, finding.path) == ("record.schema", "design/manufacturing/selection.yaml")


def test_a_record_of_an_unsupported_version_gives_one_finding_and_no_report(lamp_arm: Path) -> None:
    """`test_selection.py` lines 584 to 598: the record is refused by its version and not assessed."""
    product = lamp_arm / DESIGN / "product.yaml"
    product.write_text(
        product.read_text(encoding="utf-8").replace("record_version: 3", "record_version: 2"),
        encoding="utf-8",
    )

    found = run(lamp_arm)

    assert found.report is None
    [finding] = found.findings
    assert (finding.code, finding.path) == ("record.version_unsupported", "design/product.yaml")


def test_a_missing_record_gives_one_finding_and_no_report(tmp_path: Path) -> None:
    """`test_selection.py` lines 573 to 582, the missing half: a project with no design/ is not assessed."""
    found = run(tmp_path)

    assert found.report is None
    [finding] = found.findings
    assert (finding.code, finding.path) == ("record.missing", "design")


def test_a_candidate_on_an_undeclared_material_profile_is_conditional(lamp_arm: Path) -> None:
    """`test_selection.py` lines 573 to 582, the invalid half: the prototype refused the record. The contract
    lets a candidate name any profile id, so the profile it names but the record lacks is an unproduced fact."""
    fixture = bracket(machined("machined", FIRST_PART, "pass"))
    fixture.candidates[0]["parts"][0]["material_profile"] = "tst_undeclared"
    write_record(lamp_arm, fixture)

    report = report_of(lamp_arm)

    [entry] = report.decisions[0].candidates
    assert entry.status is Status13.conditional
    [form] = [e for e in entry.evaluations if e.subject.id == "material_form"]
    assert (form.outcome, form.reason) == (Outcome.unknown, "tst_undeclared is not declared")


# Edits of record fields outside DIGEST_SCOPE (FR-067's rules layer). Each keeps the record valid.
def append_to_decision(root: Path) -> None:
    path = root / DESIGN / "decisions/DR-003-press-fit-pivot-pins.md"
    path.write_text(path.read_text(encoding="utf-8") + "\nTST.\n", encoding="utf-8")


OUTSIDE_SCOPE: dict[str, Callable[[Path], None]] = {
    "product.general_tolerance": lambda root: edit_yaml(
        root / DESIGN / "product.yaml", lambda d: d.update(general_tolerance="ISO 2768-f")
    ),
    "parts.*.title": lambda root: set_part(root, FIRST_PART, lambda d: d.update(title="TST changed")),
    "parts.*.mass_target": lambda root: set_part(root, FIRST_PART, lambda d: d.update(mass_target=999)),
    "parts.*.finish": lambda root: set_part(root, FIRST_PART, lambda d: d.update(finish="TST changed")),
    "parts.*.intent.color": lambda root: set_part(
        root, FIRST_PART, lambda d: d["intent"].update(color="#FF8000")
    ),
    "assembly.joints": lambda root: edit_yaml(
        root / DESIGN / "assembly.yaml", lambda d: d["joints"][0].update(max=70)
    ),
    "decisions": lambda root: append_to_decision(root),
    "manufacturing.selection.status": lambda root: selection_yaml(
        root, lambda d: d.update(status="assessed")
    ),
    "manufacturing.selection.recommendation": lambda root: selection_yaml(
        root, lambda d: d["recommendation"].update(primary="printed")
    ),
    "manufacturing.selection.assessment": lambda root: selection_yaml(
        root, lambda d: d["assessment"].update(method="TST 2", date="2026-12-12", decision="DR-002")
    ),
}


def rule_outputs(report: SelectionAssessment) -> dict[str, Any]:
    data = payload(report)
    return {key: data[key] for key in ("input_sha256", "use_case", "decisions")}


@pytest.mark.parametrize("field", sorted(OUTSIDE_SCOPE))
def test_a_field_outside_the_selection_inputs_changes_no_rule_output(lamp_arm: Path, field: str) -> None:
    """FR-067's rules layer: input_sha256, use_case, the decisions and each recommendation stay as they were."""
    write_record(
        lamp_arm,
        bracket(
            printed("printed", FIRST_PART, "fail"),
            machined("machined", FIRST_PART, "pass"),
            **confirmed("machined"),
        ),
    )
    before = rule_outputs(report_of(lamp_arm))

    OUTSIDE_SCOPE[field](lamp_arm)

    assert rule_outputs(report_of(lamp_arm)) == before


DISPLAYED = ("recorded", "report_sha256")
DISPLAY_FINDINGS = (CHOICE_ELIMINATED, ASSESSMENT_STALE)

# Edits of the recorded metadata only (FR-067's display layer, FR-075), each with the finding it adds.
RECORDED_METADATA: dict[str, tuple[Callable[[Path], None], str | None]] = {
    "status": (lambda root: selection_yaml(root, lambda d: d.update(status="assessed")), None),
    "recommendation": (
        lambda root: selection_yaml(root, lambda d: d["recommendation"].update(primary="printed")),
        CHOICE_ELIMINATED,
    ),
    "assessment": (
        lambda root: selection_yaml(
            root, lambda d: d["assessment"].update(method="TST 2", date="2026-12-12", decision="DR-002")
        ),
        None,
    ),
    "assessment.input_sha256": (
        lambda root: selection_yaml(root, lambda d: d["assessment"].update(input_sha256="f" * 64)),
        ASSESSMENT_STALE,
    ),
}


def displayed_apart(report: SelectionAssessment) -> dict[str, Any]:
    data = {key: value for key, value in payload(report).items() if key not in DISPLAYED}
    data["findings"] = [f for f in data["findings"] if f["code"] not in DISPLAY_FINDINGS]
    return data


@pytest.mark.parametrize("field", sorted(RECORDED_METADATA))
def test_recorded_metadata_changes_only_the_displayed_fields(lamp_arm: Path, field: str) -> None:
    """FR-067's display layer and FR-075: from a current confirmed choice, changing only the recorded status,
    recommendation or assessment leaves input_sha256 as it was and changes nothing but `recorded`, the
    choice_eliminated and assessment_stale findings and report_sha256. A recorded digest that stops matching
    adds assessment_stale (`test_selection.py` lines 282 to 294)."""
    write_record(
        lamp_arm,
        bracket(
            printed("printed", FIRST_PART, "fail"),
            machined("machined", FIRST_PART, "pass"),
            **confirmed("machined"),
        ),
    )
    record_current_digest(lamp_arm)
    before = report_of(lamp_arm)
    assert before.findings == []
    edit, added = RECORDED_METADATA[field]

    edit(lamp_arm)
    after = report_of(lamp_arm)

    assert after.input_sha256 == before.input_sha256
    assert displayed_apart(after) == displayed_apart(before)
    assert [f.code for f in after.findings] == ([added] if added else [])
    assert after.report_sha256 != before.report_sha256


def test_an_edited_copy_is_assessed_on_its_own_inputs(lamp_arm: Path, tmp_path: Path) -> None:
    """Two projects that differ in one selection input give different input and report digests."""
    write_record(lamp_arm, bracket(machined("machined", FIRST_PART, "pass")))
    copy = tmp_path / "copy"
    shutil.copytree(lamp_arm / DESIGN, copy / DESIGN)
    edit_yaml(copy / DESIGN / "requirements.yaml", lambda d: d["requirements"][0].update(text="TST changed"))

    one, other = report_of(lamp_arm), report_of(copy)

    assert one.input_sha256 != other.input_sha256
    assert one.report_sha256 != other.report_sha256
