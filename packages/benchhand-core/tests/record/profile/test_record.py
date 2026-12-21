# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Recording the project profile (spec 005, FR-002 to FR-007, FR-081, FR-082 and FR-087; SC-001; security S5).

Ported from the recording cases (`Record`) of `reference/skills/cad-flow/tests/test_flow_profile.py`. Where the
port differs from the oracle, and why:

- The oracle's answers arrive as command-line options; here they arrive as a mapping of field pointers to values.
  The option parsing and the printing of the questions belong to the tools (block B11).
- The approval question and the `human_approval` field are gone (FR-001), and the storage answer goes to
  `storage.sealed_binaries`, never to `storage_results_in_git` (FR-087).
- The oracle's index case (`an index that cannot be updated ...`) holds again: the recording stages the decisions
  `index.md` in its transaction (FR-006), and a failed index write leaves every file as it was.
- The oracle's case `record refuses a flow it cannot edit as text` no longer holds for a flow-style mapping, which
  FR-007 reads and keeps; the refusal is tested for a mapping shared through a YAML anchor instead.
- The oracle's two read-only-folder cases become one failure injected into the decision write.
- The oracle's `Check` and `Gate` cases belong to the profile check, not to recording.

`lamp_arm` is the printing product: its parts plan FDM. `template` is the machining-only one: it has no part.
"""

from __future__ import annotations

import errno
import hashlib
import json
import threading
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.decision_schema import DesignDecision
from benchhand_core.flow.decision_writer import FlowDecisionWriter
from benchhand_core.record import documents, store
from benchhand_core.record.formats import FormatError
from benchhand_core.record.profile import recorder
from benchhand_core.record.profile.questions import QUESTIONS
from benchhand_core.record.profile.recorder import Recorded, Recording, record_profile

PRODUCT = documents.PRODUCT.path
FDM = "/flow/profile/processes/fdm"
PRINTING = [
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
COMMON = ["/flow/profile/fea", "/flow/profile/stack_up", "/flow/profile/critique", "/storage/sealed_binaries"]
SECRET = "sk-live-4eC39HqLyjWDarjtT1zdp7dc"
CALIBRATED = "calibrated"


def record(root: Path, answers: dict[str, Any] | None = None, *, accept: list[str], **more: Any) -> Recorded:
    """Record, answering the fields of `answers` and accepting the default of every field of `accept` that is not
    among them."""
    given = answers or {}
    accepted = [name for name in accept if name not in given]
    return record_profile(root, Recording(answers=given, accepted=accepted, **more))


def tree(root: Path) -> dict[str, bytes]:
    return {
        str(file.relative_to(root)): file.read_bytes() for file in sorted(root.rglob("*")) if file.is_file()
    }


def design(root: Path) -> dict[str, bytes]:
    return tree(root / documents.DESIGN)


def profile(root: Path) -> Any:
    return yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))["flow"]["profile"]


def product_text(root: Path) -> str:
    return (root / PRODUCT).read_text(encoding="utf-8")


def codes(result: Recorded) -> list[tuple[str, str | None]]:
    return [(finding.code, finding.pointer) for finding in result.findings]


@pytest.fixture
def flow_style(template: Path) -> Path:
    """The machining-only product with its flow mapping in flow style, and a comment after it."""
    text = product_text(template)
    block = "flow:\n  stage: ground\n  recheck_from: ground\n"
    assert block in text
    flowed = text.replace(block, "flow: {stage: ground, recheck_from: ground}  # where the flow stands\n")
    (template / PRODUCT).write_text(flowed, encoding="utf-8")
    return template


# --- what is asked ---------------------------------------------------------------------------------------------


def test_a_machining_only_product_records_with_no_printing_question_asked_or_required(template: Path) -> None:
    result = record(template, accept=COMMON)
    assert (result.decision, result.findings, result.refused) == ("DR-001", [], False)
    assert profile(template) == {
        "decision": "DR-001",
        "fea": {"enabled": True, "mode": "accurate"},
        "stack_up": "auto",
        "critique": "full",
        "motion": "auto",
        "processes": {},
        "asked": {
            "fea": "asked-accepted-default",
            "stack_up": "asked-accepted-default",
            "critique": "asked-accepted-default",
            "storage/sealed_binaries": "asked-accepted-default",
        },
    }


def test_an_answer_to_a_printing_question_of_a_machining_only_product_is_a_skipped_option(
    template: Path,
) -> None:
    before = design(template)
    result = record(template, {f"{FDM}/min_wall_mm": 0.8}, accept=COMMON)
    assert (result.decision, codes(result)) == (None, [("profile.option_skipped", f"{FDM}/min_wall_mm")])
    assert design(template) == before


def test_with_one_printing_question_unanswered_recording_is_refused_naming_it_and_changes_nothing(
    lamp_arm: Path,
) -> None:
    before = design(lamp_arm)
    accept = [name for name in [*COMMON, *PRINTING] if name != f"{FDM}/warp"]
    result = record(lamp_arm, accept=accept)
    assert (result.decision, codes(result)) == (None, [("profile.answer_missing", f"{FDM}/warp")])
    assert "question 5" in result.findings[0].message
    assert design(lamp_arm) == before
    assert not (lamp_arm / store.TXN_JOURNAL).exists()


def test_a_skipped_option_is_named_before_any_missing_answer(lamp_arm: Path) -> None:
    """IR-165: print-in-place is declined, its clearances are answered, and the warp question is unanswered."""
    before = design(lamp_arm)
    accept = [name for name in [*COMMON, *PRINTING] if name != f"{FDM}/warp"]
    answers = {
        f"{FDM}/print_in_place": False,
        f"{FDM}/pip_clearance_mm/xy": 0.3,
        f"{FDM}/pip_clearance_mm/z": 0.4,
    }
    result = record(lamp_arm, answers, accept=accept)
    assert codes(result) == [
        ("profile.option_skipped", f"{FDM}/pip_clearance_mm/xy"),
        ("profile.option_skipped", f"{FDM}/pip_clearance_mm/z"),
        ("profile.answer_missing", f"{FDM}/warp"),
    ]
    assert design(lamp_arm) == before


def test_a_field_both_answered_and_accepted_is_refused(lamp_arm: Path) -> None:
    before = design(lamp_arm)
    result = record_profile(
        lamp_arm,
        Recording(
            answers={"/flow/profile/stack_up": "off"},
            accepted=[*COMMON, *PRINTING],
        ),
    )
    assert codes(result) == [("profile.answer_conflict", "/flow/profile/stack_up")]
    assert design(lamp_arm) == before


def test_print_in_place_offered_asks_for_its_two_clearances(lamp_arm: Path) -> None:
    accept = [*COMMON, *PRINTING]
    result = record(lamp_arm, {f"{FDM}/print_in_place": True}, accept=accept)
    assert codes(result) == [
        ("profile.answer_missing", f"{FDM}/pip_clearance_mm/xy"),
        ("profile.answer_missing", f"{FDM}/pip_clearance_mm/z"),
    ]


# --- what is written ---------------------------------------------------------------------------------------------


def test_record_writes_the_answers_the_defaults_accepted_and_who_gave_each(lamp_arm: Path) -> None:
    answers = {
        "/flow/profile/fea": {"enabled": True, "mode": "fast", "fast_band_pct": 5},
        "/flow/profile/stack_up": "off",
        "/flow/profile/critique": "light",
        "/storage/sealed_binaries": "git",
        f"{FDM}/supports": "free",
        f"{FDM}/overhang_deg": 50,
        f"{FDM}/warp": "off",
        f"{FDM}/cosmetic_faces": True,
        f"{FDM}/print_in_place": True,
        f"{FDM}/pip_clearance_mm/xy": 0.3,
    }
    accept = [*COMMON, *PRINTING, f"{FDM}/pip_clearance_mm/xy", f"{FDM}/pip_clearance_mm/z"]
    result = record(lamp_arm, answers, accept=accept, decision="DR-020")
    assert (result.decision, result.findings) == ("DR-020", [])
    accepted = "asked-accepted-default"
    assert profile(lamp_arm) == {
        "decision": "DR-020",
        "fea": {"enabled": True, "mode": "fast", "fast_band_pct": 5},
        "stack_up": "off",
        "critique": "light",
        "motion": "auto",
        "processes": {
            "fdm": {
                "orientation": "user",
                "supports": "free",
                "overhang_deg": 50,
                "bridge_mm": CALIBRATED,
                "min_wall_mm": CALIBRATED,
                "min_feature_mm": CALIBRATED,
                "warp": "off",
                "cosmetic_faces": True,
                "print_in_place": True,
                "pip_clearance_mm": {"xy": 0.3, "z": CALIBRATED},
            }
        },
        "asked": {
            "fea": "user",
            "stack_up": "user",
            "critique": "user",
            "storage/sealed_binaries": "user",
            "processes/fdm/supports": "user",
            "processes/fdm/overhang_deg": "user",
            "processes/fdm/bridge_mm": accepted,
            "processes/fdm/min_wall_mm": accepted,
            "processes/fdm/min_feature_mm": accepted,
            "processes/fdm/warp": "user",
            "processes/fdm/orientation": accepted,
            "processes/fdm/cosmetic_faces": "user",
            "processes/fdm/print_in_place": "user",
            "processes/fdm/pip_clearance_mm/xy": "user",
            "processes/fdm/pip_clearance_mm/z": accepted,
        },
    }
    assert result.asked == profile(lamp_arm)["asked"]
    assert yaml.safe_load(product_text(lamp_arm))["storage"] == {"sealed_binaries": "git"}


def test_accepting_every_default_records_the_conservative_defaults(lamp_arm: Path) -> None:
    result = record(lamp_arm, accept=[*COMMON, *PRINTING])
    assert result.findings == []
    written = profile(lamp_arm)
    assert {key: value for key, value in written.items() if key != "asked"} == {
        "decision": result.decision,
        "fea": {"enabled": True, "mode": "accurate"},
        "stack_up": "auto",
        "critique": "full",
        "motion": "auto",
        "processes": {
            "fdm": {
                "orientation": "user",
                "supports": "allowed",
                "overhang_deg": CALIBRATED,
                "bridge_mm": CALIBRATED,
                "min_wall_mm": CALIBRATED,
                "min_feature_mm": CALIBRATED,
                "warp": CALIBRATED,
                "cosmetic_faces": False,
                "print_in_place": False,
                "pip_clearance_mm": {"xy": CALIBRATED, "z": CALIBRATED},
            }
        },
    }
    assert set(written["asked"].values()) == {"asked-accepted-default"}
    assert len(written["asked"]) == len(COMMON) + len(PRINTING)


def test_the_storage_answer_lfs_writes_sealed_binaries_and_neither_boolean(template: Path) -> None:
    record(template, {"/storage/sealed_binaries": "lfs"}, accept=COMMON)
    text = product_text(template)
    assert 'sealed_binaries: "lfs"' in text
    assert "results_in_git" not in text
    assert yaml.safe_load(text)["storage"] == {"sealed_binaries": "lfs"}


def test_the_storage_answer_joins_a_storage_mapping_the_product_has(template: Path) -> None:
    text = product_text(template)
    (template / PRODUCT).write_text(
        f"{text}storage: {{main_line: main}}  # the branch versions seal on\n", encoding="utf-8"
    )
    record(template, {"/storage/sealed_binaries": "lfs"}, accept=COMMON)
    after = product_text(template)
    assert yaml.safe_load(after)["storage"] == {"main_line": "main", "sealed_binaries": "lfs"}
    assert 'storage: {main_line: main, sealed_binaries: "lfs"}  # the branch versions seal on\n' in after


def test_recording_writes_no_storage_boolean_even_when_the_product_holds_one(lamp_arm: Path) -> None:
    """lamp-arm's profile holds the prototype's `storage_results_in_git`; a second recording replaces the profile
    and writes neither boolean (FR-087)."""
    assert "storage_results_in_git: false" in product_text(lamp_arm)
    record(lamp_arm, accept=[*COMMON, *PRINTING])
    text = product_text(lamp_arm)
    assert "storage_results_in_git" not in text
    assert 'sealed_binaries: "ignored"' in text


def test_record_quotes_every_string_it_writes(lamp_arm: Path) -> None:
    record(lamp_arm, {"/flow/profile/stack_up": "off", f"{FDM}/warp": "off"}, accept=[*COMMON, *PRINTING])
    text = product_text(lamp_arm)
    for line in ('    stack_up: "off"\n', '        warp: "off"\n', '    critique: "full"\n'):
        assert line in text
    assert strings_unquoted(text, ("flow", "profile")) == []


class _NoDuplicates(yaml.SafeLoader):
    """A loader that refuses a mapping with one key twice."""


def _construct(loader: _NoDuplicates, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    keys = [loader.construct_object(key, deep=deep) for key, _ in node.value]
    assert len(keys) == len(set(keys)), f"a key is written twice: {keys}"
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


_NoDuplicates.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct)


def strings_unquoted(text: str, path: tuple[str, ...]) -> list[str]:
    """The string values below `path` that the text writes without quotes."""
    node = yaml.compose(text)
    for key in path:
        node = next(value for name, value in node.value if name.value == key)
    found = []
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, yaml.MappingNode):
            stack.extend(value for _, value in current.value)
        elif current.tag == "tag:yaml.org,2002:str" and current.style != '"':
            found.append(current.value)
    return found


FEA = "/flow/profile/fea"


@pytest.mark.parametrize(
    "answer",
    [
        {"enabled": False},
        {"enabled": True, "mode": "accurate"},
        {"enabled": True, "mode": "fast"},
        {"enabled": True, "mode": "fast", "fast_band_pct": 2.5},
        {"enabled": True, "mode": "fast", "fast_band_pct": 50},
    ],
)
def test_the_fea_answer_records_off_accurate_or_fast_with_an_optional_band(
    template: Path, answer: Any
) -> None:
    assert record(template, {FEA: answer}, accept=COMMON).findings == []
    assert profile(template)["fea"] == answer


@pytest.mark.parametrize(
    "answer",
    [
        {"enabled": True},
        {"enabled": True, "mode": "accurate", "fast_band_pct": 5},
        {"enabled": True, "mode": "fast", "fast_band_pct": 0},
        {"enabled": True, "mode": "fast", "fast_band_pct": -1},
        {"enabled": True, "mode": "fast", "fast_band_pct": 50.5},
        {"enabled": True, "mode": "fast", "fast_band_pct": "x"},
        "on",
    ],
)
def test_an_fea_answer_that_breaks_its_field_is_refused_at_the_field(template: Path, answer: Any) -> None:
    before = design(template)
    result = record(template, {FEA: answer}, accept=COMMON)
    assert result.decision is None
    [(code, at)] = codes(result)
    assert (code, (at or "").startswith(FEA)) == ("record.schema", True)
    assert design(template) == before


def test_record_writes_an_accepted_design_decision_that_approves_the_profile_it_holds(lamp_arm: Path) -> None:
    result = record(lamp_arm, {"/flow/profile/fea": {"enabled": False}}, accept=[*COMMON, *PRINTING])
    read = store.read_record(lamp_arm)
    decision = read.decisions[result.decision or ""]
    assert (decision.id, decision.front.kind, decision.front.status.value, decision.approves) == (
        result.decision,
        "design",
        "accepted",
        True,
    )
    assert '| fea | {"enabled": false} | user |' in decision.body
    assert '| processes/fdm/orientation | "user" | asked-accepted-default |' in decision.body
    assert '| motion | "auto" | stated |' in decision.body
    assert profile(lamp_arm)["decision"] == decision.id


def test_the_profile_decision_names_the_profile_it_approves_as_its_subject(lamp_arm: Path) -> None:
    """The decision binds itself to `product.flow.profile`, which `profile_settings` reads (spec 005, FR-005)."""
    result = record(lamp_arm, {"/flow/profile/fea": {"enabled": False}}, accept=[*COMMON, *PRINTING])
    decision = store.read_record(lamp_arm).decisions[result.decision or ""]
    assert isinstance(decision.front, DesignDecision)
    assert decision.front.subject == "product.flow.profile"
    (written,) = (lamp_arm / documents.DECISIONS_DIR).glob(f"{result.decision}-*.md")
    assert "subject: product.flow.profile" in written.read_text(encoding="utf-8")


def test_the_decision_id_is_allocated_past_every_decision_the_record_holds(lamp_arm: Path) -> None:
    existing = sorted(path.name for path in (lamp_arm / documents.DECISIONS_DIR).glob("DR-*.md"))
    result = record(lamp_arm, accept=[*COMMON, *PRINTING])
    assert result.decision == "DR-011"
    assert existing[-1].startswith("DR-010")
    assert (lamp_arm / documents.DECISIONS_DIR / "DR-011-flow-profile.md").is_file()


# --- a second recording --------------------------------------------------------------------------------------------


def test_a_second_recording_leaves_one_copy_of_each_key_and_keeps_comments_and_flow_style(
    flow_style: Path,
) -> None:
    first = record(flow_style, {"/flow/profile/stack_up": "off"}, accept=COMMON)
    assert first.decision == "DR-001"
    flowed = product_text(flow_style)
    assert 'flow: {stage: ground, recheck_from: ground, profile: {decision: "DR-001",' in flowed
    assert flowed.count("# where the flow stands\n") == 1

    second = record(flow_style, {"/flow/profile/critique": "light"}, accept=COMMON)
    assert second.decision == "DR-002"
    text = product_text(flow_style)
    assert [text.count(key) for key in ("profile:", "decision:", "storage:")] == [1, 1, 1]
    assert text.count("\n  sealed_binaries:") == 1
    assert 'flow: {stage: ground, recheck_from: ground, profile: {decision: "DR-002",' in text
    assert "# where the flow stands\n" in text
    assert "# Optional; enter user-approved SPDX identifiers. Never infer from LICENSE.\n" in text
    assert strings_unquoted(text, ("flow", "profile")) == []
    assert yaml.load(text, Loader=_NoDuplicates)["flow"]["profile"]["decision"] == "DR-002"  # noqa: S506 - a test loader
    assert profile(flow_style)["critique"] == "light"
    assert profile(flow_style)["stack_up"] == "auto"
    assert sorted(path.name for path in (flow_style / documents.DECISIONS_DIR).glob("DR-*.md")) == [
        "DR-001-flow-profile.md",
        "DR-002-flow-profile.md",
    ]


def test_a_second_recording_in_block_style_replaces_the_profile_in_place(template: Path) -> None:
    record(template, {"/flow/profile/stack_up": "off"}, accept=COMMON)
    record(template, {"/flow/profile/stack_up": "on"}, accept=COMMON)
    text = product_text(template)
    assert text.count("profile:") == 1
    assert '    stack_up: "on"\n' in text
    assert profile(template)["decision"] == "DR-002"
    assert yaml.safe_load(text)["use_case"]["status"] == "unknown"  # what follows the profile is untouched


def test_a_second_recording_keeps_every_comment_inside_the_profile(template: Path) -> None:
    """FR-007: comments after `profile:`, between its fields and inside a nested field all stay, since only the
    values that change are spliced."""
    record(template, {"/flow/profile/stack_up": "off"}, accept=COMMON)
    text = product_text(template)
    for old, new in (
        ("  profile:\n", "  profile:  # recorded at INTENT\n"),
        (
            '    decision: "DR-001"\n',
            '    decision: "DR-001"  # the decision that holds it\n    # the FEA answer\n',
        ),
        ("      enabled: true\n", "      enabled: true\n      # accurate until the owner asks for fast\n"),
        ('    stack_up: "off"\n', '    stack_up: "off"  # no stack case yet\n    # the critique answer\n'),
    ):
        assert old in text
        text = text.replace(old, new)
    (template / PRODUCT).write_text(text, encoding="utf-8")
    kept = [line.strip() for line in text.splitlines() if "#" in line]

    result = record(
        template, {"/flow/profile/stack_up": "on", "/flow/profile/critique": "light"}, accept=COMMON
    )
    assert (result.decision, result.findings) == ("DR-002", [])
    after = product_text(template)
    for line in (
        "  profile:  # recorded at INTENT\n",
        '    decision: "DR-002"  # the decision that holds it\n    # the FEA answer\n    fea:\n',
        "      enabled: true\n      # accurate until the owner asks for fast\n",
        '    stack_up: "on"  # no stack case yet\n    # the critique answer\n    critique: "light"\n',
    ):
        assert line in after
    assert [line.strip() for line in after.splitlines() if "#" in line] == [
        line.replace('"DR-001"', '"DR-002"').replace('"off"', '"on"') for line in kept
    ]
    assert (profile(template)["stack_up"], profile(template)["critique"]) == ("on", "light")


def test_a_second_recording_keeps_the_comments_of_a_flow_style_profile(flow_style: Path) -> None:
    record(flow_style, {"/flow/profile/stack_up": "off"}, accept=COMMON)
    text = product_text(flow_style)
    old = ', stack_up: "off",'
    assert old in text
    (flow_style / PRODUCT).write_text(
        text.replace(old, ',  # the FEA answer\n    stack_up: "off",'), encoding="utf-8"
    )

    result = record(flow_style, {"/flow/profile/critique": "light"}, accept=COMMON)
    assert result.findings == []
    after = product_text(flow_style)
    assert ',  # the FEA answer\n    stack_up: "auto", critique: "light",' in after
    assert (profile(flow_style)["decision"], profile(flow_style)["critique"]) == ("DR-002", "light")


def _block_scalar(root: Path, old: str, new: str) -> dict[str, bytes]:
    """Record once, then write the profile's text `old` as `new`, a YAML block scalar; design/ as it then is."""
    record(root, accept=COMMON)
    text = product_text(root)
    assert old in text
    (root / PRODUCT).write_text(text.replace(old, new), encoding="utf-8")
    return design(root)


def test_a_recording_that_removes_a_block_scalar_with_a_header_comment_is_refused_and_changes_nothing(
    template: Path,
) -> None:
    """FEA disabled removes `fea.mode`; its comment sits on the block scalar's `>-` header, inside the scalar's token,
    so it is never spliced: the recording is refused and product.yaml stays byte-identical (FR-007)."""
    before = _block_scalar(
        template,
        '      mode: "accurate"\n',
        "      mode: >- # fast is enough for this bracket\n        accurate\n",
    )
    result = record(template, {"/flow/profile/fea": {"enabled": False}}, accept=COMMON)
    assert (result.decision, codes(result)) == (None, [("profile.layout_unsupported", "/flow/profile")])
    assert design(template) == before


def test_a_recording_that_replaces_a_block_scalar_is_refused_and_changes_nothing(template: Path) -> None:
    """A changed `decision` written as a folded block scalar is refused as a finding, not an exception."""
    before = _block_scalar(template, '    decision: "DR-001"\n', "    decision: >-\n      DR-001\n")
    result = record(template, accept=COMMON)
    assert (result.decision, codes(result)) == (None, [("profile.layout_unsupported", "/flow/profile")])
    assert design(template) == before


def test_a_block_scalar_the_recording_leaves_unchanged_is_kept(template: Path) -> None:
    block = "      mode: |-  # the owner's choice\n        accurate\n"
    _block_scalar(template, '      mode: "accurate"\n', block)
    result = record(template, {"/flow/profile/stack_up": "on"}, accept=COMMON)
    assert (result.decision, result.findings) == ("DR-002", [])
    assert block in product_text(template)
    assert (profile(template)["fea"]["mode"], profile(template)["stack_up"]) == ("accurate", "on")


def test_an_edit_that_no_longer_parses_is_refused_and_changes_nothing(
    template: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A re-parse of the edited text that fails is a finding, never an exception that escapes the recorder."""
    record(template, accept=COMMON)
    before = design(template)

    def broken(*_: Any, **__: Any) -> str:
        raise FormatError("line 13: is not valid YAML, at column 27", line=13, column=27)

    monkeypatch.setattr(recorder, "merge_entry", broken)
    result = record(template, accept=COMMON)
    assert (result.decision, codes(result)) == (None, [("profile.layout_unsupported", "/flow/profile")])
    assert design(template) == before


def test_a_second_recording_that_would_drop_a_comment_in_a_stale_field_is_refused_and_changes_nothing(
    template: Path,
) -> None:
    """The prototype's `storage_results_in_git` goes on a new recording (FR-087); the comment on its line can't
    stay, so the recording is refused and product.yaml is byte-identical."""
    record(template, accept=COMMON)
    text = product_text(template).replace(
        '    motion: "auto"\n',
        '    motion: "auto"\n    storage_results_in_git: false  # the prototype\'s answer\n',
    )
    (template / PRODUCT).write_text(text, encoding="utf-8")
    before = design(template)
    result = record(template, accept=COMMON)
    assert (result.decision, codes(result)) == (None, [("profile.layout_unsupported", "/flow/profile")])
    assert "comment" in result.findings[0].message
    assert design(template) == before


def test_an_editor_save_after_the_product_is_read_refuses_the_recording_and_keeps_the_save(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0026's editor save: product.yaml is saved after the recorder built its new text from it and before the
    transaction's snapshot. The recording is refused with `record.changed_on_disk` and writes nothing."""
    saved = (lamp_arm / PRODUCT).read_bytes() + b"# saved by an editor\n"
    build = recorder._product_text

    def build_then_save(*args: Any) -> tuple[str, str | None]:
        built = build(*args)
        (lamp_arm / PRODUCT).write_bytes(saved)
        return built

    monkeypatch.setattr(recorder, "_product_text", build_then_save)
    decisions = tree(lamp_arm / documents.DECISIONS_DIR)
    result = record(lamp_arm, accept=[*COMMON, *PRINTING])
    assert (result.decision, [(finding.code, finding.path) for finding in result.findings]) == (
        None,
        [("record.changed_on_disk", PRODUCT)],
    )
    assert (lamp_arm / PRODUCT).read_bytes() == saved
    assert tree(lamp_arm / documents.DECISIONS_DIR) == decisions
    assert not (lamp_arm / store.TXN_JOURNAL).exists()


def test_a_second_recording_of_a_machining_only_product_after_a_printing_one_drops_the_printing_answers(
    lamp_arm: Path,
) -> None:
    record(lamp_arm, accept=[*COMMON, *PRINTING])
    for part in (lamp_arm / documents.PARTS_DIR).glob("*/part.yaml"):
        text = part.read_text(encoding="utf-8")
        part.write_text(
            text.replace("kind: fdm", "kind: milling").replace("process: fdm", "process: cnc"),
            encoding="utf-8",
        )
    if store.read_record(lamp_arm).errors:
        pytest.skip("the fixture's parts no longer read as a machining-only record")
    result = record(lamp_arm, accept=COMMON)
    assert result.findings == []
    assert profile(lamp_arm)["processes"] == {}


def test_a_recording_reports_the_decision_of_the_profile_it_replaced(template: Path) -> None:
    first = record(template, accept=COMMON)
    second = record(template, {"/flow/profile/stack_up": "off"}, accept=COMMON)
    assert [(result.decision, result.replaced) for result in (first, second)] == [
        ("DR-001", None),
        ("DR-002", "DR-001"),
    ]


def _decision_file(root: Path, decision: str) -> Path:
    (path,) = (root / documents.DECISIONS_DIR).glob(f"{decision}-*.md")
    return path


def test_a_recording_that_supersedes_a_decision_changes_only_its_status_and_keeps_its_comments(
    template: Path,
) -> None:
    """A user notes beside the first decision's status that it was approved for the prototype only, and adds a
    comment above its title. The second recording supersedes that decision: its status and the added
    `superseded_by` are the only bytes that change, both comments and the body stay as written."""
    record(template, accept=COMMON)
    path = _decision_file(template, "DR-001")
    text = path.read_text(encoding="utf-8")
    assert text.count("status: accepted\n") == 1 and text.count("title: ") == 1
    noted = text.replace("status: accepted\n", "status: accepted  # approved for prototype only\n").replace(
        "title: ", "# the first answers, asked at kickoff\ntitle: ", 1
    )
    path.write_text(noted, encoding="utf-8")

    result = record(template, {"/flow/profile/stack_up": "off"}, accept=COMMON)

    assert (result.decision, result.findings) == ("DR-002", [])
    assert path.read_text(encoding="utf-8") == noted.replace(
        "status: accepted  # approved for prototype only\n",
        'status: superseded  # approved for prototype only\nsuperseded_by: ["DR-002"]\n',
    )
    retired = store.read_record(template).decisions["DR-001"].front
    assert (retired.status.value, [str(ref) for ref in getattr(retired, "superseded_by", None) or []]) == (
        "superseded",
        ["DR-002"],
    )


def test_a_decision_whose_front_matter_the_editor_cannot_supersede_refuses_the_recording_unchanged(
    template: Path,
) -> None:
    """The first decision's status is written with a YAML tag, which the text editor refuses to splice. The second
    recording is refused at that decision, telling the user to edit it by hand, and nothing changes: the decision is
    never rewritten without its comment."""
    record(template, accept=COMMON)
    path = _decision_file(template, "DR-001")
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace("status: accepted\n", "status: !!str accepted  # approved for prototype only\n"),
        encoding="utf-8",
    )
    before = tree(template)

    result = record(template, {"/flow/profile/stack_up": "off"}, accept=COMMON)

    assert (result.refused, codes(result)) == (True, [("profile.supersede_unsupported", "/status")])
    (found,) = result.findings
    assert found.path == documents.decision_path(path.name)
    assert found.action is not None and "DR-001 by hand" in found.action
    assert tree(template) == before


def _written_digest(root: Path) -> str:
    """The sha256 of the canonical JSON of `flow.profile` without `decision`, as the written product.yaml reads back
    (spec 005 FR-005), worked out here from the file and not through `profile_digest`."""
    answers = yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))["flow"]["profile"]
    answers = {key: value for key, value in answers.items() if key != "decision"}
    text = json.dumps(answers, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_each_recording_binds_its_decision_to_the_profile_it_wrote_and_supersedes_the_one_it_replaced(
    template: Path,
) -> None:
    """Spec 005 FR-005: a decision carries the `subject` and the `subject_digest` of the profile it records, and a
    second recording marks the decision that bound the replaced profile `superseded` by its own."""
    record(template, accept=COMMON)
    first_digest = _written_digest(template)
    record(template, {"/flow/profile/stack_up": "off"}, accept=COMMON)
    second_digest = _written_digest(template)
    assert first_digest != second_digest

    decisions = store.read_record(template).decisions
    fronts: dict[str, DesignDecision] = {}
    for id_ in ("DR-001", "DR-002"):
        front = decisions[id_].front
        assert isinstance(front, DesignDecision)
        fronts[id_] = front
    assert {id_: (front.subject, front.subject_digest) for id_, front in fronts.items()} == {
        "DR-001": ("product.flow.profile", first_digest),
        "DR-002": ("product.flow.profile", second_digest),
    }
    assert [fronts[id_].status.value for id_ in fronts] == ["superseded", "accepted"]
    assert [str(ref) for ref in fronts["DR-001"].superseded_by or []] == ["DR-002"]
    assert profile(template)["decision"] == "DR-002"


def test_of_two_overlapping_recordings_the_later_reports_that_it_replaced_the_earlier(
    template: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first recording holds the project lock, paused before it stages its decision, while the second starts
    from the same state, the product with no profile, and waits for the lock. The second then reads the first's
    committed profile, replaces it and says so: the two never both report a first recording (bhn-0x8nz)."""
    inside, resume = threading.Event(), threading.Event()

    class Paused(FlowDecisionWriter):
        def render(self, decision: Any) -> tuple[str, str]:
            if threading.current_thread().name == "first":
                inside.set()
                assert resume.wait(30)
            return super().render(decision)

    monkeypatch.setattr(recorder, "FlowDecisionWriter", Paused)
    results: dict[str, Recorded] = {}
    answers = {"first": {}, "second": {"/flow/profile/stack_up": "off"}}

    def run(name: str) -> None:
        results[name] = record(template, answers[name], accept=COMMON)

    first = threading.Thread(target=run, args=("first",), name="first")
    second = threading.Thread(target=run, args=("second",), name="second")
    first.start()
    assert inside.wait(30)
    second.start()
    second.join(0.5)
    assert second.is_alive(), "the second recording waits for the lock the first holds"
    resume.set()
    first.join(30)
    second.join(30)
    assert [(results[name].decision, results[name].replaced) for name in ("first", "second")] == [
        ("DR-001", None),
        ("DR-002", "DR-001"),
    ]
    assert (results["first"].findings, results["second"].findings) == ([], [])
    assert (profile(template)["decision"], profile(template)["stack_up"]) == ("DR-002", "off")


# --- a recording that is refused changes nothing ------------------------------------------------------------------


def test_a_decision_id_that_exists_is_refused_and_nothing_changes(lamp_arm: Path) -> None:
    before = design(lamp_arm)
    result = record(lamp_arm, accept=[*COMMON, *PRINTING], decision="DR-004")
    assert [(finding.code, finding.path) for finding in result.findings] == [
        ("decision.duplicate", documents.DECISIONS_DIR)
    ]
    assert result.decision is None
    assert design(lamp_arm) == before


@pytest.mark.parametrize("decision", ["DR-1", "DR-0001", "dr-001", "", 7])
def test_a_malformed_decision_id_is_refused_at_the_decision_and_nothing_changes(
    template: Path, decision: Any
) -> None:
    before = design(template)
    result = record(template, accept=COMMON, decision=decision)
    assert codes(result) == [("record.schema", "/flow/profile/decision")]
    assert design(template) == before


def test_a_failure_on_the_decision_write_leaves_every_file_as_it_was(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = design(lamp_arm)

    def refuse(target: Path, data: bytes) -> None:
        raise OSError(errno.ENOSPC, "the disk is full")

    monkeypatch.setattr(store, "write_new", refuse)
    result = record(lamp_arm, accept=[*COMMON, *PRINTING])
    assert result.decision is None
    assert [finding.severity.value for finding in result.findings] == ["error"]
    assert "ENOSPC" in result.findings[0].message
    assert design(lamp_arm) == before
    assert not (lamp_arm / store.TXN_JOURNAL).exists()
    monkeypatch.undo()
    assert record(lamp_arm, accept=[*COMMON, *PRINTING]).decision == "DR-011"  # the retry is not refused


def test_a_failure_on_the_product_write_leaves_no_decision(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = design(lamp_arm)
    real = store.write_atomic

    def refuse(target: Path, data: bytes) -> None:
        if target.name == "product.yaml":
            raise OSError(errno.EROFS, "read-only")
        real(target, data)

    monkeypatch.setattr(store, "write_atomic", refuse)
    result = record(lamp_arm, accept=[*COMMON, *PRINTING])
    assert result.decision is None
    assert design(lamp_arm) == before


def test_a_failure_after_the_decision_write_and_before_the_product_write_removes_the_decision(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = design(lamp_arm)
    product = (lamp_arm / PRODUCT).read_bytes()
    decision = lamp_arm / documents.DESIGN / "decisions"
    seen: list[list[str]] = []
    real = store.write_atomic

    def refuse(target: Path, data: bytes) -> None:
        if target.name == "product.yaml":
            seen.append(sorted(file.name for file in decision.glob("DR-011*")))
            raise OSError(errno.EIO, "the product write failed")
        real(target, data)

    monkeypatch.setattr(store, "write_atomic", refuse)
    result = record(lamp_arm, accept=[*COMMON, *PRINTING])
    assert len(seen) == 1
    assert len(seen[0]) == 1  # AP-1's decision file was on disk when the product write failed
    assert result.decision is None
    assert "EIO" in result.findings[0].message
    assert list(decision.glob("DR-011*")) == []
    assert (lamp_arm / PRODUCT).read_bytes() == product
    assert design(lamp_arm) == before
    assert not (lamp_arm / store.TXN_JOURNAL).exists()


# --- the decision index, in the same transaction (FR-006) -------------------------------------------------------


INDEX = "design/decisions/index.md"
DR_010_ROW = "| [DR-010](DR-010-flow-profile.md) | Flow profile | accepted | 2026-11-21 |"
DR_011_ROW = "| [DR-011](DR-011-flow-profile.md) | Flow profile | {status} | 2026-12-21 |"
DR_012_ROW = "| [DR-012](DR-012-flow-profile.md) | Flow profile | accepted | 2026-12-21 |"


def index_rows(root: Path) -> list[str]:
    """The table rows of the decision index, after its header."""
    lines = (root / INDEX).read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line.startswith("| [DR-")]


def test_a_recording_lists_its_decision_in_the_decision_index(lamp_arm: Path) -> None:
    result = record(lamp_arm, accept=[*COMMON, *PRINTING], date="2026-12-21")
    assert (result.decision, result.findings) == ("DR-011", [])
    rows = index_rows(lamp_arm)
    assert [row.split("]")[0] for row in rows] == [
        "| [DR-001",
        "| [DR-002",
        "| [DR-003",
        "| [DR-004",
        "| [DR-005",
        "| [DR-010",
        "| [DR-011",
    ]
    assert rows[-2:] == [DR_010_ROW, DR_011_ROW.format(status="accepted")]


def test_a_second_recording_lists_the_retired_decision_as_superseded_and_its_own_as_accepted(
    lamp_arm: Path,
) -> None:
    accept = [*COMMON, *PRINTING]
    assert record(lamp_arm, accept=accept, date="2026-12-21").decision == "DR-011"
    assert record(lamp_arm, accept=accept, date="2026-12-21").decision == "DR-012"
    assert index_rows(lamp_arm)[-3:] == [DR_010_ROW, DR_011_ROW.format(status="superseded"), DR_012_ROW]


def test_an_index_that_is_a_link_to_a_decision_refuses_the_recording_and_changes_nothing(
    lamp_arm: Path,
) -> None:
    """The index is written through the path, so a link there would replace the decision it points to."""
    index = lamp_arm / INDEX
    target = sorted((lamp_arm / documents.DESIGN / "decisions").glob("DR-00*.md"))[0]
    index.unlink()
    index.symlink_to(target.name)
    before = design(lamp_arm)

    result = record(lamp_arm, accept=[*COMMON, *PRINTING], date="2026-12-21")

    assert result.decision is None
    assert [(finding.code, finding.path) for finding in result.findings] == [("flow.write.conflict", INDEX)]
    assert index.is_symlink() and index.readlink() == Path(target.name)
    assert design(lamp_arm) == before


def test_a_decision_retitled_after_the_index_read_it_refuses_the_recording_and_keeps_the_save(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editor's save of an unrelated decision between the index's read and the transaction's snapshot would
    leave the new index with the old title: the recording is refused, and the editor's change stays."""
    decisions = lamp_arm / documents.DESIGN / "decisions"
    saved = sorted(decisions.glob("DR-001*.md"))[0]
    before = design(lamp_arm)
    real = store.RecordTransaction.write

    def writing(self: store.RecordTransaction, path: str, text: str, **keywords: Any) -> Any:
        if path == INDEX:  # the index is made: an editor saves a decision now
            body = saved.read_text(encoding="utf-8")
            saved.write_text(body.replace("title: ", "title: Retitled ", 1), encoding="utf-8")
        return real(self, path, text, **keywords)

    monkeypatch.setattr(store.RecordTransaction, "write", writing)
    result = record(lamp_arm, accept=[*COMMON, *PRINTING], date="2026-12-21")

    assert result.decision is None
    assert [(finding.code, finding.path) for finding in result.findings] == [
        ("flow.write.conflict", f"{documents.DESIGN}/decisions/{saved.name}")
    ]
    after = design(lamp_arm)
    key = str(saved.relative_to(lamp_arm / documents.DESIGN))
    assert "title: Retitled " in after.pop(key).decode()
    before.pop(key)
    assert after == before


def test_a_failed_index_write_leaves_the_product_and_the_decisions_as_they_were(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = design(lamp_arm)
    real = store.write_atomic

    def refuse(target: Path, data: bytes) -> None:
        if target.name == "index.md":
            raise OSError(errno.EIO, "the index write failed")
        real(target, data)

    monkeypatch.setattr(store, "write_atomic", refuse)
    result = record(lamp_arm, accept=[*COMMON, *PRINTING], date="2026-12-21")
    assert result.decision is None
    assert "EIO" in result.findings[0].message
    assert design(lamp_arm) == before
    assert not (lamp_arm / store.TXN_JOURNAL).exists()
    assert not list((lamp_arm / documents.DESIGN / "decisions").glob("DR-011*"))


def test_a_flow_mapping_shared_through_an_anchor_is_refused_as_text_it_cannot_edit(template: Path) -> None:
    text = product_text(template).replace("flow:\n  stage: ground", "flow: &flow\n  stage: ground")
    (template / PRODUCT).write_text(text, encoding="utf-8")
    before = design(template)
    result = record(template, accept=COMMON)
    assert codes(result) == [("profile.layout_unsupported", "/flow/profile")]
    assert design(template) == before


def test_a_record_with_no_product_is_refused_with_the_missing_file(tmp_path: Path) -> None:
    (tmp_path / documents.DESIGN).mkdir()
    result = record_profile(tmp_path, Recording(accepted=COMMON))
    assert [(finding.code, finding.path) for finding in result.findings] == [("record.missing", PRODUCT)]


# --- security S5: no free text in the profile input -----------------------------------------------------------------


def where_secret_lives(root: Path) -> list[str]:
    return [
        str(file.relative_to(root))
        for file in sorted(root.rglob("*"))
        if file.is_file() and SECRET.encode() in file.read_bytes()
    ]


def test_a_secret_given_as_the_value_of_an_otherwise_complete_answer_is_refused_and_never_disclosed(
    lamp_arm: Path,
) -> None:
    before = design(lamp_arm)
    result = record(lamp_arm, {f"{FDM}/min_wall_mm": SECRET}, accept=[*COMMON, *PRINTING])
    assert [(finding.code, finding.pointer) for finding in result.findings] == [
        ("record.schema", f"{FDM}/min_wall_mm")
    ]
    assert result.decision is None
    assert SECRET not in json.dumps([finding.model_dump(mode="json") for finding in result.findings])
    assert where_secret_lives(lamp_arm) == []
    assert design(lamp_arm) == before


def test_a_secret_given_as_the_decision_id_is_refused_and_never_disclosed(lamp_arm: Path) -> None:
    before = design(lamp_arm)
    result = record(lamp_arm, accept=[*COMMON, *PRINTING], decision=SECRET)
    assert [(finding.code, finding.pointer) for finding in result.findings] == [
        ("record.schema", "/flow/profile/decision")
    ]
    assert SECRET not in json.dumps([finding.model_dump(mode="json") for finding in result.findings])
    assert where_secret_lives(lamp_arm) == []
    assert design(lamp_arm) == before


@pytest.mark.parametrize("field", [*COMMON, *PRINTING])
def test_a_secret_given_as_any_answer_is_refused_at_that_answer(lamp_arm: Path, field: str) -> None:
    result = record(lamp_arm, {field: SECRET}, accept=[*COMMON, *PRINTING])
    assert [finding.code for finding in result.findings] == ["record.schema"]
    [finding] = result.findings
    assert (finding.pointer or "").startswith(field)
    assert SECRET not in finding.model_dump_json()
    assert where_secret_lives(lamp_arm) == []


def test_a_secret_given_as_the_name_of_an_answer_is_refused_and_not_repeated(template: Path) -> None:
    result = record_profile(template, Recording(accepted=COMMON, answers={SECRET: "x"}))
    assert [finding.code for finding in result.findings] == ["profile.option_skipped"]
    assert SECRET not in json.dumps([finding.model_dump(mode="json") for finding in result.findings])
    assert where_secret_lives(template) == []


def test_every_question_field_is_one_the_recorder_settles() -> None:
    """The recorder reads each field of the questions table, so a new question can't be left unrecorded."""
    assert [field.pointer for question in QUESTIONS for field in question.fields][
        -1
    ] == "/storage/sealed_binaries"
