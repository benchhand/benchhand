# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The profile check (spec 005, FR-008, FR-047, FR-082 and FR-087; SC-001 and SC-002).

Ported from the `Check` cases of `reference/skills/cad-flow/tests/test_flow_profile.py` and the `Gate`,
`SchemaContract` and `BareYaml` cases of `reference/skills/cad-record/tests/test_flow_profile_gate.py`. The
questions and applicability cases are in `test_questions.py`, the `Record` cases in `test_record.py` and the
`Conflicts` cases in `test_conflicts.py`; each module names its own. Here:

- `Check`: a complete profile passes (the two `no_finding` tests); a missing profile (at stage ground); a decision
  missing or not accepted (`a_cited_decision_with_no_record`, `does_not_approve`); a recorded profile passes its
  own check; the FDM questions follow the record.
- `Gate`: a complete profile passes; a missing profile; no decision cited; a decision that doesn't approve, with
  the approvals reason; only the cited decision is judged; no `asked` state; one question unasked; an unknown
  provenance; `asked` keys of mixed types; an accepted default that differs; the FDM and print-in-place
  applicability.
- `SchemaContract`: the FEA shape and the two provenances, as the product's named read finding.

Where the port differs from the oracle, and why (SC-001):

- The stage cases belong to spec 001, whose flow rules decide from which stage a profile finding blocks (FR-008;
  005-M10): the stage loop of `Check.test_a_missing_profile_blocks_from_specify_on`, `Gate.test_a_missing_profile_
  blocks_from_specify_on`, `Gate.test_a_complete_profile_with_an_approving_decision_passes_at_every_stage` and
  `Gate.test_a_profile_with_no_asked_state_blocks_on_every_start_question_from_specify_on` (each ported without
  it), `Gate.test_a_build_checks_at_layout_at_the_earliest`, `Gate.test_the_stage_argument_overrides_the_recorded_
  stage`, and the unknown stage of `Check.test_check_exits_2_without_a_readable_record_or_with_an_unknown_stage`,
  since the check takes no stage.
- That case's other half, a record that can't be read, becomes a named finding (RULE-08, FR-047).
- `Check.test_the_lamp_arm_example_records_a_profile_that_passes_the_check`: the lamp-arm record holds the
  prototype's yes or no storage answer, `flow.profile.storage_results_in_git`, and no answer to spec 003's
  three-value choice (FR-087). It no longer passes: it gives the warning `profile.storage_superseded` and
  `profile.not_asked` at the storage question, and nothing else.
- `SchemaContract.test_a_fea_setting_needs_a_boolean_enabled_and_is_otherwise_not_assessed`: the product contract
  refuses an FEA setting without a boolean `enabled` as the record is read, so no setting is "not assessed".
- `SchemaContract.test_the_print_in_place_block_of_an_interface_names_joints_faces_and_how_they_break_free` and
  `test_a_requirement_verification_names_the_step_that_verifies_it` test the prototype's schemas, not the profile.
  Record version 3's contracts hold those shapes (`contracts/record/interfaces.tsp` and `requirements.tsp`) and are
  tested with their examples; `test_conflicts.py` reads a print-in-place joint and a verification step through
  them.
- `SchemaContract.test_fdm_is_the_iso_52900_material_extrusion_category`: record version 3 maps no profile process
  to an ISO/ASTM 52900 category. `contracts/record/product.tsp` declares the union and nothing uses it yet.
- `BareYaml`: the prototype read YAML 1.1, where a bare `on`, `off`, `yes` or `no` is a boolean. A bare word in a
  two-state field is its value here too (`a_bare_word_is_the_value_of_a_two_state_field`, ported below). The
  prototype blocked a bare word in a field of more than two states (`flow.profile_unquoted`). The record reader of
  version 3 judges such a word by the field's contract, so a bare word where a string is due is the product's named
  read finding (ported below), and the recorder writes every string quoted (`test_record.py`).
  `flow.profile_unquoted` has no counterpart.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record import documents, validate
from benchhand_core.record.finding import Finding
from benchhand_core.record.model import as_json
from benchhand_core.record.profile.check import check_profile
from benchhand_core.record.profile.recorder import Recording, record_profile
from benchhand_core.record.store import read_record

from .conftest import approve_answers

PRODUCT = documents.PRODUCT.path
FDM = "processes/fdm"
MACHINING_ASKED = ["fea", "stack_up", "critique", "storage/sealed_binaries"]
FDM_ASKED = [
    f"{FDM}/supports",
    f"{FDM}/overhang_deg",
    f"{FDM}/bridge_mm",
    f"{FDM}/min_wall_mm",
    f"{FDM}/min_feature_mm",
    f"{FDM}/warp",
    f"{FDM}/orientation",
    f"{FDM}/cosmetic_faces",
    f"{FDM}/print_in_place",
]


def edit(root: Path, path: str, change: Callable[[Any], None]) -> None:
    file = root / path
    data = yaml.safe_load(file.read_text(encoding="utf-8"))
    change(data)
    file.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    approve_answers(root)


def edit_profile(root: Path, change: Callable[[Any], None]) -> None:
    edit(root, PRODUCT, lambda product: change(product["flow"]["profile"]))


def codes(findings: list[Finding]) -> list[tuple[str, str | None, str | None]]:
    return [(finding.code, finding.path, finding.pointer) for finding in findings]


def asked(key: str) -> str:
    return "/flow/profile/asked/" + key.replace("~", "~0").replace("/", "~1")


def decision_file(root: Path, decision: str) -> Path:
    (file,) = (root / documents.DECISIONS_DIR).glob(f"{decision}-*.md")
    return file


# --- a complete profile -------------------------------------------------------------------------------------------


def test_a_recorded_machining_only_profile_with_its_approving_decision_gives_no_finding(
    machining: Path,
) -> None:
    assert check_profile(machining) == []
    assert set(yaml.safe_load((machining / PRODUCT).read_text())["flow"]["profile"]["asked"]) == set(
        MACHINING_ASKED
    )


def test_a_recorded_printing_profile_with_its_approving_decision_gives_no_finding(printing: Path) -> None:
    assert check_profile(printing) == []


def test_a_profile_the_recorder_writes_from_the_users_answers_passes_its_own_check(lamp_arm: Path) -> None:
    answers = {
        "/flow/profile/fea": {"enabled": True, "mode": "fast", "fast_band_pct": 5},
        "/storage/sealed_binaries": "lfs",
    }
    every = [
        "/flow/profile/stack_up",
        "/flow/profile/critique",
        *(f"/flow/profile/{key}" for key in FDM_ASKED),
    ]
    result = record_profile(lamp_arm, Recording(answers=answers, accepted=every))
    assert result.findings == []
    assert check_profile(lamp_arm) == []


# --- FR-008 ---------------------------------------------------------------------------------------------------


def test_a_missing_profile_gives_one_finding_at_the_profile_whatever_the_stage(template: Path) -> None:
    assert yaml.safe_load((template / PRODUCT).read_text())["flow"]["stage"] == "ground"
    assert codes(check_profile(template)) == [("profile.missing", PRODUCT, "/flow/profile")]


def test_a_profile_citing_no_decision_gives_one_finding_at_the_decision(machining: Path) -> None:
    edit_profile(machining, lambda profile: profile.pop("decision"))
    assert codes(check_profile(machining)) == [
        ("profile.decision_missing", PRODUCT, "/flow/profile/decision")
    ]


def test_a_cited_decision_with_no_record_gives_one_finding_that_says_so(machining: Path) -> None:
    edit_profile(machining, lambda profile: profile.update(decision="DR-009"))
    findings = check_profile(machining)
    assert codes(findings) == [("decision.reference", PRODUCT, "/flow/profile/decision")]
    assert "DR-009 has no readable record" in findings[0].message


def test_a_cited_decision_that_does_not_approve_gives_the_approvals_reason(machining: Path) -> None:
    file = decision_file(machining, "DR-001")
    file.write_text(
        file.read_text(encoding="utf-8").replace("status: accepted", "status: proposed"), encoding="utf-8"
    )
    findings = check_profile(machining)
    assert codes(findings) == [("decision.not_approving", PRODUCT, "/flow/profile/decision")]
    assert "flow/profile cites DR-001, a design decision with status proposed" in findings[0].message
    assert "only an approving decision sets the flow profile" in findings[0].message


def test_an_answer_changed_after_its_decision_is_one_stale_decision_finding(machining: Path) -> None:
    """The recorded decision approved `stack_up: auto` as an accepted default; an edit to `off`, answered by the
    user, that records nothing leaves it approving other answers (record/decision 2.4.0, `subject_digest`), so the
    check names it at the citation."""
    file = machining / PRODUCT
    data = yaml.safe_load(file.read_text(encoding="utf-8"))
    data["flow"]["profile"]["stack_up"] = "off"
    data["flow"]["profile"]["asked"]["stack_up"] = "user"
    file.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    findings = check_profile(machining)
    assert codes(findings) == [("profile.decision_stale", PRODUCT, "/flow/profile/decision")]
    assert "DR-001" in findings[0].message


def test_only_the_cited_decision_is_judged(machining: Path) -> None:
    text = decision_file(machining, "DR-001").read_text(encoding="utf-8")
    other = text.replace("DR-001", "DR-002").replace("status: accepted", "status: proposed")
    (machining / documents.DECISIONS_DIR / "DR-002-another.md").write_text(other, encoding="utf-8")
    assert check_profile(machining) == []


def test_one_question_without_an_asked_entry_gives_one_finding_at_its_entry(machining: Path) -> None:
    edit_profile(machining, lambda profile: profile["asked"].pop("fea"))
    findings = check_profile(machining)
    assert codes(findings) == [("profile.not_asked", PRODUCT, "/flow/profile/asked/fea")]


def test_the_storage_question_without_an_asked_entry_gives_one_finding_at_its_entry(machining: Path) -> None:
    edit_profile(machining, lambda profile: profile["asked"].pop("storage/sealed_binaries"))
    findings = check_profile(machining)
    assert codes(findings) == [("profile.not_asked", PRODUCT, "/flow/profile/asked/storage~1sealed_binaries")]


def test_a_profile_with_no_asked_state_gives_one_finding_per_applicable_question_field(
    printing: Path,
) -> None:
    edit_profile(printing, lambda profile: profile.pop("asked"))
    expected = [asked(key) for key in [*MACHINING_ASKED[:3], *FDM_ASKED, MACHINING_ASKED[3]]]
    assert codes(check_profile(printing)) == [("profile.not_asked", PRODUCT, at) for at in expected]


def test_the_fdm_questions_follow_the_record(machining: Path) -> None:
    edit(machining, PRODUCT, lambda product: product.update(manufacturing={"processes": ["fdm"]}))
    findings = check_profile(machining)
    assert codes(findings) == [("profile.not_asked", PRODUCT, asked(key)) for key in FDM_ASKED]


def test_the_print_in_place_clearances_are_asked_only_while_print_in_place_is_offered(printing: Path) -> None:
    def offered(profile: Any) -> None:
        profile["processes"]["fdm"]["print_in_place"] = True
        profile["asked"][f"{FDM}/print_in_place"] = "user"

    edit_profile(printing, offered)
    findings = check_profile(printing)
    expected = [asked(f"{FDM}/pip_clearance_mm/xy"), asked(f"{FDM}/pip_clearance_mm/z")]
    assert codes(findings) == [("profile.not_asked", PRODUCT, at) for at in expected]


def test_a_changed_accepted_default_gives_one_finding_at_the_value(machining: Path) -> None:
    edit_profile(machining, lambda profile: profile.update(stack_up="off"))
    findings = check_profile(machining)
    assert codes(findings) == [("profile.default_changed", PRODUCT, "/flow/profile/stack_up")]
    assert "doesn't hold its default auto" in findings[0].message


def test_a_changed_accepted_storage_default_gives_one_finding_at_the_value(machining: Path) -> None:
    edit(machining, PRODUCT, lambda product: product["storage"].update(sealed_binaries="git"))
    findings = check_profile(machining)
    assert codes(findings) == [("profile.default_changed", PRODUCT, "/storage/sealed_binaries")]
    assert "doesn't hold its default ignored" in findings[0].message


def test_an_answer_the_user_gave_may_differ_from_its_default(machining: Path) -> None:
    def answered(profile: Any) -> None:
        profile["stack_up"] = "off"
        profile["asked"]["stack_up"] = "user"

    edit_profile(machining, answered)
    assert check_profile(machining) == []


# --- FR-087 ---------------------------------------------------------------------------------------------------


def legacy(root: Path, *, storage: bool, profile: bool, sealed: bool) -> None:
    def change(product: Any) -> None:
        if not sealed:
            product["storage"].pop("sealed_binaries")
        if storage:
            product["storage"]["results_in_git"] = True
        if profile:
            product["flow"]["profile"]["storage_results_in_git"] = False

    edit(root, PRODUCT, change)


@pytest.mark.parametrize(
    ("storage", "profile", "at", "named"),
    [
        (True, False, "/storage/results_in_git", "storage.results_in_git"),
        (False, True, "/flow/profile/storage_results_in_git", "flow.profile.storage_results_in_git"),
        (
            True,
            True,
            "/storage/results_in_git",
            "storage.results_in_git and flow.profile.storage_results_in_git",
        ),
    ],
)
def test_a_legacy_storage_boolean_without_sealed_binaries_gives_one_warning_naming_both_fields(
    machining: Path, storage: bool, profile: bool, at: str, named: str
) -> None:
    legacy(machining, storage=storage, profile=profile, sealed=False)
    findings = check_profile(machining)
    assert [(finding.code, finding.severity.value, finding.pointer) for finding in findings] == [
        ("profile.storage_superseded", "warning", at)
    ]
    assert f"the product holds {named} and no storage.sealed_binaries" in findings[0].message


@pytest.mark.parametrize(("storage", "profile"), [(True, False), (False, True), (True, True)])
def test_a_legacy_storage_boolean_beside_sealed_binaries_gives_no_finding(
    machining: Path, storage: bool, profile: bool
) -> None:
    legacy(machining, storage=storage, profile=profile, sealed=True)
    assert check_profile(machining) == []


def test_the_lamp_arm_record_as_converted_has_only_the_legacy_storage_answer(lamp_arm: Path) -> None:
    assert codes(check_profile(lamp_arm)) == [
        ("profile.storage_superseded", PRODUCT, "/flow/profile/storage_results_in_git"),
        ("profile.not_asked", PRODUCT, asked("storage/sealed_binaries")),
    ]


# --- FR-047: a record that can't be read is a named finding ---------------------------------------------------


def test_a_record_with_no_product_gives_its_named_finding(template: Path) -> None:
    (template / PRODUCT).unlink()
    assert codes(check_profile(template)) == [("record.missing", PRODUCT, None)]


@pytest.mark.parametrize(
    "fea",
    [
        {"enabled": True},
        {"enabled": False, "mode": "fast"},
        {"enabled": True, "mode": "accurate", "fast_band_pct": 5},
        {"enabled": True, "mode": "fast", "fast_band_pct": 50.5},
        {"enabled": True, "mode": "fast", "solver": "ccx"},
        "off",
        True,
    ],
)
def test_an_fea_setting_the_contract_refuses_is_the_products_named_finding(machining: Path, fea: Any) -> None:
    edit_profile(machining, lambda profile: profile.update(fea=fea))
    assert [(finding.code, finding.path) for finding in check_profile(machining)] == [
        ("record.schema", PRODUCT)
    ]


@pytest.mark.parametrize("provenance", ["not_asked", "default"])
def test_an_unknown_provenance_is_the_products_named_finding(machining: Path, provenance: str) -> None:
    edit_profile(machining, lambda profile: profile["asked"].update(critique=provenance))
    assert [(finding.code, finding.path) for finding in check_profile(machining)] == [
        ("record.schema", PRODUCT)
    ]


def test_asked_keys_of_mixed_types_are_a_named_finding_not_a_crash(machining: Path) -> None:
    edit_profile(machining, lambda profile: profile["asked"].update({1: "bogus", "fea": "bogus"}))
    findings = check_profile(machining)
    assert [(finding.code, finding.path) for finding in findings] == [("record.unreadable", PRODUCT)]
    assert "a mapping key is not text" in findings[0].message


def test_a_bare_word_where_a_string_is_due_is_the_products_named_finding(machining: Path) -> None:
    file = machining / PRODUCT
    text = file.read_text(encoding="utf-8")
    assert 'stack_up: "auto"\n' in text
    file.write_text(text.replace('stack_up: "auto"\n', "stack_up: off\n"), encoding="utf-8")
    findings = check_profile(machining)
    assert {(finding.code, finding.path) for finding in findings} == {("record.schema", PRODUCT)}
    assert "/flow/profile/stack_up" in {finding.pointer for finding in findings}


def test_a_parts_folder_that_is_a_regular_file_is_a_named_finding(machining: Path) -> None:
    assert read_record(machining).parts == {}
    parts = machining / documents.PARTS_DIR
    shutil.rmtree(parts)
    parts.write_text("", encoding="utf-8")
    assert codes(check_profile(machining)) == [("record.missing", documents.PARTS_DIR, None)]


BARE = [
    (
        '      enabled: true\n      mode: "accurate"\n',
        '      enabled: on\n      mode: "accurate"\n',
        "fea/enabled",
        True,
    ),
    ('      enabled: true\n      mode: "accurate"\n', "      enabled: off\n", "fea/enabled", False),
    ("        cosmetic_faces: false\n", "        cosmetic_faces: on\n", f"{FDM}/cosmetic_faces", True),
    ("        cosmetic_faces: false\n", "        cosmetic_faces: off\n", f"{FDM}/cosmetic_faces", False),
    ("        print_in_place: false\n", "        print_in_place: yes\n", f"{FDM}/print_in_place", True),
    ("        print_in_place: false\n", "        print_in_place: no\n", f"{FDM}/print_in_place", False),
    (
        '    stack_up: "auto"\n',
        '    stack_up: "auto"\n    storage_results_in_git: yes\n',
        "storage_results_in_git",
        True,
    ),
    (
        '    stack_up: "auto"\n',
        '    stack_up: "auto"\n    storage_results_in_git: no\n',
        "storage_results_in_git",
        False,
    ),
]


@pytest.mark.parametrize(
    ("line", "bare", "at", "value"),
    BARE,
    ids=[f"{at}={bare.split(': ')[-1].split()[0]}" for _l, bare, at, _v in BARE],
)
def test_a_bare_word_is_the_value_of_a_two_state_field(
    printing: Path, line: str, bare: str, at: str, value: bool
) -> None:
    file = printing / PRODUCT
    text = file.read_text(encoding="utf-8").replace('"asked-accepted-default"', '"user"')
    clearances = f'      {FDM}/pip_clearance_mm/xy: "user"\n      {FDM}/pip_clearance_mm/z: "user"\n'
    text = text.replace("    asked:\n", f"    asked:\n{clearances}")
    assert text.count(line) == 1
    file.write_text(text.replace(line, bare), encoding="utf-8")
    approve_answers(printing)
    read = read_record(printing)
    assert read.product is not None
    node: Any = as_json(read.product)["flow"]["profile"]
    for key in at.split("/"):
        node = node[key]
    assert node is value
    assert check_profile(printing) == []


# --- scope ----------------------------------------------------------------------------------------------------


def test_validate_reports_no_profile_finding(template: Path) -> None:
    assert check_profile(template) != []
    assert [finding for finding in validate.validate(template) if finding.code.startswith("profile.")] == []
