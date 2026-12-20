# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""project/profile 0.1.0: the inputs, the payloads and the descriptors of spec 005's three Phase 3 profile tools,
project.questions, project.record_profile and project.check_profile (spec 005, FR-077; plan.md, Contracts 3; lead
decision 005-Q1; critique C6; task review T3). Each test reads the generated registry, the published schemas, their
examples and the committed catalogue, as the chain and the catalogue check read them. The bodies and the chain test
are bead bhn-6bia's."""

from __future__ import annotations

import json
import shutil
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from ajv_support import run_ajv
from benchhand_contracts import Envelope, violations
from benchhand_contracts.validation import ContractValidator
from benchhand_core.envelope.store import ResultStore
from benchhand_core.middleware import bounding
from benchhand_core.middleware.descriptors import (
    DeclaredTool,
    ToolDescriptor,
    check_descriptors,
    defined_flags,
)
from benchhand_core.middleware.findings import RESULT_OVER_BOUND as OVER_BOUND
from benchhand_core.middleware.step import CallContext, Surface
from benchhand_core.record.profile.questions import QUESTIONS
from capability_catalogue.catalogue import load_catalogue
from capability_catalogue.checks import check_registry
from capability_catalogue.cli import CATALOGUE_FILE
from referencing import Registry

CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
PACKAGE = files("benchhand_contracts")
TOOLS = PACKAGE / "tools"
REPO_ROOT = Path(__file__).resolve().parents[1]
FLAGS_FILE = REPO_ROOT / "packages" / "benchhand" / "src" / "benchhand" / "flags.yaml"
SOURCE = REPO_ROOT / "contracts" / "project" / "profile.tsp"
SCHEMA_ID = f"{CONTRACTS}project/profile.schema.json"
NAMES = ["project.questions", "project.record_profile", "project.check_profile"]
NO_PROVIDER = {"warm": True, "warm_reason": "no provider ran"}

# plan.md, Contracts 3: the table of the three descriptors, value for value. None is "no idempotency key".
READ_HINTS = {"read_only": True, "destructive": False, "idempotent": True, "open_world": False}
WRITE_HINTS = {"read_only": False, "destructive": False, "idempotent": False, "open_world": False}
PLAN_TABLE = {
    "project.questions": ("read", "none", "sync", None, 3, READ_HINTS),
    "project.record_profile": ("write", "none", "sync", None, 3, WRITE_HINTS),
    "project.check_profile": ("read", "none", "sync", None, 3, READ_HINTS),
}

# Each title and description, word for word: what the tool does and its preconditions, never when to call it.
TEXT = {
    "project.questions": (
        "List the project-start questions",
        "Returns the project-start questions in order: each one's number and wording, the profile fields its answer"
        " fills with each field's default, and whether the question and each field apply to the project's product"
        " and parts, with the reason when one doesn't. Needs a project with a product record. Changes nothing.",
    ),
    "project.record_profile": (
        "Record the project profile",
        "Writes the answers to the project-start questions into design/product.yaml, as flow.profile and"
        " storage.sealed_binaries, and an accepted design decision that lists each answer and who gave it, both in"
        " one transaction. Every field that applies needs an answer or an accepted default, never both. Without"
        " decision, takes the next free DR-###. A second recording replaces the profile under its new decision."
        " Refuses, and writes nothing, for an answer to a field that doesn't apply, a field neither answered nor"
        " accepted or both, a decision id that is taken, a product.yaml that changed meanwhile, and one whose edit"
        " would drop a comment.",
    ),
    "project.check_profile": (
        "Check the project profile",
        "Checks the project's recorded profile: that it exists, cites an approving decision, records how each"
        " field that applies was settled and keeps each accepted default, and doesn't conflict with the parts,"
        " requirements, interfaces, FEA cases or policy. Returns the findings, with the verdict fail when one is an"
        " error and pass otherwise. Needs a project with a product record. Changes nothing.",
    ),
}

# Each tool's input and payload, as the registry and the catalogue name them.
CONTRACT_OF = {
    "project.questions": (
        "project/profile.schema.json#/$defs/ProjectQuestionsInput",
        "project/profile.schema.json#/$defs/ProfileQuestions",
    ),
    "project.record_profile": (
        "project/profile.schema.json",
        "project/profile.schema.json#/$defs/RecordedProfile",
    ),
    "project.check_profile": (
        "project/profile.schema.json#/$defs/ProjectCheckProfileInput",
        "project/profile.schema.json#/$defs/ProfileCheck",
    ),
}

UI_SHARED = REPO_ROOT / "ui" / "shared"
AJV_2020 = UI_SHARED / "node_modules" / "ajv" / "dist" / "2020.js"
needs_ajv = pytest.mark.skipif(
    shutil.which("node") is None or not AJV_2020.is_file(),
    reason="needs node and `pnpm install` in ui/",
)

# A bundled schema compiled by Ajv as `just contracts` compiles the published ones (ui/shared/scripts/
# gen-contracts.mjs): strict, with each x- keyword an annotation and formats unchecked.
AJV_BUNDLE = """\
const { default: loaded } = await import(cases.ajv);
const Ajv2020 = loaded.default ?? loaded;
const ajv = new Ajv2020({
  strictSchema: true, strictNumbers: true, strictTypes: false, strictTuples: false, strictRequired: false,
  validateFormats: false,
});
const keywords = new Set();
const walk = (node) => {
  if (Array.isArray(node)) node.forEach(walk);
  else if (node && typeof node === "object") {
    for (const [key, value] of Object.entries(node)) {
      if (key.startsWith("x-")) keywords.add(key);
      walk(value);
    }
  }
};
walk(cases.schema);
for (const keyword of keywords) ajv.addKeyword(keyword);
const check = ajv.compile(cases.schema);
console.log(JSON.stringify(cases.instances.map((instance) => check(instance))));
"""

ERROR_FINDING = {
    "code": "profile.not_asked",
    "severity": "error",
    "path": "design/product.yaml",
    "pointer": "/flow/profile/asked/critique",
    "message": "/flow/profile/critique has no flow.profile.asked entry: its question was never asked",
}


def _entries() -> dict[str, dict[str, Any]]:
    registry = json.loads((TOOLS / "registry.json").read_text())
    return {entry["descriptor"]["name"]: entry for entry in registry["tools"]}


def _bundle(name: str, side: str) -> ContractValidator:
    """A validator for the tool's bundled ``input`` or ``output`` schema alone, as a host reads it."""
    bundle = json.loads((TOOLS / f"{name}.{side}.schema.json").read_text())
    return ContractValidator(bundle, registry=Registry())


def _examples() -> dict[str, list[Any]]:
    """The published examples of the contract, by the schema id each validates against."""
    doc = json.loads((PACKAGE / "examples" / "project" / "profile.examples.json").read_text())
    return {case["schema_id"]: case["valid"] for case in doc["cases"]}


def _ajv_bundle_verdicts(name: str, side: str, instances: list[Any]) -> list[bool]:
    """What Ajv says of each instance against the tool's bundled ``input`` or ``output`` schema alone."""
    schema = json.loads((TOOLS / f"{name}.{side}.schema.json").read_text())
    return run_ajv(AJV_BUNDLE, {"ajv": AJV_2020.as_uri(), "schema": schema, "instances": instances})


def _ok(payload: dict[str, Any], verdict: str | None = None) -> dict[str, Any]:
    envelope = {"status": "ok", **NO_PROVIDER, "payload": payload, "findings": [], "next_actions": []}
    return envelope if verdict is None else {**envelope, "verdict": verdict}


def test_the_contract_is_published_at_0_1_0_provisional() -> None:
    schema = json.loads((PACKAGE / "schemas" / "project" / "profile.schema.json").read_text())

    assert (schema["$id"], schema["x-version"], schema["x-status"]) == (SCHEMA_ID, "0.1.0", "provisional")


@pytest.mark.parametrize("name", NAMES)
def test_each_descriptor_validates_against_tool_descriptor_and_spec_011s_check(name: str) -> None:
    entry = _entries()[name]
    input_schema = json.loads((TOOLS / entry["input_schema"]).read_text())
    declared = DeclaredTool(
        ToolDescriptor.model_validate(entry["descriptor"]),
        entry["input_schema"],
        list(input_schema.get("properties", {})),
        entry["payload"]["id"],
    )

    assert violations(f"{CONTRACTS}tool/descriptor.schema.json", entry["descriptor"]) == []
    assert check_descriptors([declared], defined_flags(FLAGS_FILE)) == []


@pytest.mark.parametrize("name", NAMES)
def test_each_descriptor_equals_the_plans_table(name: str) -> None:
    descriptor = _entries()[name]["descriptor"]

    assert (
        descriptor["access"],
        descriptor["stage_gate_class"],
        descriptor["execution_mode"],
        descriptor.get("idempotency_key"),
        descriptor["phase"],
        descriptor["annotations"],
    ) == PLAN_TABLE[name]
    assert "flag" not in descriptor


@pytest.mark.parametrize("name", NAMES)
def test_each_title_and_description_say_what_the_tool_does_and_its_preconditions(name: str) -> None:
    descriptor = _entries()[name]["descriptor"]

    assert (descriptor["title"], descriptor["description"]) == TEXT[name]


@pytest.mark.parametrize("name", NAMES)
def test_each_tool_registers_its_project_profile_input_and_payload(name: str) -> None:
    entry = _entries()[name]
    input_contract, payload_contract = CONTRACT_OF[name]

    assert entry["input"] == {"id": CONTRACTS + input_contract, "version": "0.1.0"}
    assert entry["payload"] == {"id": CONTRACTS + payload_contract, "version": "0.1.0"}
    assert (entry["input_schema"], entry["output_schema"]) == (
        f"{name}.input.schema.json",
        f"{name}.output.schema.json",
    )


@pytest.mark.parametrize(
    ("name", "model"),
    [("project.questions", "ProjectQuestionsInput"), ("project.check_profile", "ProjectCheckProfileInput")],
)
def test_questions_and_check_profile_declare_no_arguments_as_their_input(name: str, model: str) -> None:
    assert f"model {model} is Tool.Descriptor.NoArguments;" in SOURCE.read_text(encoding="utf-8")
    bundle = json.loads((TOOLS / f"{name}.input.schema.json").read_text())

    assert (bundle["type"], bundle["additionalProperties"], "properties" in bundle) == (
        "object",
        False,
        False,
    )
    assert _bundle(name, "input").is_valid({})
    assert not _bundle(name, "input").is_valid({"project": "/home/dev/lamp"})


def test_every_input_and_payload_example_validates_against_its_schema() -> None:
    examples = _examples()

    assert sorted(examples) == sorted(
        f"{SCHEMA_ID}{suffix}"
        for suffix in (
            "",
            "#/$defs/RecordedProfile",
            "#/$defs/ProjectQuestionsInput",
            "#/$defs/ProfileQuestions",
            "#/$defs/ProjectCheckProfileInput",
            "#/$defs/ProfileCheck",
        )
    )
    for schema_id, instances in examples.items():
        for instance in instances:
            assert violations(schema_id, instance) == [], (schema_id, instance)


@pytest.mark.parametrize("name", NAMES)
def test_every_payload_example_validates_inside_its_tools_ok_envelope(name: str) -> None:
    _input_contract, payload_contract = CONTRACT_OF[name]
    payloads = _examples()[CONTRACTS + payload_contract]

    assert payloads
    for payload in payloads:
        verdict = payload.get("verdict")
        assert _bundle(name, "output").is_valid(_ok(payload, verdict)), payload


def test_the_record_profile_output_publishes_a_refusal_that_fits_its_envelope() -> None:
    """FR-077: the refusal example is the tool's own, published in its bundled output schema from the project
    contract's x-tool-result; the recorder test (record/profile/test_record.py) proves the order of its findings."""
    bundle = json.loads((TOOLS / "project.record_profile.output.schema.json").read_text())
    refusals = bundle.get("examples", [])

    assert [(refusal["status"], "payload" in refusal) for refusal in refusals] == [("error", False)]
    assert _bundle("project.record_profile", "output").is_valid(refusals[0])
    # An error carries at least one finding (envelope/envelope), so a refusal never stands without its reason.
    assert not _bundle("project.record_profile", "output").is_valid({**refusals[0], "findings": []})


QUESTION_FIELDS = [
    (1, ["fea"]),
    (2, ["stack_up"]),
    (3, ["critique"]),
    (4, []),
    (
        5,
        [
            "processes/fdm/supports",
            "processes/fdm/overhang_deg",
            "processes/fdm/bridge_mm",
            "processes/fdm/min_wall_mm",
            "processes/fdm/min_feature_mm",
            "processes/fdm/warp",
        ],
    ),
    (6, ["processes/fdm/orientation", "processes/fdm/cosmetic_faces"]),
    (
        7,
        [
            "processes/fdm/print_in_place",
            "processes/fdm/pip_clearance_mm/xy",
            "processes/fdm/pip_clearance_mm/z",
        ],
    ),
    (8, ["storage/sealed_binaries"]),
]
"""Every project-start question in order, with the fields its answer fills, as FR-001 and FR-004 list them."""


def _questions_examples() -> list[list[dict[str, Any]]]:
    return [payload["questions"] for payload in _examples()[f"{SCHEMA_ID}#/$defs/ProfileQuestions"]]


def test_each_questions_example_is_a_full_response_with_every_question_in_order() -> None:
    examples = _questions_examples()
    service = [
        (question.number, question.text, [(field.asked_key, field.default) for field in question.fields])
        for question in QUESTIONS
    ]

    assert len(examples) == 2
    for questions in examples:
        listed = [
            (question["number"], [field["field"] for field in question["fields"]]) for question in questions
        ]
        assert listed == QUESTION_FIELDS
        assert [
            (
                question["number"],
                question["wording"],
                [(field["field"], field["default"]) for field in question["fields"]],
            )
            for question in questions
        ] == service


def test_the_questions_examples_give_each_entry_that_does_not_apply_its_reason() -> None:
    """The first example's product plans no FDM process, so questions 4 to 7 and their fields don't apply; the
    second's plans FDM and doesn't offer print-in-place, so only the two clearances don't."""

    def not_applying(questions: list[dict[str, Any]]) -> list[tuple[int, str | None, str]]:
        entries = [(question["number"], None, question.get("reason", "")) for question in questions]
        entries += [
            (question["number"], field["field"], field.get("reason", ""))
            for question in questions
            for field in question["fields"]
        ]
        return [entry for entry in entries if entry[2]]

    without_fdm, without_print_in_place = _questions_examples()

    assert not_applying(without_fdm) == [
        *((number, None, "fdm_not_planned") for number in (4, 5, 6, 7)),
        *(
            (number, field, "fdm_not_planned")
            for number, fields in QUESTION_FIELDS
            if number in (5, 6, 7)
            for field in fields
        ),
    ]
    assert not_applying(without_print_in_place) == [
        (7, "processes/fdm/pip_clearance_mm/xy", "print_in_place_not_offered"),
        (7, "processes/fdm/pip_clearance_mm/z", "print_in_place_not_offered"),
    ]
    for questions in (without_fdm, without_print_in_place):
        entries = [*questions, *(field for question in questions for field in question["fields"])]
        assert all(entry["applies"] is ("reason" not in entry) for entry in entries)


@pytest.mark.parametrize("where", ["question", "field"])
def test_an_entry_needs_its_reason_exactly_when_it_does_not_apply(where: str) -> None:
    field = {"field": "fea", "default": {"enabled": True, "mode": "accurate"}, "applies": True}
    question = {"number": 1, "wording": "Should I simulate it?", "applies": True, "fields": [field]}

    def payload(change: dict[str, Any]) -> dict[str, Any]:
        if where == "field":
            return {"questions": [{**question, "fields": [{**field, **change}]}]}
        return {"questions": [{**question, **change}]}

    schema = f"{SCHEMA_ID}#/$defs/ProfileQuestions"
    assert violations(schema, payload({})) == []
    assert violations(schema, payload({"applies": False, "reason": "fdm_not_planned"})) == []
    assert violations(schema, payload({"applies": False})) != []
    assert violations(schema, payload({"reason": "fdm_not_planned"})) != []
    assert violations(schema, payload({"applies": False, "reason": "no printer"})) != []


def test_a_check_profile_example_with_one_error_finding_carries_the_verdict_fail() -> None:
    payloads = _examples()[f"{SCHEMA_ID}#/$defs/ProfileCheck"]
    failing = [
        payload
        for payload in payloads
        if [finding["severity"] for finding in payload["findings"]] == ["error"]
    ]

    assert [payload["verdict"] for payload in failing] == ["fail"]
    assert _bundle("project.check_profile", "output").is_valid(_ok(failing[0], "fail"))


@pytest.mark.parametrize(
    ("findings", "verdict", "valid"),
    [
        ([], "pass", True),
        ([], "fail", False),
        ([ERROR_FINDING], "fail", True),
        ([ERROR_FINDING], "pass", False),
        ([{**ERROR_FINDING, "severity": "warning"}], "pass", True),
        ([{**ERROR_FINDING, "severity": "warning"}], "fail", False),
        ([{**ERROR_FINDING, "severity": "info"}, ERROR_FINDING], "fail", True),
        ([{**ERROR_FINDING, "severity": "info"}, ERROR_FINDING], "pass", False),
    ],
)
def test_the_check_verdict_is_fail_exactly_when_a_finding_is_an_error(
    findings: list[dict[str, Any]], verdict: str, valid: bool
) -> None:
    payload = {"verdict": verdict, "findings": findings}

    assert (violations(f"{SCHEMA_ID}#/$defs/ProfileCheck", payload) == []) is valid
    assert _bundle("project.check_profile", "output").is_valid(_ok(payload, verdict)) is valid


NO_ERROR = {"verdict": "pass", "findings": []}
ONE_ERROR = {"verdict": "fail", "findings": [ERROR_FINDING]}
GENERIC_ERROR = {
    "status": "error",
    **NO_PROVIDER,
    "findings": [{**ERROR_FINDING, "code": "record.version_unsupported", "pointer": "/record_version"}],
    "next_actions": [],
}
# A check with more findings than a result's bound holds, so its payload alone is over the bound and the chain sends
# its fallback (spec 011, FR-063).
MANY_ERRORS = {"verdict": "fail", "findings": [ERROR_FINDING] * 100}
FALLBACK_BUDGET = 4_096


def _real_fallback(verdict: str = "fail") -> dict[str, Any]:
    """The chain's own fallback for an ok check result over its bound, from the production cut and fallback."""
    whole = Envelope.model_validate(_ok(MANY_ERRORS, verdict))
    context = CallContext(
        project_root=None, session_id="s1", call_id="c1", benchhand_version="0.0.0", surface=Surface.mcp
    )
    sent = bounding.bound(
        whole, context, ResultStore(), tool="project.check_profile", budget=FALLBACK_BUDGET
    ).to_wire()
    assert "payload" not in sent and "truncated" in sent, "the cut must send the fallback"
    assert OVER_BOUND in [finding["code"] for finding in sent["findings"]]
    return sent


@needs_ajv
@pytest.mark.parametrize(
    ("mismatch", "match"),
    [
        (_ok(ONE_ERROR, "pass"), _ok(ONE_ERROR, "fail")),
        (_ok(NO_ERROR, "fail"), _ok(NO_ERROR, "pass")),
        (_ok(ONE_ERROR), _ok(ONE_ERROR, "fail")),
        (_ok(NO_ERROR), _ok(NO_ERROR, "pass")),
        ({key: value for key, value in _real_fallback().items() if key != "verdict"}, _real_fallback()),
    ],
    ids=[
        "pass-over-fail",
        "fail-over-pass",
        "omitted-over-fail",
        "omitted-over-pass",
        "omitted-without-payload",
    ],
)
def test_an_ok_check_result_carries_its_payloads_verdict_on_its_envelope(
    mismatch: dict[str, Any], match: dict[str, Any]
) -> None:
    """FR-077, spec 008 FR-034: the bundled output schema refuses an ok result whose envelope verdict differs from
    its payload's, or is left out, in both validators, and still takes the matching result, the chain's real
    fallback for a result over its bound, which keeps the verdict without the payload, and a generic error."""
    instances = [mismatch, match, _real_fallback(), GENERIC_ERROR]
    expected = [False, True, True, True]

    assert [
        _bundle("project.check_profile", "output").is_valid(instance) for instance in instances
    ] == expected
    assert _ajv_bundle_verdicts("project.check_profile", "output", instances) == expected


def _without_over_bound(result: dict[str, Any]) -> dict[str, Any]:
    return {**result, "findings": [item for item in result["findings"] if item["code"] != OVER_BOUND]}


def _unmarked(result: dict[str, Any]) -> dict[str, Any]:
    findings = [
        {**item, "synthetic": False} if item["code"] == OVER_BOUND else item for item in result["findings"]
    ]
    return {**result, "findings": findings}


@needs_ajv
def test_an_ok_check_result_without_its_payload_is_refused_unless_it_is_the_chains_fallback() -> None:
    """FR-077: an ok result that leaves the payload out, as a body does that leaves ``ResultParts.payload`` at its
    default, can't report a bare verdict. Only the chain's fallback leaves it out, and it carries ``truncated`` and
    its synthetic ``chain.result.over_bound`` finding; without either it is refused, in both validators."""
    fallback = _real_fallback()
    bare = {"status": "ok", **NO_PROVIDER, "findings": [], "next_actions": []}
    instances = [
        {**bare, "verdict": "pass"},
        {**bare, "verdict": "fail"},
        {key: value for key, value in fallback.items() if key != "truncated"},
        _without_over_bound(fallback),
        _unmarked(fallback),
        fallback,
    ]
    expected = [False, False, False, False, False, True]

    assert [
        _bundle("project.check_profile", "output").is_valid(instance) for instance in instances
    ] == expected
    assert _ajv_bundle_verdicts("project.check_profile", "output", instances) == expected


def test_only_check_profile_ties_the_envelope_verdict_to_its_payload() -> None:
    """The rule is the tool's own: another tool's ok result still takes no verdict, and the shared envelope is
    unchanged."""
    payload = {"decision": "DR-004", "asked": {"fea": "user"}}

    assert _bundle("project.record_profile", "output").is_valid(_ok(payload))
    assert violations(f"{CONTRACTS}envelope/envelope.schema.json", _ok(ONE_ERROR)) == []


@pytest.mark.parametrize(
    ("answers", "pointer"),
    [
        (
            {"processes": {"fdm": {"min_wall_mm": {"value": "ghp_0123456789abcdefSECRET"}}}},
            "/answers/processes/fdm/min_wall_mm/value",
        ),
        ({"critique": {"value": "ghp_0123456789abcdefSECRET"}}, "/answers/critique/value"),
        ({"fea": {"value": "on"}}, "/answers/fea/value"),
        ({"stack_up": {"accepted_default": False}}, "/answers/stack_up/accepted_default"),
        ({"storage": {"results_in_git": {"value": True}}}, "/answers/storage"),
        ({"motion": {"value": "auto"}}, "/answers"),
    ],
)
def test_an_answer_outside_its_fields_product_contract_is_refused_by_the_input(
    answers: dict[str, Any], pointer: str
) -> None:
    """FR-082: each answer takes its field's enum, boolean or number, so a pasted string is refused at the input,
    before any body runs; an accepted default is only ever true; and a field no question fills has no answer."""
    assert [violation.pointer for violation in violations(SCHEMA_ID, {"answers": answers})] == [pointer]
    assert not _bundle("project.record_profile", "input").is_valid({"answers": answers})


@pytest.mark.parametrize(
    "arguments",
    [
        {"answers": {}},
        {"answers": {"fea": {"value": {"enabled": True, "mode": "fast", "fast_band_pct": 10}}}},
        {"answers": {"processes": {"fdm": {"min_wall_mm": {"value": "calibrated"}}}}},
        {"answers": {"processes": {"fdm": {"overhang_deg": {"value": "off"}}}}},
        # Both and neither reach the recording, which names them (profile.answer_conflict, .answer_missing).
        {"answers": {"critique": {"value": "full", "accepted_default": True}}},
        {"answers": {"critique": {}}},
        {"answers": {"storage": {"sealed_binaries": {"value": "git"}}}, "decision": "DR-012"},
    ],
)
def test_the_input_passes_every_typed_answer_and_leaves_both_or_neither_to_the_recording(
    arguments: dict[str, Any],
) -> None:
    assert violations(SCHEMA_ID, arguments) == []
    assert _bundle("project.record_profile", "input").is_valid(arguments)


@pytest.mark.parametrize("arguments", [{}, {"answers": {}, "decision": "DR-1"}, {"answers": {}, "date": "x"}])
def test_the_input_needs_answers_and_takes_only_a_well_formed_decision(arguments: dict[str, Any]) -> None:
    assert not _bundle("project.record_profile", "input").is_valid(arguments)


@pytest.mark.parametrize(
    ("asked", "valid"),
    [
        ({"fea": "user", "storage/sealed_binaries": "asked-accepted-default"}, True),
        ({"processes/fdm/pip_clearance_mm/xy": "user"}, True),
        ({"motion": "user"}, False),
        ({"fea": "stated"}, False),
    ],
)
def test_the_recorded_payload_keys_each_asked_entry_by_a_profile_field(
    asked: dict[str, str], valid: bool
) -> None:
    payload = {"decision": "DR-004", "asked": asked}

    assert (violations(f"{SCHEMA_ID}#/$defs/RecordedProfile", payload) == []) is valid
    assert _bundle("project.record_profile", "output").is_valid(_ok(payload)) is valid


def test_spec_011s_catalogue_check_passes_with_the_three_entries_in_the_descriptor_vocabularies() -> None:
    catalogue = load_catalogue(REPO_ROOT / CATALOGUE_FILE)
    tools = {tool["name"]: tool for tool in catalogue.tools}
    registry = json.loads((TOOLS / "registry.json").read_text())

    assert check_registry(catalogue, registry) == []
    for name in NAMES:
        input_contract, payload_contract = CONTRACT_OF[name]
        tool = tools[name]
        descriptor = _entries()[name]["descriptor"]
        assert (tool["input"], tool["output"]) == (input_contract, payload_contract), name
        assert (tool["status"], tool["source"]["kind"]) == ("planned", "contract"), name
        assert (tool["access"], tool["envelope"], tool["gate"], tool["phase"]) == (
            descriptor["access"],
            descriptor["execution_mode"],
            descriptor["stage_gate_class"],
            descriptor["phase"],
        ), name
        line = int(tool["source"]["ref"].rpartition(":")[2])
        assert f'name: "{name}"' in SOURCE.read_text(encoding="utf-8").splitlines()[line - 1], name


def test_versioning_lists_project_profile_at_0_1_0_provisional() -> None:
    text = (REPO_ROOT / "docs" / "contract" / "versioning.md").read_text(encoding="utf-8")

    assert "\n`project/profile.schema.json` (version `0.1.0`) is provisional." in text
