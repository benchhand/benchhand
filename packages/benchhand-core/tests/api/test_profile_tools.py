# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The three profile tools through spec 011's real chain, once each (spec 005, FR-077, FR-078, FR-082; spec 011,
FR-020, FR-043, FR-051, FR-063, FR-069; critique C6; security review S5; task review T3; bead ``bhn-6bia``).

The shipped registry and wiring bind the bodies, and the chain validates each call's arguments and result, audits it,
stamps it and, on the MCP surface, cuts it. The body's run counter wraps each shipped body, so a call the chain refuses
shows a counter of 0. The project is the converted lamp-arm record, which plans FDM, with its profile recorded by the
recorder where a test needs one.

``test_profile_tools_on_project`` is the Phase 3 gate's fallback (bead ``bhn-bohp``): it runs the three tools through
the same chain on the project ``BENCHHAND_SMOKE_PROJECT`` names."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_core.envelope.order import order_findings
from benchhand_core.middleware import CallContext, CallState, Envelope, Surface, ToolBody
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.record import documents
from benchhand_core.record.model import as_json
from benchhand_core.record.profile.check import check_profile
from benchhand_core.record.profile.questions import applicable
from benchhand_core.record.profile.recorder import Recording, record_profile
from benchhand_core.record.store import read_record
from benchhand_core.tools import wiring
from flow.conftest import lamp_arm as lamp_arm  # a converted lamp-arm project root
from flow.conftest import parse_each_text_once_cached
from middleware.recording import Log, spy_on_cut
from middleware.test_audit_step import entries_in
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain
from store_support import patch_store

QUESTIONS, RECORD, CHECK = "project.questions", "project.record_profile", "project.check_profile"
TOOLS = (QUESTIONS, RECORD, CHECK)
ARGUMENT_INVALID = "chain.validation.argument_invalid"
TOO_LARGE = "chain.validation.arguments_too_large"
PRODUCT = documents.PRODUCT.path
REQUIREMENTS = documents.REQUIREMENTS.path
INTERFACES = documents.INTERFACES.path
CASE = "design/analysis/cases/bracket_load/case.yaml"
PART = "design/parts/LMP-0001/part.yaml"
SECRET = (
    "ghp" + "_Zq9XvT3rLm8Nw2KdA5sB7uYc1HfE4jP6oVg"
)  # built at run time, so the repo's own secret scan never sees a literal token
ACCEPTED = {"accepted_default": True}
ACCEPT_ALL: dict[str, Any] = {
    "fea": ACCEPTED,
    "stack_up": ACCEPTED,
    "critique": ACCEPTED,
    "processes": {
        "fdm": {
            name: ACCEPTED
            for name in (
                "supports",
                "overhang_deg",
                "bridge_mm",
                "min_wall_mm",
                "min_feature_mm",
                "warp",
                "orientation",
                "cosmetic_faces",
                "print_in_place",
            )
        }
    },
    "storage": {"sealed_binaries": ACCEPTED},
}
"""An answer for every field the lamp-arm record's FDM product asks, each an accepted default."""
ASKED_ALL = {
    "fea": "asked-accepted-default",
    "stack_up": "asked-accepted-default",
    "critique": "user",
    "processes/fdm/supports": "asked-accepted-default",
    "processes/fdm/overhang_deg": "asked-accepted-default",
    "processes/fdm/bridge_mm": "asked-accepted-default",
    "processes/fdm/min_wall_mm": "asked-accepted-default",
    "processes/fdm/min_feature_mm": "asked-accepted-default",
    "processes/fdm/warp": "asked-accepted-default",
    "processes/fdm/orientation": "asked-accepted-default",
    "processes/fdm/cosmetic_faces": "asked-accepted-default",
    "processes/fdm/print_in_place": "asked-accepted-default",
    "storage/sealed_binaries": "asked-accepted-default",
}


def answers(**changes: Any) -> dict[str, Any]:
    """The input that records every answer as its default, with `changes` over the top-level answers."""
    return {"answers": {**copy.deepcopy(ACCEPT_ALL), **changes}}


def recorded_input() -> dict[str, Any]:
    """`answers()` with the critique answered, so the recording holds a `user` and many accepted defaults."""
    return answers(critique={"value": "full"})


# --- the chain ------------------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def parse_each_text_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """The record's YAML parse is kept per text, as in tests/flow: each call reads the lamp-arm record, and the
    pure-Python parse of the same texts was most of a test's time. Changed files are different texts."""
    patch_store(monkeypatch, "parse_yaml", parse_each_text_once_cached)


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """How many times each tool's shipped body ran, counted around the real body."""
    counts: dict[str, int] = dict.fromkeys(TOOLS, 0)

    def counting(tool: str, factory: BodyFactory) -> BodyFactory:
        def bound(inputs: RunInputs) -> ToolBody:
            body = factory(inputs)

            def run(call: CallState) -> Envelope:
                counts[tool] += 1
                return body(call)

            return run

        return bound

    wired = {
        name: counting(name, factory) if name in counts else factory
        for name, factory in wiring.BODIES.items()
    }
    monkeypatch.setattr(wiring, "BODIES", MappingProxyType(wired))
    return counts


@pytest.fixture
def cut(monkeypatch: pytest.MonkeyPatch) -> Log:
    """The log of the cut, which records each call of the outbound path's cut as ``cut``."""
    return spy_on_cut(Log(), monkeypatch)


def call(root: Path, tool: str, arguments: Any = None, *, raw: bytes | None = None) -> Envelope:
    """`tool` through the shipped registry, wiring and chain on the MCP surface, which cuts a result."""
    _registry, chain = build_chain(Inputs(root), defined_flags=SHIPPED_FLAGS, enabled_flags=())
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    body = json.dumps({} if arguments is None else arguments).encode() if raw is None else raw
    return chain.call(tool, body, context)


def wire(result: Envelope) -> dict[str, Any]:
    return result.model_dump(mode="json", by_alias=True, exclude_none=True)


def codes(result: Envelope) -> list[str]:
    return [found.code for found in result.findings]


def stamped(result: Envelope) -> dict[str, str]:
    """The stamp's project inputs: path to sha256."""
    assert result.provenance is not None
    inputs = wire(result)["provenance"]["inputs"]
    assert all("root" not in item for item in inputs)
    return {item["path"]: item["sha256"] for item in inputs}


def sha256(root: Path, path: str) -> str:
    return hashlib.sha256((root / path).read_bytes()).hexdigest()


def runs_on_valid_arguments(root: Path, tool: str, runs: dict[str, int]) -> None:
    """The control of a refusal before the body: the same tool's valid call runs its body, once more than the
    refused one did, so a counter of 0 is the chain's refusal and not a tool that was never bound."""
    before = runs[tool]
    result = call(root, tool, recorded_input() if tool == RECORD else {})
    assert result.status is EnvelopeStatus.ok, [found.message for found in result.findings]
    assert runs[tool] == before + 1


def tree(root: Path) -> dict[str, bytes]:
    """Every file of the project but the state folder `.benchhand/` (the chain's audit log, the record lock), with
    its bytes."""
    state = root / ".benchhand"
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and state not in path.parents
    }


# --- the project ------------------------------------------------------------------------------------------------


def edit(root: Path, path: str, change: Callable[[Any], None]) -> None:
    file = root / path
    data = yaml.safe_load(file.read_text(encoding="utf-8"))
    change(data)
    file.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


@pytest.fixture
def printing(lamp_arm: Path) -> Path:
    """The lamp-arm record with its profile recorded at every default: the check finds nothing."""
    read = read_record(lamp_arm)
    assert read.product is not None
    parts = {pn: as_json(part) for pn, part in read.parts.items()}
    fields = [
        item.pointer for question in applicable(as_json(read.product), parts) for item in question.fields
    ]
    result = record_profile(lamp_arm, Recording(accepted=fields))
    assert (result.refused, result.findings) == (False, [])
    return lamp_arm


@pytest.fixture
def defective(printing: Path) -> Path:
    """`printing` with the critique's `asked` entry removed, FEA off and an authored FEA case, which FEA off
    conflicts with. The edit comes after the recording, so the decision the profile cites approved other answers:
    three findings, `profile.decision_stale`, `profile.not_asked` and `profile.conflict`."""
    (printing / CASE).parent.mkdir(parents=True)
    (printing / CASE).write_text("step: bracket.step\nloads: []\n", encoding="utf-8")

    def change(product: Any) -> None:
        profile = product["flow"]["profile"]
        profile["fea"] = {"enabled": False}
        profile["asked"]["fea"] = "user"
        del profile["asked"]["critique"]

    edit(printing, PRODUCT, change)
    return printing


def decision_of(root: Path) -> str:
    """The file name, below the project, of the decision the product's profile cites."""
    cited = yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))["flow"]["profile"]["decision"]
    (file,) = (root / documents.DECISIONS_DIR).glob(f"{cited}-*.md")
    return file.relative_to(root).as_posix()


PROFILE_INPUTS = (PRODUCT, REQUIREMENTS, INTERFACES, PART)


# --- project.questions -----------------------------------------------------------------------------------------


def test_project_questions_answers_ok_with_every_question_in_order(
    lamp_arm: Path, runs: dict[str, int]
) -> None:
    result = call(lamp_arm, QUESTIONS)

    assert (result.status, codes(result), runs[QUESTIONS]) == (EnvelopeStatus.ok, [], 1)
    questions = wire(result)["payload"]["questions"]
    assert [item["number"] for item in questions] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert [(item["field"], item["default"], item["applies"]) for item in questions[2]["fields"]] == [
        ("critique", "full", True)
    ]
    assert questions[3] == {
        "number": 4,
        "wording": "Which printer, nozzle and filament? What is the bed size?",
        "applies": True,
        "fields": [],
    }


def test_project_questions_says_why_a_print_in_place_clearance_does_not_apply(lamp_arm: Path) -> None:
    """The lamp-arm product plans FDM and its profile doesn't offer print-in-place: the clearances don't apply, for
    that reason, and the print-in-place question itself does."""
    result = call(lamp_arm, QUESTIONS)

    seven = wire(result)["payload"]["questions"][6]
    assert (seven["applies"], "reason" in seven) == (True, False)
    assert [(item["field"], item["applies"], item.get("reason")) for item in seven["fields"]] == [
        ("processes/fdm/print_in_place", True, None),
        ("processes/fdm/pip_clearance_mm/xy", False, "print_in_place_not_offered"),
        ("processes/fdm/pip_clearance_mm/z", False, "print_in_place_not_offered"),
    ]


def test_project_questions_on_a_product_that_plans_no_fdm_gives_the_reason(lamp_arm: Path) -> None:
    for part in (lamp_arm / "design/parts").glob("*/part.yaml"):
        text = (
            part.read_text(encoding="utf-8")
            .replace("process: fdm", "process: cnc")
            .replace("kind: fdm", "kind: cnc")
        )
        part.write_text(text, encoding="utf-8")

    result = call(lamp_arm, QUESTIONS)

    assert result.status is EnvelopeStatus.ok, [found.message for found in result.findings]
    questions = wire(result)["payload"]["questions"]
    assert [(item["number"], item["applies"], item.get("reason")) for item in questions] == [
        (1, True, None),
        (2, True, None),
        (3, True, None),
        (4, False, "fdm_not_planned"),
        (5, False, "fdm_not_planned"),
        (6, False, "fdm_not_planned"),
        (7, False, "fdm_not_planned"),
        (8, True, None),
    ]
    assert [(item["field"], item["applies"], item["reason"]) for item in questions[6]["fields"]] == [
        ("processes/fdm/print_in_place", False, "fdm_not_planned"),
        ("processes/fdm/pip_clearance_mm/xy", False, "fdm_not_planned"),
        ("processes/fdm/pip_clearance_mm/z", False, "fdm_not_planned"),
    ]


unreadable_folder = pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0, reason="root and Windows list a folder whatever its mode"
)


@unreadable_folder
def test_project_questions_is_an_error_when_the_parts_folder_does_not_list(lamp_arm: Path) -> None:
    """The parts may declare the FDM process: a folder that won't list is no "FDM not planned"."""
    parts = lamp_arm / documents.PARTS_DIR
    parts.chmod(0o000)
    try:
        result = call(lamp_arm, QUESTIONS)
    finally:
        parts.chmod(0o755)

    assert result.status is EnvelopeStatus.error
    assert result.payload is None
    assert [(found.code, found.path) for found in result.findings] == [
        ("record.unreadable", documents.PARTS_DIR)
    ]


def test_project_questions_reports_the_files_it_read(lamp_arm: Path) -> None:
    result = call(lamp_arm, QUESTIONS)

    reported = stamped(result)
    for path in PROFILE_INPUTS:
        assert reported[path] == sha256(lamp_arm, path)


# --- project.check_profile --------------------------------------------------------------------------------------


def test_project_check_profile_on_a_defective_record_is_ok_with_the_verdict_fail_and_the_checks_findings(
    defective: Path, runs: dict[str, int]
) -> None:
    expected = order_findings(check_profile(defective))
    assert [(found.code, found.pointer) for found in expected] == [
        ("profile.decision_stale", "/flow/profile/decision"),
        ("profile.not_asked", "/flow/profile/asked/critique"),
        ("profile.conflict", None),
    ]

    result = call(defective, CHECK, {})

    assert (result.status, result.verdict, runs[CHECK]) == (EnvelopeStatus.ok, Verdict.fail, 1)
    payload = wire(result)["payload"]
    assert payload["verdict"] == "fail"
    assert [(found["code"], found.get("pointer")) for found in payload["findings"]] == [
        (found.code, found.pointer) for found in expected
    ]
    assert payload["findings"] == [found.model_dump(mode="json", exclude_none=True) for found in expected]


def test_a_failing_check_names_its_findings_in_the_envelope_and_the_audit_line(defective: Path) -> None:
    """The verdict `fail` isn't a silent one: the envelope's findings and the audit entry's finding codes hold the
    codes the payload holds (spec 011 FR-043; spec 005 FR-077), so a reader of either sees what failed."""
    result = call(defective, CHECK, {})

    expected = ["profile.decision_stale", "profile.not_asked", "profile.conflict"]
    assert (result.status, result.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert codes(result) == expected
    assert [found["code"] for found in wire(result)["payload"]["findings"]] == expected
    (entry,) = entries_in(defective / AUDIT_PATH)
    assert entry["finding_codes"] == expected


def test_a_passing_check_has_no_finding_in_the_envelope_or_the_audit_line(printing: Path) -> None:
    result = call(printing, CHECK, {})

    assert (result.status, result.verdict, codes(result)) == (EnvelopeStatus.ok, Verdict.pass_, [])
    (entry,) = entries_in(printing / AUDIT_PATH)
    assert entry["finding_codes"] == []


def test_project_check_profile_on_a_clean_record_is_ok_with_the_verdict_pass_and_no_finding(
    printing: Path,
) -> None:
    result = call(printing, CHECK, {})

    assert (result.status, result.verdict) == (EnvelopeStatus.ok, Verdict.pass_)
    assert wire(result)["payload"] == {"verdict": "pass", "findings": []}


@pytest.mark.skipif(sys.platform == "win32", reason="a symbolic link needs a privilege on Windows")
def test_project_check_profile_fails_on_a_listed_part_whose_part_yaml_is_a_dangling_link(
    printing: Path,
) -> None:
    """A part.yaml that is a link to a missing file is listed, so it is read, and it is required: the check names
    the part's path and fails, never passes for a part it did not read."""
    (printing / PART).unlink()
    (printing / PART).symlink_to("gone.yaml")  # in the project, and dangling

    result = call(printing, CHECK, {})

    assert (result.status, result.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    payload = wire(result)["payload"]
    assert payload["verdict"] == "fail"
    assert [(found["code"], found["severity"], found["path"]) for found in payload["findings"]][:1] == [
        ("record.missing", "error", PART)
    ]


@pytest.mark.parametrize("arguments", [{"project": "/home/dev/lamp"}, {"extra": 1}, {"a": {"b": []}}])
@pytest.mark.parametrize("tool", [CHECK, QUESTIONS])
def test_a_tool_that_takes_no_argument_refuses_any_argument_before_the_body_runs(
    printing: Path, runs: dict[str, int], tool: str, arguments: dict[str, Any]
) -> None:
    result = call(printing, tool, arguments)

    assert result.status is EnvelopeStatus.error
    assert ARGUMENT_INVALID in codes(result)
    assert runs[tool] == 0
    assert result.payload is None
    runs_on_valid_arguments(printing, tool, runs)


def test_project_check_profile_reports_every_input_it_read(defective: Path) -> None:
    result = call(defective, CHECK, {})

    reported = stamped(result)
    for path in (*PROFILE_INPUTS, decision_of(defective), CASE):
        assert reported[path] == sha256(defective, path), path


def test_project_check_profile_changes_nothing(defective: Path) -> None:
    before = tree(defective)
    result = call(defective, CHECK, {})
    assert (result.status, result.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert tree(defective) == before


# --- project.record_profile -------------------------------------------------------------------------------------


def test_project_record_profile_answers_ok_with_the_decision_and_each_asked_entry(
    lamp_arm: Path, runs: dict[str, int]
) -> None:
    result = call(lamp_arm, RECORD, recorded_input())

    assert (result.status, codes(result), runs[RECORD]) == (EnvelopeStatus.ok, [], 1)
    assert wire(result)["payload"] == {"decision": "DR-011", "asked": ASKED_ALL}
    assert result.verdict is None
    product = yaml.safe_load((lamp_arm / PRODUCT).read_text(encoding="utf-8"))
    assert product["flow"]["profile"]["decision"] == "DR-011"
    assert check_profile(lamp_arm) == []


def test_project_record_profile_lists_the_new_decision_in_the_decision_index(lamp_arm: Path) -> None:
    result = call(lamp_arm, RECORD, {**recorded_input(), "decision": "DR-042"})

    assert result.status is EnvelopeStatus.ok, [found.message for found in result.findings]
    index = (lamp_arm / "design/decisions/index.md").read_text(encoding="utf-8")
    rows = [line for line in index.splitlines() if line.startswith("| [DR-042]")]
    assert [row.split(" | ")[0:3:2] for row in rows] == [["| [DR-042](DR-042-flow-profile.md)", "accepted"]]


def test_a_recording_that_conflicts_with_the_record_is_written_and_the_check_reports_the_conflict(
    lamp_arm: Path,
) -> None:
    """A conflict of FR-009 is the check's finding, not a reason for the recorder to refuse: FR-003 refuses an answer
    missing or given twice (and FR-005 a decision id that exists or is malformed), while a conflict depends on the
    requirements, parts and cases, which change after the recording. The prototype's `record` wrote critique `light`
    with FEA on too. So critique `light` beside FEA's default (on) is recorded, and the next check fails with
    `profile.conflict`."""
    recorded = call(lamp_arm, RECORD, answers(critique={"value": "light"}))

    assert (recorded.status, codes(recorded)) == (EnvelopeStatus.ok, [])
    product = yaml.safe_load((lamp_arm / PRODUCT).read_text(encoding="utf-8"))
    assert product["flow"]["profile"]["critique"] == "light"

    checked = call(lamp_arm, CHECK, {})

    assert (checked.status, checked.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert codes(checked) == ["profile.conflict"]
    (conflict,) = wire(checked)["payload"]["findings"]
    assert (conflict["code"], conflict["severity"]) == ("profile.conflict", "error")


def test_project_record_profile_takes_the_decision_id_the_call_gives(lamp_arm: Path) -> None:
    result = call(lamp_arm, RECORD, {**recorded_input(), "decision": "DR-042"})

    assert result.status is EnvelopeStatus.ok, [found.message for found in result.findings]
    assert wire(result)["payload"]["decision"] == "DR-042"


def test_a_refused_recording_is_an_error_whose_first_finding_is_the_skipped_option(lamp_arm: Path) -> None:
    arguments = recorded_input()
    arguments["answers"]["processes"]["fdm"]["pip_clearance_mm"] = {"xy": {"value": 0.3}}
    before = tree(lamp_arm)

    result = call(lamp_arm, RECORD, arguments)

    assert result.status is EnvelopeStatus.error
    assert result.payload is None
    first = result.findings[0]
    assert (first.code, first.pointer) == (
        "profile.option_skipped",
        "/flow/profile/processes/fdm/pip_clearance_mm/xy",
    )
    assert tree(lamp_arm) == before


def test_a_refused_recording_names_each_field_neither_answered_nor_accepted(lamp_arm: Path) -> None:
    arguments = recorded_input()
    del arguments["answers"]["fea"]
    arguments["answers"]["stack_up"] = {"value": "auto", "accepted_default": True}

    result = call(lamp_arm, RECORD, arguments)

    assert result.status is EnvelopeStatus.error
    assert [(found.code, found.pointer) for found in result.findings] == [
        ("profile.answer_missing", "/flow/profile/fea"),
        ("profile.answer_conflict", "/flow/profile/stack_up"),
    ]


@unreadable_folder
def test_a_recording_is_refused_when_the_parts_folder_does_not_list_and_changes_nothing(
    lamp_arm: Path,
) -> None:
    """Without the parts, the FDM settings the product keeps can't be judged: recording the rest would drop them."""
    before = tree(lamp_arm)
    parts = lamp_arm / documents.PARTS_DIR
    parts.chmod(0o000)
    try:
        result = call(lamp_arm, RECORD, recorded_input())
    finally:
        parts.chmod(0o755)

    assert result.status is EnvelopeStatus.error
    assert result.payload is None
    assert [(found.code, found.path) for found in result.findings] == [
        ("record.unreadable", documents.PARTS_DIR)
    ]
    assert tree(lamp_arm) == before


def test_project_record_profile_reports_the_files_it_read_and_the_earlier_bytes_of_the_one_it_rewrote(
    lamp_arm: Path,
) -> None:
    before = sha256(lamp_arm, PRODUCT)

    result = call(lamp_arm, RECORD, recorded_input())

    reported = stamped(result)
    assert result.status is EnvelopeStatus.ok
    assert before != sha256(lamp_arm, PRODUCT)
    assert reported[PRODUCT] == before
    for path in (REQUIREMENTS, INTERFACES, PART):
        assert reported[path] == sha256(lamp_arm, path)


# --- the argument budget (011 FR-069) ----------------------------------------------------------------------------


def nested(depth: int) -> Any:
    value: Any = "v"
    for _ in range(depth):
        value = {"v": value}
    return value


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    "raw",
    [
        json.dumps({"decision": "D" * (1 << 20)}).encode(),
        json.dumps({"answers": nested(65)}).encode(),
    ],
    ids=["over 1 MiB", "nested over 64 levels"],
)
def test_arguments_over_the_budget_are_refused_before_the_body_runs(
    lamp_arm: Path, runs: dict[str, int], tool: str, raw: bytes
) -> None:
    before = tree(lamp_arm)

    result = call(lamp_arm, tool, raw=raw)

    assert result.status is EnvelopeStatus.error
    assert TOO_LARGE in codes(result)
    assert runs[tool] == 0
    assert stamped(result) == {}
    assert tree(lamp_arm) == before
    runs_on_valid_arguments(lamp_arm, tool, runs)


# --- the audit entry and the outbound path (011 FR-043, FR-063) ---------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [(QUESTIONS, {}), (RECORD, recorded_input()), (CHECK, {})],
    ids=["questions", "record", "check"],
)
def test_each_call_writes_one_audit_entry_and_passes_the_outbound_path_once(
    lamp_arm: Path, cut: Log, tool: str, arguments: dict[str, Any]
) -> None:
    result = call(lamp_arm, tool, arguments)

    assert result.status is EnvelopeStatus.ok, [found.message for found in result.findings]
    assert cut.events == ["cut"]
    (entry,) = entries_in(lamp_arm / AUDIT_PATH)
    assert (entry["tool"], entry["call_id"]) == (tool, "call")
    assert entry["provenance"] == wire(result)["provenance"]


def test_a_refused_call_writes_one_audit_entry_and_passes_the_outbound_path_once(
    lamp_arm: Path, cut: Log
) -> None:
    result = call(lamp_arm, CHECK, {"project": "/home/dev/lamp"})

    assert result.status is EnvelopeStatus.error
    assert cut.events == ["cut"]
    (entry,) = entries_in(lamp_arm / AUDIT_PATH)
    assert entry["tool"] == CHECK


# --- a seeded secret (FR-082) -------------------------------------------------------------------------------------


def test_a_secret_given_as_an_answer_is_refused_at_its_pointer_and_persisted_nowhere(
    lamp_arm: Path, runs: dict[str, int]
) -> None:
    arguments = recorded_input()
    arguments["answers"]["critique"] = {"value": SECRET}
    before = tree(lamp_arm)

    result = call(lamp_arm, RECORD, arguments)

    assert result.status is EnvelopeStatus.error
    assert runs[RECORD] == 0
    refused = [found for found in result.findings if found.argument is not None]
    assert [found.argument.pointer for found in refused] == ["/answers/critique/value"]  # type: ignore[union-attr]
    assert tree(lamp_arm) == before
    assert SECRET not in json.dumps(wire(result))
    assert len(entries_in(lamp_arm / AUDIT_PATH)) == 1
    assert SECRET not in "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in (lamp_arm / AUDIT_PATH).rglob("*")
        if path.is_file()
    )
    for path in lamp_arm.rglob("*"):
        if path.is_file():
            assert SECRET.encode() not in path.read_bytes(), path
    runs_on_valid_arguments(lamp_arm, RECORD, runs)


# --- the Phase 3 gate's fallback (bhn-bohp) -----------------------------------------------------------------------

SMOKE_PROJECT = os.environ.get("BENCHHAND_SMOKE_PROJECT")
SMOKE_ANSWERS = os.environ.get("BENCHHAND_SMOKE_ANSWERS")


def smoke_input() -> dict[str, Any]:
    """The arguments of the recording: BENCHHAND_SMOKE_ANSWERS as JSON, or the path of a JSON file, holding the
    input of `project.record_profile` (its `answers`, and a `decision` if wanted). Unset, the recording is given no
    answer, which the recorder refuses."""
    if not SMOKE_ANSWERS:
        return {"answers": {}}
    text = (
        SMOKE_ANSWERS
        if SMOKE_ANSWERS.lstrip().startswith("{")
        else Path(SMOKE_ANSWERS).read_text(encoding="utf-8")
    )
    loaded = json.loads(text)
    assert isinstance(loaded, dict), "BENCHHAND_SMOKE_ANSWERS holds a JSON object"
    return loaded


@pytest.mark.skipif(
    not SMOKE_PROJECT, reason="BENCHHAND_SMOKE_PROJECT names no project to run the profile tools on"
)
def test_profile_tools_on_project() -> None:
    assert SMOKE_PROJECT is not None
    root = Path(SMOKE_PROJECT)
    results = {
        QUESTIONS: call(root, QUESTIONS, {}),
        RECORD: call(root, RECORD, smoke_input()),
        CHECK: call(root, CHECK, {}),
    }
    for tool, result in results.items():
        verdict = None if result.verdict is None else result.verdict.value
        print(f"{tool}: status={result.status.value} verdict={verdict} findings={codes(result)}")  # noqa: T201

    assert results[QUESTIONS].status is EnvelopeStatus.ok
    assert results[RECORD].status in (EnvelopeStatus.ok, EnvelopeStatus.error)
    assert (results[CHECK].status, results[CHECK].verdict in (Verdict.pass_, Verdict.fail)) == (
        EnvelopeStatus.ok,
        True,
    )
