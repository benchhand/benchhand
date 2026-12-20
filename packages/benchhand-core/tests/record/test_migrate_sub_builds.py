# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The row `assembly-bench-unit` (IR-005): a bench unit becomes a record subassembly (spec 006 FR-021,
FR-023, FR-024, FR-031). The row's before/after trees are in `migrate_fixtures/assembly-bench-unit/`
(test_migrate_rules.py); these tests judge what a tree can't: the refusals, the record a real project gives, and
the YAML layouts the splices handle."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
import yaml
from benchhand_core.record.migrate import RULES, sub_builds
from benchhand_core.record.migrate.rules import rewrite
from benchhand_core.record.validate import validate

PATH = "hw/assembly.yaml"
FIXTURE = Path(__file__).parent / "real_record_fixtures" / "test-project" / "design"

HEAD = """\
subassemblies:
- id: kit
  title: The kit
  parts:
  - PN-0001
  - PN-0002
  - PN-0003
  - PN-0004
occurrences:
- id: lug
  PN: PN-0005
"""


def migrate(text: str) -> tuple[str, list[tuple[str, str | None]]]:
    """The text after every rule that names the assembly document, and the (code, pointer) of what they report."""
    rewritten = rewrite(PATH, text)
    assert rewritten.unreadable is None
    return rewritten.text, [(finding.code, finding.pointer) for finding in rewritten.findings]


def steps(*lines: str) -> str:
    return HEAD + "operations:\n" + "".join(f"{line}\n" for line in lines)


BODY = (
    "- {id: body-bench, kind: bench, part: PN-0001}",
    "- {id: body-nut, kind: fasten, part: PN-0003, into: PN-0001}",
    "- {id: body-fit, kind: place, part: PN-0001, into: PN-0002}",
)


# --- the test project --------------------------------------------------------------------------------------


def prototype_form() -> str:
    """The test project's assembly document as the prototype wrote it, with the owner's hand edits that don't
    belong to this row: the real fixture (45 steps) with the `sub_build` of its four bench steps taken off (the
    hand edit its README names), a joint that has the tab as its child and a `verify_joint` that names it (the tab's
    unit install needs one, FR-024), a `retained_by` on the three `place` steps that put customer or kit parts
    without retention, and a 46th step, a final inspection."""
    text = (FIXTURE / "assembly.yaml").read_text(encoding="utf-8")
    text, removed = re.subn(r"(?m)^  sub_build: s-[a-z]+-unit\n", "", text)
    assert removed == 4
    for step in ("s-shaft", "s-counterweight", "s-pushtube-stow"):
        place = f"- id: {step}\n  kind: place\n"
        assert place in text
        retained = "  retained_by:\n    status: not_applicable\n    reason: the customer's equipment, or kit stowed loose\n"
        text = text.replace(place, place + retained)
    joint = (
        "- id: J-063\n  type: fixed\n  parent: '@hanger-s'\n  child: '@tab-s'\n  axis:\n  - 0\n  - 0\n  - 1\n"
        "  origin:\n  - 0.0\n  - 0.0\n  - 0.0\n  min: 0\n  max: 0\n  nominal: 0\n"
    )
    assert "nominal: 0\noperations:\n" in text
    text = text.replace("nominal: 0\noperations:\n", f"nominal: 0\n{joint}operations:\n", 1)
    tab = "- id: s-tab\n  kind: join\n"
    assert tab in text
    text = text.replace(tab, tab + "  verify_joint: J-063\n")
    final = "- id: s-final-check\n  kind: inspect\n  part: '@tab-s'\n  acceptance:\n    kind: inspected\n"
    return text + final + "    features:\n    - release_reseat\n"


def assembly_findings(tmp_path: Path, text: str) -> list[tuple[str, str | None]]:
    """What validate reports on the assembly document of a copy of the test project that holds `text`; the
    missing decision records of the fixture are left out, because the fixture carries none."""
    shutil.copytree(FIXTURE, tmp_path / "design")
    (tmp_path / "design" / "assembly.yaml").write_text(text, encoding="utf-8")
    return [
        (finding.code, finding.pointer)
        for finding in validate(tmp_path)
        if finding.path == "design/assembly.yaml"
        and finding.severity.value != "info"
        and finding.code != "decision.reference"
    ]


def test_the_test_project_of_46_steps_converts_and_its_assembly_validates_clean(tmp_path: Path) -> None:
    prototype = prototype_form()
    assert len(yaml.safe_load(prototype)["operations"]) == 46
    assert assembly_findings(tmp_path / "before", prototype) == [("record.schema", "/operations/0")]
    converted, findings = migrate(prototype)
    assert findings == []
    assert assembly_findings(tmp_path / "after", converted) == []


def test_the_test_project_gets_four_child_subassemblies_under_the_kit() -> None:
    converted, _ = migrate(prototype_form())
    head = converted.split("\noccurrences:\n", 1)[0]
    assert re.findall(r"(?m)^- id: (.+)$", head) == [
        "anchor-s",
        "customer-equipment",
        "collar-unit-s",
        "ring-unit-s",
        "hanger-unit-s",
        "tab-unit-s",
    ]
    assert re.findall(r"(?m)^  parent: (.+)$", head) == ["anchor-s"] * 4
    kit = head.split("- id: customer-equipment")[0]
    for gone in ("GHA-0001", "GHA-0002", "GHA-0101", "GHA-0114", "@hanger-s", "@tab-s", "@insert-s1"):
        assert gone not in kit
    assert "GHA-0003" in kit
    assert "@bolt-s" in kit


def test_each_unit_install_of_the_test_project_takes_the_unit_id_as_its_part() -> None:
    converted, _ = migrate(prototype_form())
    operations = {step["id"]: step for step in yaml.safe_load(converted)["operations"]}
    installs = [
        (ident, operations[ident]["kind"], operations[ident]["part"])
        for ident in ("s-collar", "s-ring", "s-hanger", "s-tab")
    ]
    assert installs == [
        ("s-collar", "place", "collar-unit-s"),
        ("s-ring", "place", "ring-unit-s"),
        ("s-hanger", "place", "hanger-unit-s"),
        ("s-tab", "join", "tab-unit-s"),
    ]


# --- the membership walk and the keys ----------------------------------------------------------------------


def test_every_step_of_a_unit_gets_its_sub_build_and_the_install_takes_the_key_as_its_part() -> None:
    converted, findings = migrate(steps(*BODY, "- {id: body-check, kind: inspect, part: PN-0001}"))
    assert findings == []
    assert converted.split("operations:\n")[1] == (
        "- {id: body-bench, kind: bench, sub_build: body-unit, part: PN-0001}\n"
        "- {id: body-nut, kind: fasten, sub_build: body-unit, part: PN-0003, into: PN-0001}\n"
        "- {id: body-fit, kind: place, part: body-unit, into: PN-0002}\n"
        "- {id: body-check, kind: inspect, part: PN-0001}\n"
    )


def test_a_step_with_no_into_joins_the_unit_that_holds_its_part() -> None:
    converted, _ = migrate(steps(BODY[0], "- {id: body-look, kind: inspect, part: PN-0001}", BODY[2]))
    assert "- {id: body-look, kind: inspect, sub_build: body-unit, part: PN-0001}" in converted


def test_a_unit_id_moves_a_leading_one_letter_tag_to_the_end() -> None:
    assert [
        sub_builds.unit_id(name) for name in ("s-collar-bench", "hanger-bench", "ab-cd-bench", "s-bench")
    ] == [
        "collar-unit-s",
        "hanger-unit",
        "ab-cd-unit",
        "s-unit",
    ]


def test_a_subassembly_that_holds_exactly_the_members_is_keyed_and_nothing_is_written() -> None:
    head = (
        "subassemblies:\n- id: kit\n  title: The kit\n  parts:\n  - PN-0002\n  - PN-0004\n"
        "- id: nut-body\n  title: Body and nut\n  parts:\n  - PN-0003\n  - PN-0001\n"
    )
    converted, findings = migrate(head + "operations:\n" + "".join(f"{line}\n" for line in BODY))
    assert findings == []
    assert converted.split("operations:\n")[0] == head
    assert converted.split("operations:\n")[1] == (
        "- {id: body-bench, kind: bench, sub_build: nut-body, part: PN-0001}\n"
        "- {id: body-nut, kind: fasten, sub_build: nut-body, part: PN-0003, into: PN-0001}\n"
        "- {id: body-fit, kind: place, part: nut-body, into: PN-0002}\n"
    )


def test_a_unit_already_keyed_is_left_alone() -> None:
    text = steps(
        "- {id: body-bench, kind: bench, sub_build: kit, part: PN-0001}",
        "- {id: body-fit, kind: place, part: kit, into: PN-0002}",
    )
    assert migrate(text) == (text, [])


# --- the refusals ------------------------------------------------------------------------------------------


def test_a_unit_installed_into_another_open_unit_is_refused_as_nested() -> None:
    text = steps(
        BODY[0],
        "- {id: frame-bench, kind: bench, part: PN-0002}",
        "- {id: body-fit, kind: place, part: PN-0001, into: PN-0002}",
    )
    converted, findings = migrate(text)
    assert converted == text
    assert findings == [("migrate.sub_build_nested", "/operations/2")]


def test_a_key_that_is_another_subassemblys_id_is_refused_as_taken() -> None:
    text = steps(*BODY).replace(
        "occurrences:\n- id: lug",
        "- id: body-unit\n  title: Other\n  parts:\n  - PN-0004\noccurrences:\n- id: lug",
        1,
    )
    converted, findings = migrate(text)
    assert converted == text
    assert findings == [("migrate.sub_build_id_taken", "/operations/0")]


def test_two_bench_steps_that_derive_one_key_are_refused_as_taken() -> None:
    text = steps(
        "- {id: s-pump-bench, kind: bench, part: PN-0001}", "- {id: s-pump, kind: bench, part: PN-0003}"
    )
    converted, findings = migrate(text)
    assert converted == text
    assert findings == [("migrate.sub_build_id_taken", "/operations/1")]


@pytest.mark.parametrize(
    ("clash", "line"),
    [
        ("a step", "- {id: body-unit, kind: inspect, part: PN-0002}"),
        ("an occurrence", None),
    ],
)
def test_a_key_that_is_a_step_id_or_an_occurrence_id_is_refused_as_a_clash(
    clash: str, line: str | None
) -> None:
    text = steps(*BODY, *([line] if line else []))
    if line is None:
        text = text.replace("- id: lug\n", "- id: body-unit\n", 1)
    converted, findings = migrate(text)
    assert converted == text
    assert findings == [("migrate.sub_build_id_clash", "/operations/0")], clash


def test_a_key_that_is_no_lowercase_name_is_refused_as_invalid() -> None:
    text = steps("- {id: Body-bench, kind: bench, part: PN-0001}", BODY[2])
    converted, findings = migrate(text)
    assert converted == text
    assert findings == [("migrate.sub_build_id_invalid", "/operations/0")]


# --- the layouts -------------------------------------------------------------------------------------------


def test_a_subassembly_the_move_would_empty_is_refused_with_a_hand_fix() -> None:
    text = steps(*BODY).replace(
        "  - PN-0002\n  - PN-0003\n  - PN-0004\n",
        "- id: frame\n  title: The frame\n  parts:\n  - PN-0002\n  - PN-0003\n  - PN-0004\n",
    )
    rewritten = rewrite(PATH, text)
    [refusal] = rewritten.findings
    assert (refusal.code, refusal.pointer) == ("migrate.unsupported_layout", "/subassemblies/0")
    assert refusal.action
    assert rewritten.text == text


def test_a_flow_sequence_of_parts_is_refused_with_a_hand_fix() -> None:
    text = steps(*BODY).replace(
        "  parts:\n  - PN-0001\n  - PN-0002\n  - PN-0003\n  - PN-0004\n",
        "  parts: [PN-0001, PN-0002, PN-0003, PN-0004]\n",
    )
    rewritten = rewrite(PATH, text)
    [refusal] = rewritten.findings
    assert (refusal.code, refusal.pointer) == ("migrate.unsupported_layout", "/subassemblies/0/parts")
    assert refusal.action


def test_a_file_with_windows_line_breaks_keeps_them() -> None:
    text = steps(*BODY).replace("\n", "\r\n")
    converted, findings = migrate(text)
    assert findings == []
    assert "\n" not in converted.replace("\r\n", "")
    assert "  sub_build: body-unit\r\n" not in converted  # the steps are flow mappings here
    assert (
        "- id: body-unit\r\n  title: Unit built on the bench around PN-0001\r\n  parent: kit\r\n" in converted
    )


def test_a_block_step_gets_its_sub_build_on_its_own_line_at_its_indentation() -> None:
    text = steps(
        "- id: body-bench",
        "  kind: bench",
        "  part: PN-0001",
        "- id: body-fit",
        "  kind: place",
        "  part: PN-0001",
        "  into: PN-0002",
    )
    converted, _ = migrate(text)
    assert converted.split("operations:\n")[1] == (
        "- id: body-bench\n  kind: bench\n  sub_build: body-unit\n  part: PN-0001\n"
        "- id: body-fit\n  kind: place\n  part: body-unit\n  into: PN-0002\n"
    )


def test_a_document_without_a_trailing_line_break_gets_the_child_after_its_last_line() -> None:
    text = (HEAD + "operations:\n" + "\n".join(BODY)).replace("occurrences:\n- id: lug\n  PN: PN-0005\n", "")
    converted, _ = migrate(text)
    assert converted.startswith(
        "subassemblies:\n- id: kit\n  title: The kit\n  parts:\n  - PN-0002\n  - PN-0004\n"
    )
    assert (
        "- id: body-unit\n  title: Unit built on the bench around PN-0001\n  parent: kit\n  parts:\n  - PN-0001\n  - PN-0003\noperations:\n"
        in converted
    )


# --- what a conversion must keep (round 1 of the review) -----------------------------------------------------


def _subassemblies(text: str) -> dict[str, dict[str, object]]:
    return {sub["id"]: sub for sub in yaml.safe_load(text)["subassemblies"]}


@pytest.mark.parametrize(
    "inherits",
    ["  placement:\n    translation_mm: [0, 0, 40]\n", "  role: tooling\n", "  context_group: mounting\n"],
    ids=["placement", "role", "context-group"],
)
def test_a_member_from_a_sibling_subassembly_that_gives_it_more_is_refused_and_the_file_is_unchanged(
    inherits: str,
) -> None:
    side = f"- id: side\n  title: The side\n  parent: kit\n{inherits}  parts:\n  - PN-0003\n  - PN-0006\n"
    text = steps(*BODY).replace("  - PN-0003\n", "", 1).replace("occurrences:\n", side + "occurrences:\n", 1)
    converted, findings = migrate(text)
    assert converted == text
    assert findings == [("migrate.sub_build_move", "/operations/1")]


def test_a_member_from_a_sibling_that_gives_it_the_same_moves_under_either_spelling() -> None:
    side = "- id: side\n  title: The side\n  parent: kit\n  parts:\n  - PN-0006\n  occurrences:\n  - '@nut'\n"
    text = (
        steps(*BODY[:2], "- {id: body-look, kind: inspect, part: '@nut'}", BODY[2])
        .replace("  - PN-0003\n", "", 1)
        .replace("occurrences:\n- id: lug", side + "occurrences:\n- id: nut\n  PN: PN-0003\n- id: lug", 1)
    )
    converted, findings = migrate(text)
    assert findings == []
    subs = _subassemblies(converted)
    assert subs["side"]["parts"] == ["PN-0006"]
    assert "occurrences" not in subs["side"]
    assert (subs["body-unit"]["parts"], subs["body-unit"]["occurrences"]) == (["PN-0001"], ["@nut"])
    operations = {step["id"]: step for step in yaml.safe_load(converted)["operations"]}
    assert operations["body-look"]["sub_build"] == "body-unit"


def test_a_move_out_of_an_anchored_sequence_that_a_closure_aliases_is_refused_unchanged() -> None:
    text = steps(*BODY, "- {id: body-close, kind: close, closes: *inside}").replace(
        "  parts:\n  - PN-0001\n", "  parts: &inside\n  - PN-0001\n", 1
    )
    converted, findings = migrate(text)
    assert converted == text
    assert findings == [("migrate.sub_build_alias", None)]


def test_a_pn_and_an_at_reference_that_name_one_occurrence_are_one_member() -> None:
    text = (
        "subassemblies:\n- id: kit\n  title: The kit\n  parts:\n  - PN-0002\n  - PN-0003\n  - PN-0004\n"
        "  occurrences:\n  - '@body'\noccurrences:\n- id: body\n  PN: PN-0001\noperations:\n"
        "- {id: body-bench, kind: bench, part: PN-0001}\n"
        "- {id: body-nut, kind: fasten, part: PN-0003, into: '@body'}\n"
        "- {id: body-fit, kind: place, part: PN-0001, into: PN-0002}\n"
    )
    converted, findings = migrate(text)
    assert findings == []
    subs = _subassemblies(converted)
    assert subs["kit"]["parts"] == ["PN-0002", "PN-0004"]
    assert "occurrences" not in subs["kit"]
    assert (subs["body-unit"]["parts"], subs["body-unit"]["occurrences"]) == (["PN-0003"], ["@body"])
    operations = {step["id"]: step for step in yaml.safe_load(converted)["operations"]}
    assert operations["body-nut"]["sub_build"] == "body-unit"
    assert operations["body-fit"]["part"] == "body-unit"


@pytest.mark.parametrize("ref", ["PN-0009", "PN-0005"], ids=["unplaced", "placed-in-no-subassembly"])
def test_a_step_naming_no_occurrence_while_a_unit_is_open_is_refused(ref: str) -> None:
    text = steps(BODY[0], f"- {{id: body-nut, kind: fasten, part: PN-0003, into: {ref}}}", BODY[2])
    converted, findings = migrate(text)
    assert converted == text
    assert findings == [("migrate.sub_build_reference", "/operations/1")]


def test_a_subassembly_id_that_yaml_reads_as_a_boolean_is_written_quoted() -> None:
    head = (
        "subassemblies:\n- id: kit\n  title: The kit\n  parts:\n  - PN-0002\n  - PN-0004\n"
        "- id: 'on'\n  title: Body and nut\n  parts:\n  - PN-0003\n  - PN-0001\n"
    )
    block_fit = "- id: body-fit\n  kind: place\n  part: PN-0001\n  into: PN-0002\n"
    converted, findings = migrate(head + "operations:\n" + f"{BODY[0]}\n{BODY[1]}\n" + block_fit)
    assert findings == []
    assert converted.split("operations:\n")[1] == (
        "- {id: body-bench, kind: bench, sub_build: 'on', part: PN-0001}\n"
        "- {id: body-nut, kind: fasten, sub_build: 'on', part: PN-0003, into: PN-0001}\n"
        "- id: body-fit\n  kind: place\n  part: 'on'\n  into: PN-0002\n"
    )
    operations = yaml.safe_load(converted)["operations"]
    assert [step.get("sub_build", step["part"]) for step in operations] == ["on", "on", "on"]


# --- what a conversion must keep (round 2 of the review) -----------------------------------------------------


def test_an_alias_in_a_field_the_row_never_edits_refuses_the_whole_conversion_unchanged() -> None:
    other = "- id: other\n  title: *label\n  parts:\n  - PN-0006\n"
    text = (
        steps(*BODY)
        .replace(
            "  title: The kit\n", "  title: &label The kit\n  placement:\n    translation_mm: [0, 0, 5]\n", 1
        )
        .replace("occurrences:\n- id: lug", other + "occurrences:\n- id: lug", 1)
    )
    rewritten = rewrite(PATH, text)
    assert rewritten.text == text
    [refusal] = rewritten.findings
    assert refusal.code == "migrate.sub_build_alias"
    assert "line 3" in refusal.message
    assert refusal.action and "aliases" in refusal.action


def test_a_move_out_of_a_final_assembly_subassembly_is_refused_unchanged() -> None:
    final = (
        "- id: final\n  title: Final\n  parent: kit\n  final_assembly: true\n  parts:\n  - PN-0006\n"
        "  occurrences:\n  - '@nut'\n"
    )
    text = (
        steps(*BODY)
        .replace("  - PN-0003\n", "", 1)
        .replace("occurrences:\n- id: lug", final + "occurrences:\n- id: nut\n  PN: PN-0003\n- id: lug", 1)
    )
    rewritten = rewrite(PATH, text)
    assert rewritten.text == text
    [refusal] = rewritten.findings
    assert (refusal.code, refusal.pointer) == ("migrate.sub_build_final_assembly", "/operations/1")
    assert refusal.action and "@nut" in refusal.action


def test_a_member_listed_in_an_unmarked_and_a_final_assembly_subassembly_is_refused_unchanged() -> None:
    # final keeps a second member (@lug), so the old code's move would not be stopped by the empty-subassembly guard
    final = "- id: final\n  title: Final\n  parent: kit\n  final_assembly: true\n  occurrences:\n  - '@nut'\n  - '@lug'\n"
    text = (
        steps(*BODY)
        .replace("  - PN-0003\n", "", 1)
        .replace("  - PN-0004\n", "  - PN-0004\n  occurrences:\n  - '@nut'\n", 1)
        .replace("occurrences:\n- id: lug", final + "occurrences:\n- id: nut\n  PN: PN-0003\n- id: lug", 1)
    )
    rewritten = rewrite(PATH, text)
    assert rewritten.text == text
    [refusal] = rewritten.findings
    assert (refusal.code, refusal.pointer) == ("migrate.sub_build_final_assembly", "/operations/1")
    assert refusal.message == (
        "moving @nut into the new subassembly body-unit would take it out of final, which has "
        "final_assembly: true"
    )
    assert refusal.action and "@nut" in refusal.action


def test_a_close_that_would_install_the_unit_refuses_the_whole_conversion_unchanged() -> None:
    text = (
        "subassemblies:\n- id: kit\n  title: The kit\n  parts:\n  - PN-0002\n  - PN-0003\n  - PN-0004\n"
        "  occurrences:\n  - '@cover'\noccurrences:\n- id: cover\n  PN: PN-0006\noperations:\n"
        "- {id: cover-bench, kind: bench, part: '@cover'}\n"
        "- {id: cover-nut, kind: fasten, part: PN-0003, into: '@cover'}\n"
        "- {id: cover-shut, kind: close, part: PN-0006, into: PN-0002}\n"
    )
    rewritten = rewrite(PATH, text)
    assert rewritten.text == text
    [refusal] = rewritten.findings
    assert (refusal.code, refusal.pointer) == ("migrate.sub_build_installer", "/operations/2")
    assert refusal.action


# --- what a conversion must keep (round 3 of the review) -----------------------------------------------------

UNIT_FIXTURE = (
    Path(__file__).parent / "migrate_fixtures" / "assembly-bench-unit" / "before" / "hw" / "assembly.yaml"
)


@pytest.mark.parametrize(("merge", "key"), [("<<", "<<"), ("!!merge defaults", "defaults")])
def test_a_step_with_a_merge_key_refuses_the_whole_conversion_unchanged(merge: str, key: str) -> None:
    """The two-unit fixture with the handle unit keyed by hand, its bench kind written through a merge key, spelled
    `<<` or tagged `!!merge`."""
    text = UNIT_FIXTURE.read_text(encoding="utf-8")
    for old, new in (
        (
            "- id: s-handle-bench\n  kind: bench\n",
            f"- id: s-handle-bench\n  {merge}: {{kind: bench}}\n  sub_build: grip-set\n",
        ),
        ("  kind: press_fit\n", "  kind: press_fit\n  sub_build: grip-set\n"),
        ("  part: '@handle'\n  into: PN-0002\n", "  part: grip-set\n  into: PN-0002\n"),
    ):
        assert old in text
        text = text.replace(old, new, 1)
    rewritten = rewrite(PATH, text)
    assert rewritten.text == text
    [refusal] = rewritten.findings
    assert (refusal.code, refusal.path, refusal.pointer) == (
        "migrate.unsupported_layout",
        PATH,
        f"/operations/3/{key}",
    )
    assert refusal.action


def test_a_file_whose_bench_steps_are_all_keyed_reads_unchanged_with_a_merge_key() -> None:
    """A merge key in a file the row has nothing to convert in isn't refused: the row edits nothing."""
    text = UNIT_FIXTURE.read_text(encoding="utf-8")
    for old, new in (
        (
            "- id: s-body-bench\n  kind: bench   # opens the body unit\n",
            "- id: s-body-bench\n  <<: {kind: bench}\n  sub_build: nut-body\n",
        ),
        (
            "- id: s-handle-bench\n  kind: bench\n",
            "- id: s-handle-bench\n  kind: bench\n  sub_build: grip-set\n",
        ),
    ):
        assert old in text
        text = text.replace(old, new, 1)
    rewritten = sub_builds.bench_sub_build(PATH, text)
    assert (rewritten.text, rewritten.findings) == (text, ())


def test_a_file_with_bare_carriage_return_line_breaks_is_refused_unchanged() -> None:
    head = (
        "subassemblies:\n- id: kit\n  title: The kit\n  parts:\n  - PN-0002\n  - PN-0004\n"
        "- id: nut-body\n  title: Body and nut\n  parts:\n  - PN-0003\n  - PN-0001\n"
    )
    block = (
        "- id: body-bench\n  kind: bench\n  part: PN-0001\n"
        "- id: body-nut\n  kind: fasten\n  part: PN-0003\n  into: PN-0001\n"
        "- id: body-check\n  kind: inspect\n  part: PN-0001\n"
    )
    text = (head + "operations:\n" + block).replace("\n", "\r")
    rewritten = rewrite(PATH, text)
    assert rewritten.text == text
    [refusal] = rewritten.findings
    assert (refusal.code, refusal.path) == ("migrate.unsupported_layout", PATH)
    assert refusal.action


def test_the_hand_edit_row_alone_refuses_a_bench_step_with_no_sub_build() -> None:
    """Run on its own, with no conversion before it, the row `assembly-bench-sub-build` reads the record as it is:
    every bench step with no sub_build is refused, whatever a conversion would have made of it."""
    [rule] = [rule for rule in RULES if rule.id == "assembly-bench-sub-build"]
    text = steps(*BODY)
    refusal = rule.run(PATH, text)
    assert refusal.text == text
    assert [(finding.code, finding.pointer) for finding in refusal.findings] == [
        ("migrate.bench_sub_build", "/operations/0")
    ]
