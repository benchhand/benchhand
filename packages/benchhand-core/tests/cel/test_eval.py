# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``CelHost.eval`` (spec 002, FR-025, FR-027, FR-028, FR-051; US4, SC-005, quickstart scenario 7): the scope's
declaration is checked against its profile, the activation is validated per variable against its own schema node
before the rule runs, a number its field can't hold is refused, and a failed evaluation gives ``cel.eval.unknown``
with no output."""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from benchhand_contracts import schema_at
from benchhand_contracts.models.cel.scope_schema import (
    BenchhandCelRuleScopeFileProvisional,
    OmittedField,
    ScopeDeclaration,
    ScopeSlot,
    ScopeVariable,
)
from benchhand_contracts.validation import violations
from benchhand_core.cel import CelHost, EvalRefused, Evaluation, Program, ProgramRefused
from benchhand_core.cel import declaration as declaration_module
from benchhand_core.cel import host as host_module
from benchhand_core.cel.activation import unrepresentable_path
from benchhand_core.cel.declaration import (
    _JSON_TYPES,
    CONTRACTS_BASE,
    DECLARATION_MISMATCH,
    _message_name,
    _scalar_json_type,
    _Unresolved,
    pointer_tokens,
)
from benchhand_core.cel.findings import (
    ACTIVATION_INVALID,
    ACTIVATION_UNREPRESENTABLE,
    EVAL_UNKNOWN,
    PROFILE_INVALID,
)
from benchhand_core.cel.host import (
    EVAL_FAILED_MESSAGE,
    EXPLANATION_TYPE_MESSAGE,
    ITERATION_BUDGET_MESSAGE,
    OUTPUT_TYPE_MESSAGE,
    SLOT_MISMATCH,
    ProgramRole,
    _verified_bundle_program,
)
from benchhand_core.cel.profile import DECLARATION_SUFFIX, ScopeRefused
from benchhand_core.record.finding import Finding
from contracts_gen.cel_scopes import Location, _Refusal, _untyped_values, message_name
from google.protobuf import descriptor_pb2

from .conftest import TEST_VERIFICATION, generated_host

REPO_ROOT = Path(__file__).resolve().parents[4]
VOID = "flow.void_scope"
RIGOR = "rule_list.rigor"
STAGE_CHECK = "flow.stage_check"
SCHEMAS = REPO_ROOT / "packages" / "benchhand-contracts" / "src" / "benchhand_contracts" / "schemas"
EXAMPLES = SCHEMAS.parent / "examples"
ACTIVATION_SCHEMA = f"{CONTRACTS_BASE}flow/activation.schema.json"

_Field = descriptor_pb2.FieldDescriptorProto


def _declarations() -> list[ScopeDeclaration]:
    text = (REPO_ROOT / "contracts" / "cel" / "scopes.yaml").read_text(encoding="utf-8")
    return BenchhandCelRuleScopeFileProvisional.model_validate(yaml.safe_load(text)).scopes


SLOTS = {ScopeSlot.void_scope: VOID, ScopeSlot.rigor: RIGOR, ScopeSlot.stage_check: STAGE_CHECK}


@pytest.fixture(scope="module")
def host() -> CelHost:
    return CelHost(SLOTS)


@pytest.fixture
def verification_host(generated_profiles: Path) -> CelHost:
    """A host whose rigor slot is the generated ``test.verification``: ``row`` and ``bom`` over two record
    schemas, ``row``'s required ``evidence`` omitted, ``bom.mass`` a double and ``bom.supplier`` nullable."""
    return generated_host(generated_profiles, {ScopeSlot.rigor: TEST_VERIFICATION})


def _program(host: CelHost, slot: ScopeSlot, expression: str) -> Program:
    result = host.check(slot, expression)
    assert result.program is not None, result.issues
    return host.program(result.program.scope, result.program)


def _bundle_program(
    host: CelHost, scope: str, expression: str, role: ProgramRole = ProgramRole.output
) -> Program:
    """The program of ``expression`` as a verified bundle payload of ``scope`` in ``role``, whatever its output
    type."""
    loaded = host.load(scope)
    payload = loaded.env.compile(expression).serialize()
    return host.program(scope, _verified_bundle_program(scope, loaded.profile_digest, payload, role=role))


def _stage(**change: object) -> dict[str, object]:
    """The VOID scope's stage: parts, built on v3."""
    return {"id": "parts", "index": 5, "built_on": "v3", **change}


def _voided() -> dict[str, object]:
    return {"stage": {"id": "layout", "index": 4}, "version": "v3"}


def _void(**stage_change: object) -> dict[str, object]:
    """A VOID-scope activation: v3 at layout is voided, and parts was built on it."""
    return {"stage": _stage(**stage_change), "voided": _voided()}


def _record() -> dict[str, object]:
    return {
        "use_case": {"present": True},
        "requirements": [{"id": "REQ-001", "binds_visibility": False}],
        "interfaces": {"present": True},
        "selection": {"decision": {"present": True}},
        "concept": {},
        "bom": {"reconciled": True},
        "made_parts": [{"pn": "LMP-0001", "manufacturing_outputs": {"complete": True}}],
        "frozen": {"present": False},
        "flow": {"profile": []},
        "profile": {"findings": []},
    }


def _rigor() -> dict[str, object]:
    return {"policy": {"rigor": "standard"}, "record": _record()}


def _stage_check(**version_change: object) -> dict[str, object]:
    """A stage-check activation at release on v3, with no gate, decision or commitment."""
    version = {
        "label": "v3",
        "fast_checks": [],
        "drawings": [],
        "failed": [],
        "outputs": [],
        "expected_checks": [],
        "results": [],
        **version_change,
    }
    return {
        "stage": {"id": "release", "index": 12},
        "gates": {"items": []},
        "version": version,
        "unconfirmed_decisions": {"items": []},
        "commitments": {"items": []},
    }


def _row(**change: object) -> dict[str, object]:
    row = {
        "requirement": "REQ-001",
        "method": "T",
        "criteria": "travel",
        "result": "planned",
        "evidence": "e",
    }
    return {**row, **change}


def _bom(**change: object) -> dict[str, object]:
    bom: dict[str, object] = {
        "level": 1,
        "PN": "LMP-0001",
        "rev": "X1",
        "qty": 1,
        "title": "Base plate",
        "material": "PETG",
        "process": "fdm",
        "make_buy": "make",
        "supplier": None,
        "mass": 313,
    }
    return {**bom, **change}


class _Spy:
    """An expression that records each call, then raises ``error`` or returns ``result``."""

    def __init__(self, error: BaseException | None = None, result: object = None) -> None:
        self.calls: list[Mapping[str, object]] = []
        self.error = error
        self.result = result

    def eval(self, *, data: Mapping[str, object]) -> object:
        self.calls.append(data)
        if self.error is not None:
            raise self.error
        return self.result


def _minted(program: Program, **change: Any) -> Program:
    """``program`` with ``change``, made with the host's token as only ``CelHost.program`` does."""
    fields = {
        "scope": program.scope,
        "profile_digest": program.profile_digest,
        "slot": program.slot,
        "output_type": program.output_type,
        "expression": program.expression,
        "_role": program._role,
    }
    return Program(**(fields | change), _mint=host_module._MINT)


def _spied(program: Program, spy: _Spy) -> Program:
    """``program`` with ``spy`` as its expression."""
    return _minted(program, expression=spy)


def _refusal(host: CelHost, program: Program, activation: Mapping[str, object]) -> EvalRefused:
    spy = _Spy()
    with pytest.raises(EvalRefused) as refused:
        host.eval(_spied(program, spy), activation)
    assert spy.calls == [], "the rule ran on a refused activation"
    return refused.value


def _unknown(result: Evaluation) -> Finding:
    assert result.value is None
    assert result.unknown is not None
    assert result.unknown.code == EVAL_UNKNOWN
    return result.unknown


# --- evaluation ---------------------------------------------------------------------------------------------


def test_eval_gives_the_output(host: CelHost) -> None:
    program = _program(host, ScopeSlot.void_scope, "has(stage.built_on) && stage.built_on == voided.version")

    assert host.eval(program, _void()) == Evaluation(True, None)
    assert host.eval(program, _void(built_on="v2")) == Evaluation(False, None)


def test_eval_gives_a_list_of_strings(host: CelHost) -> None:
    program = _program(host, ScopeSlot.rigor, "[policy.rigor] + record.requirements.map(r, r.id)")

    result = host.eval(program, _rigor())

    assert result == Evaluation(("standard", "REQ-001"), None)


def test_eval_refuses_a_program_of_another_profile(host: CelHost) -> None:
    program = _program(host, ScopeSlot.void_scope, "true")
    elsewhere = _minted(program, profile_digest="0" * 64)

    with pytest.raises(ProgramRefused):
        host.eval(elsewhere, _void())


def test_eval_refuses_a_program_of_another_slot(host: CelHost) -> None:
    """A program bound to a slot this host doesn't type its scope by is refused, whatever its digest."""
    program = _program(host, ScopeSlot.void_scope, "true")

    with pytest.raises(ProgramRefused):
        host.eval(_minted(program, slot=ScopeSlot.edge_guard), _void())


@pytest.mark.parametrize(
    "slots",
    [{}, {ScopeSlot.void_scope: VOID, ScopeSlot.edge_guard: VOID}],
    ids=["no_slot", "two_slots"],
)
def test_program_needs_one_slot_for_its_scope(slots: dict[ScopeSlot, str]) -> None:
    unbound = CelHost(slots)
    loaded = unbound.load(VOID)
    payload = loaded.env.compile("true").serialize()
    checked = _verified_bundle_program(VOID, loaded.profile_digest, payload, role=ProgramRole.output)

    with pytest.raises(ProgramRefused, match="no single slot"):
        unbound.program(VOID, checked)


def test_program_comes_only_from_celhost_program(host: CelHost) -> None:
    """Neither the constructor nor ``dataclasses.replace`` makes a ``Program``, so a program's expression can't be
    swapped for one of another scope."""
    program = _program(host, ScopeSlot.void_scope, "true")
    other = _program(host, ScopeSlot.rigor, "[policy.rigor]")

    with pytest.raises(TypeError):
        Program(
            VOID,
            program.profile_digest,
            ScopeSlot.void_scope,
            "bool",
            other.expression,
            ProgramRole.output,
        )
    with pytest.raises(TypeError):
        dataclasses.replace(program, expression=other.expression)


# --- the packaged declaration against the profile -----------------------------------------------------------


def _write_declaration(profiles: Path, declaration: ScopeDeclaration) -> None:
    """Replace the packaged declaration of ``declaration``'s scope in the profile folder ``profiles``."""
    path = profiles / f"{declaration.name}{DECLARATION_SUFFIX}"
    path.write_text(declaration.model_dump_json(by_alias=True), encoding="utf-8")


def _host_with(
    profiles: Path, declaration: ScopeDeclaration, slots: Mapping[ScopeSlot, str] = SLOTS
) -> CelHost:
    """A host over ``profiles`` whose packaged declaration of ``declaration``'s scope is ``declaration``."""
    _write_declaration(profiles, declaration)
    return CelHost(slots)


def _void_declaration(**variable: str) -> ScopeDeclaration:
    """The VOID scope's shipped declaration, with ``variable`` changed on its first variable, ``stage``."""
    [declaration] = [scope for scope in _declarations() if scope.name == VOID]
    stage, *others = declaration.variables
    changed = ScopeVariable.model_validate(stage.model_dump(by_alias=True) | variable)
    return declaration.model_copy(update={"variables": [changed, *others]})


def _declaration_refusal(
    profiles: Path,
    declaration: ScopeDeclaration,
    slot: ScopeSlot,
    activation: dict[str, object],
    slots: Mapping[ScopeSlot, str] = SLOTS,
) -> str:
    changed = _host_with(profiles, declaration, slots)
    [finding] = _refusal(
        changed,
        _program(changed, slot, "['x']" if slot is ScopeSlot.rigor else "true"),
        activation,
    ).findings
    assert finding.code == ACTIVATION_INVALID
    return finding.message


MISMATCH = (
    "the schema node of variable stage isn't the one its profile types it by, so the scope's declaration "
    "can't be used"
)


def test_declaration_of_another_schema_node(profiles: Path) -> None:
    """A packaged declaration that points ``stage`` at ``StagePosition`` is refused, although a stage position
    would pass that node's validation and ``ParseDict`` would read its fields into a ``VoidScopeStage``."""
    declaration = _void_declaration(pointer="/$defs/StagePosition")
    position = {"id": "parts", "index": 5}
    assert violations(f"{ACTIVATION_SCHEMA}#/$defs/StagePosition", position) == []

    message = _declaration_refusal(
        profiles, declaration, ScopeSlot.void_scope, {"stage": position, "voided": _voided()}
    )

    assert message == MISMATCH


@pytest.mark.parametrize(
    "variable",
    [
        {"pointer": "/examples/not_an_index"},
        {"pointer": "/$defs/no_such_node"},
        {"pointer": "/$defs/VoidScopeStage/allOf/0"},
        {"pointer": "/oneOf/0"},
        {"pointer": "/one%4Ff/0"},
        {"pointer": "/$defs/VoidScopeStage/all%4Ff/0"},
        {"pointer": "/$defs/Void%ZZScopeStage"},
        {"pointer": "/$defs/VoidScopeStage/properties/id"},
        {"schema": f"{CONTRACTS_BASE}record/no-such.schema.json"},
    ],
    ids=[
        "array_index",
        "missing_node",
        "through_allof",
        "through_oneof",
        "through_percent_encoded_oneof",
        "through_percent_encoded_allof",
        "bad_percent_escape",
        "a_ref",
        "unknown_schema",
    ],
)
def test_declaration_pointer_unresolvable(profiles: Path, variable: dict[str, str]) -> None:
    """A pointer that doesn't resolve, resolves through a combinator, or lands on a node of another shape refuses
    with fixed text, never a resolver's exception."""
    message = _declaration_refusal(profiles, _void_declaration(**variable), ScopeSlot.void_scope, _void())

    assert message == MISMATCH


def test_declaration_omissions_must_be_the_profiles(generated_copy: Path) -> None:
    """Without the omission of ``row.evidence`` the scope's ``VerificationRow`` lacks a field the node has."""
    # On the generated test.verification scope: no shipped scope omits a field.
    path = generated_copy / f"{TEST_VERIFICATION}{DECLARATION_SUFFIX}"
    declaration = ScopeDeclaration.model_validate_json(path.read_text(encoding="utf-8"))
    assert declaration.omit
    changed = declaration.model_copy(update={"omit": []})

    message = _declaration_refusal(
        generated_copy,
        changed,
        ScopeSlot.rigor,
        {"row": _row(), "bom": _bom()},
        {ScopeSlot.rigor: TEST_VERIFICATION},
    )

    assert message.startswith("the schema node of variable row isn't")


def test_declaration_slot_must_be_the_hosts(profiles: Path) -> None:
    """A packaged declaration that gives ``flow.void_scope`` the ``checks_by_iteration`` slot is refused, so it
    can't make a list program pass for a scope the host types the VOID scope by."""
    [void] = [scope for scope in _declarations() if scope.name == VOID]
    changed = _host_with(profiles, void.model_copy(update={"slot": ScopeSlot.checks_by_iteration}))
    program = _program(changed, ScopeSlot.void_scope, "true")

    [finding] = _refusal(changed, program, _void()).findings

    assert (finding.code, finding.message) == (ACTIVATION_INVALID, SLOT_MISMATCH)
    listed = _bundle_program(changed, VOID, "['x']")
    with pytest.raises(EvalRefused):
        changed.eval(listed, _void())


@pytest.mark.parametrize(
    ("pointer", "tokens"),
    [
        ("", []),
        ("/a~1b/c~0d", ["a/b", "c~d"]),
        ("/a%7E1b", ["a/b"]),
        ("/one%4Ff/0", ["oneOf", "0"]),
        ("/~01", ["~1"]),
    ],
)
def test_pointer_tokens(pointer: str, tokens: list[str]) -> None:
    """A pointer is percent-decoded once, then split, then each token unescaped, ``~1`` before ``~0``."""
    assert pointer_tokens(pointer) == tokens


@pytest.mark.parametrize("pointer", ["/a~2b", "/a~", "no-root", "/%ff"])
def test_pointer_tokens_refuses(pointer: str) -> None:
    with pytest.raises(_Unresolved):
        pointer_tokens(pointer)


def test_declaration_percent_encoded_pointer_of_the_same_node(profiles: Path) -> None:
    """A percent-encoded spelling of ``/$defs/VoidScopeActivation/properties/stage`` names the same node, so it
    passes."""
    pointer = "/$defs/VoidScope%41ctivation/properties/stage"
    changed = _host_with(profiles, _void_declaration(pointer=pointer))
    program = _program(changed, ScopeSlot.void_scope, "stage.id == 'parts'")

    assert changed.eval(program, _void()) == Evaluation(True, None)


def test_declaration_of_other_variables(profiles: Path) -> None:
    declaration = _void_declaration(name="scope_stage")
    activation: dict[str, object] = {"scope_stage": _stage(), "voided": _voided()}

    message = _declaration_refusal(profiles, declaration, ScopeSlot.void_scope, activation)

    assert message == DECLARATION_MISMATCH


def test_declaration_naming_matches_the_generator() -> None:
    """Drift: every scope's packaged declaration is its entry of ``contracts/cel/scopes.yaml`` and passes against
    its packaged profile, and the naming rule ``declaration`` mirrors gives
    ``contracts_gen.cel_scopes.message_name`` for every ``$defs`` node and root of every published schema."""
    declarations = _declarations()
    checker = CelHost({scope.slot: scope.name for scope in declarations})
    for declaration in declarations:
        loaded = checker.load(declaration.name)
        verified = checker._verified_declaration(
            loaded, host_module._variable_messages(loaded), declaration.slot
        )
        assert verified == declaration
    compared = 0
    for path in sorted(SCHEMAS.rglob("*.schema.json")):
        rel_path = path.relative_to(SCHEMAS).as_posix()
        schema = json.loads(path.read_text(encoding="utf-8"))
        pointers = ["", *(f"/$defs/{key}" for key in schema.get("$defs", {}))]
        pointers += [
            f"/$defs/{key}/properties/{name}"
            for key, node in schema.get("$defs", {}).items()
            for name in node.get("properties", {})
            if isinstance(node, dict)
        ]
        for pointer in pointers:
            expected = message_name(Location(rel_path, pointer))
            assert _message_name(f"{CONTRACTS_BASE}{rel_path}", pointer_tokens(pointer)) == expected
            compared += 1
    assert compared > 100


@pytest.mark.parametrize(
    "node",
    [
        {"enum": ["inner", "commit"]},
        {"const": "x"},
        {"const": 3},
        {"const": 3.0},
        {"enum": [1, 2.5]},
        {"const": 2.5},
        {"const": True},
        {"enum": ["a", 1]},
        {"enum": [True, 1]},
        {"enum": []},
        {"enum": [None]},
        {"enum": ["a", None]},
        {"enum": [[1]]},
        {"const": {"a": 1}},
    ],
)
def test_an_untyped_enum_or_const_gets_the_generators_scalar_type_or_none(node: dict[str, object]) -> None:
    """Drift: the host's type of a primitive node without ``type`` is the generator's (FR-005), and where the
    generator refuses the node the host gives no type, so the declaration is refused."""
    try:
        generated: str | None = _untyped_values(node, Location("test/edge.schema.json", "")).name
    except _Refusal:
        generated = None
    host_type = _scalar_json_type(node)
    by_json_type = {json_type: primitive.value for primitive, json_type in _JSON_TYPES.items()}
    assert (None if host_type is None else by_json_type[host_type]) == generated


@pytest.fixture
def iteration_host(profiles: Path) -> Callable[[str], CelHost]:
    """A host whose scope ``test.iteration`` has the one variable ``iteration``, of the given CEL primitive, over
    ``Flow.Activation.Iteration``: an ``enum`` of strings without ``type``, as TypeSpec writes a union of string
    literals."""

    def build(variable_type: str) -> CelHost:
        variable = _variable("iteration", "flow/activation.schema.json", "/$defs/Iteration")
        return _custom_host(profiles, "test.iteration", [], (variable, variable_type))

    return build


def test_an_untyped_string_enum_declares_a_string_variable(iteration_host: Callable[[str], CelHost]) -> None:
    host = iteration_host("string")
    program = _program(host, ScopeSlot.gate_requirement, "iteration == 'inner'")

    assert host.eval(program, {"iteration": "inner"}) == Evaluation(True, None)


ITERATION_MISMATCH = (
    "the schema node of variable iteration isn't the one its profile types it by, so the scope's declaration "
    "can't be used"
)


def test_an_untyped_string_enum_declared_int_is_refused(iteration_host: Callable[[str], CelHost]) -> None:
    host = iteration_host("int")
    program = _program(host, ScopeSlot.gate_requirement, "iteration == 1")

    [finding] = _refusal(host, program, {"iteration": 1}).findings

    assert (finding.code, finding.message) == (ACTIVATION_INVALID, ITERATION_MISMATCH)


@pytest.mark.parametrize("variable_type", ["string", "int"])
def test_an_untyped_enum_of_mixed_types_is_refused(
    iteration_host: Callable[[str], CelHost], monkeypatch: pytest.MonkeyPatch, variable_type: str
) -> None:
    """An ``enum`` of a string and an integer has no one type, so no primitive declares it. No published node is
    such an enum, so the schema read gives one."""
    host = iteration_host(variable_type)
    program = _program(host, ScopeSlot.gate_requirement, "true")
    monkeypatch.setattr(declaration_module, "_resolved", lambda _schema, _tokens: {"enum": ["inner", 1]})

    [finding] = _refusal(host, program, {"iteration": "inner"}).findings

    assert (finding.code, finding.message) == (ACTIVATION_INVALID, ITERATION_MISMATCH)


# --- the activation (FR-027) ---------------------------------------------------------------------------------


def test_activation_invalid(host: CelHost) -> None:
    program = _program(host, ScopeSlot.void_scope, "stage.id == 'parts'")
    activation = _void()
    del cast(dict[str, object], activation["stage"])["index"]

    refused = _refusal(host, program, activation)

    [finding] = refused.findings
    assert finding.code == ACTIVATION_INVALID
    assert finding.subject == VOID
    assert finding.message == "variable stage breaks its schema at /: it lacks index"


def test_activation_invalid_quotes_no_value(host: CelHost) -> None:
    program = _program(host, ScopeSlot.void_scope, "true")

    refused = _refusal(host, program, _void(id="secret-status-value"))

    [finding] = refused.findings
    assert finding.code == ACTIVATION_INVALID
    assert finding.message.startswith("variable stage breaks its schema at /")
    assert "secret-status-value" not in finding.message


def test_activation_invalid_field_outside_the_schema(host: CelHost) -> None:
    """A member the schema doesn't admit is refused before ``ParseDict``, which would drop it silently."""
    program = _program(host, ScopeSlot.void_scope, "true")

    refused = _refusal(host, program, _void(unexpected="x"))

    [finding] = refused.findings
    assert finding.code == ACTIVATION_INVALID
    assert finding.message.startswith("variable stage breaks its schema")


@pytest.mark.parametrize(
    ("activation", "message"),
    [
        ({"voided": _voided()}, "the activation has no variable stage"),
        (
            {**_void(), "other": 1},
            "the activation holds a variable the scope doesn't declare",
        ),
    ],
)
def test_activation_invalid_variables(host: CelHost, activation: dict[str, object], message: str) -> None:
    program = _program(host, ScopeSlot.void_scope, "true")

    refused = _refusal(host, program, activation)

    assert [(finding.code, finding.message) for finding in refused.findings] == [
        (ACTIVATION_INVALID, message)
    ]


def test_eval_refuses_a_scope_without_its_packaged_declaration(profiles: Path) -> None:
    """The declaration is read from the package, as the profile is: a folder without it refuses the scope before
    the rule runs."""
    (profiles / f"{VOID}{DECLARATION_SUFFIX}").unlink()
    bare = CelHost({ScopeSlot.void_scope: VOID})
    program = _program(bare, ScopeSlot.void_scope, "true")
    spy = _Spy()

    with pytest.raises(ScopeRefused) as refused:
        bare.eval(_spied(program, spy), _void())

    assert spy.calls == []
    [finding] = refused.value.findings
    assert finding.code == PROFILE_INVALID
    assert f"{VOID}{DECLARATION_SUFFIX}" in finding.message


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"slot": "no_such_slot"}, "the declaration breaks its contract Cel.Scope.ScopeDeclaration at /slot"),
        ({"name": RIGOR}, "the declaration names another scope"),
    ],
    ids=["breaks_its_contract", "names_another_scope"],
)
def test_eval_refuses_a_packaged_declaration_the_reader_refuses(
    profiles: Path, change: dict[str, str], message: str
) -> None:
    path = profiles / f"{VOID}{DECLARATION_SUFFIX}"
    path.write_text(json.dumps(json.loads(path.read_text(encoding="utf-8")) | change), encoding="utf-8")
    changed = CelHost(SLOTS)
    program = _program(changed, ScopeSlot.void_scope, "true")

    with pytest.raises(ScopeRefused) as refused:
        changed.eval(program, _void())

    [finding] = refused.value.findings
    assert finding.code == PROFILE_INVALID
    assert finding.message.endswith(message)


def test_two_variable_scope(verification_host: CelHost) -> None:
    """Each variable is validated against its own schema node, before the projection drops ``row.evidence``."""
    # On the generated test.verification scope: no shipped scope has variables over two schemas or an omission.
    host = verification_host
    program = _program(host, ScopeSlot.rigor, "[row.result, string(bom.qty)]")

    assert host.eval(program, {"row": _row(), "bom": _bom()}) == Evaluation(("planned", "1"), None)

    without_evidence = _row()
    del without_evidence["evidence"]
    [row_refusal] = _refusal(host, program, {"row": without_evidence, "bom": _bom()}).findings
    assert row_refusal.message == "variable row breaks its schema at /: it lacks evidence"

    without_pn = _bom()
    del without_pn["PN"]
    [bom_refusal] = _refusal(host, program, {"row": _row(), "bom": without_pn}).findings
    assert bom_refusal.code == ACTIVATION_INVALID
    assert bom_refusal.message == "variable bom breaks its schema at /: it lacks PN"

    swapped = _refusal(host, program, {"row": _bom(), "bom": _row()}).findings
    assert [finding.message.split(" breaks")[0] for finding in swapped] == ["variable row", "variable bom"]


@pytest.mark.parametrize(
    "bom",
    [_bom(qty=True), _bom(mass=float("nan")), _bom(mass=float("inf"))],
    ids=["boolean_in_an_integer_field", "nan", "infinity"],
)
def test_activation_invalid_number(verification_host: CelHost, bom: dict[str, object]) -> None:
    """A boolean where a number goes, and a NaN or an infinity, are refused before the rule runs."""
    # On the generated test.verification scope: no shipped scope has a double field for NaN and infinity.
    host = verification_host
    program = _program(host, ScopeSlot.rigor, "[bom.PN]")

    [finding] = _refusal(host, program, {"row": _row(), "bom": bom}).findings

    assert finding.code == ACTIVATION_INVALID
    assert finding.message.startswith("variable bom breaks its schema")


# --- the numeric boundary (FR-051) ---------------------------------------------------------------------------


def _custom_host(
    profiles: Path,
    scope: str,
    files: Sequence[descriptor_pb2.FileDescriptorProto],
    typed: tuple[ScopeVariable, str],
    omit: Sequence[str] = (),
) -> CelHost:
    """A host whose scope ``scope`` has the one variable of ``typed``, a declaration and its CEL type, its
    descriptor set made of ``files``, and the omissions ``omit`` of that variable."""
    variable, variable_type = typed
    data = descriptor_pb2.FileDescriptorSet(file=list(files)).SerializeToString() if files else b""
    (profiles / f"{scope}.binpb").write_bytes(data)
    manifest: dict[str, Any] = json.loads((profiles / f"{VOID}.profile.json").read_text(encoding="utf-8"))
    manifest |= {
        "name": scope,
        "descriptor_set": {"file": f"{scope}.binpb", "sha256": hashlib.sha256(data).hexdigest()},
        "variables": [{"name": variable.name, "type": variable_type}],
    }
    (profiles / f"{scope}.profile.json").write_text(json.dumps(manifest), encoding="utf-8")
    omissions = [OmittedField(variable=variable.name, path=path) for path in omit]
    declaration = ScopeDeclaration(
        name=scope, slot=ScopeSlot.gate_requirement, variables=[variable], omit=omissions
    )
    _write_declaration(profiles, declaration)
    return CelHost({ScopeSlot.gate_requirement: scope})


def _variable(name: str, schema: str, pointer: str) -> ScopeVariable:
    return ScopeVariable.model_validate(
        {"name": name, "schema": f"{CONTRACTS_BASE}{schema}", "pointer": pointer}
    )


def _message_file(package: str, name: str, *fields: _Field) -> descriptor_pb2.FileDescriptorProto:
    file = descriptor_pb2.FileDescriptorProto(
        name=f"{package.replace('.', '/')}.proto", package=package, syntax="proto3"
    )
    file.message_type.add(name=name).field.extend(fields)
    return file


def _others(schema: str, pointer: str, *kept: str) -> list[str]:
    node = schema_at(f"{CONTRACTS_BASE}{schema}" + (f"#{pointer}" if pointer else ""))
    return [name for name in node["properties"] if name not in kept]


@pytest.fixture
def error_host(profiles: Path) -> CelHost:
    """A scope ``test.error`` whose variable ``error`` is ``provider/protocol``'s ``ErrorObject``, whose
    integer ``code`` has no bound, read as a message with an ``int64`` field ``code``."""
    file = _message_file(
        "benchhand.contracts.provider.protocol",
        "ErrorObject",
        _Field(name="code", number=1, type=_Field.TYPE_INT64),
        _Field(name="message", number=2, type=_Field.TYPE_STRING),
    )
    variable = _variable("error", "provider/protocol.schema.json", "/$defs/ErrorObject")
    message_type = "benchhand.contracts.provider.protocol.ErrorObject"
    return _custom_host(profiles, "test.error", [file], (variable, message_type), omit=["data"])


def _error(code: int) -> dict[str, object]:
    return {"code": code, "message": "m", "data": {"code": "internal-error"}}


@pytest.mark.parametrize("code", [2**63, -(2**63) - 1])
def test_unrepresentable(error_host: CelHost, code: int) -> None:
    program = _program(error_host, ScopeSlot.gate_requirement, "error.code != 0")

    refused = _refusal(error_host, program, {"error": _error(code)})

    [finding] = refused.findings
    assert finding.code == ACTIVATION_UNREPRESENTABLE
    assert finding.subject == "test.error"
    assert (
        finding.message == "variable error, field code, holds a number its field can't hold without rounding"
    )
    assert str(code) not in finding.message


@pytest.mark.parametrize("code", [2**63 - 1, -(2**63)])
def test_unrepresentable_boundary_is_held_exactly(error_host: CelHost, code: int) -> None:
    program = _program(error_host, ScopeSlot.gate_requirement, f"error.code == {code}")

    assert error_host.eval(program, {"error": _error(code)}) == Evaluation(True, None)


_FINDING = {
    "id": "overhang_1",
    "code": "process.fdm.overhang",
    "severity": "major",
    "outcome": "fail",
    "producer": {
        "bundle": ".benchhand/sealed/checks/v3/process-fdm",
        "manifest_sha256": "9b74c9897bac770ffc029102a200c5de4c5e7d1f3a2b6c8d9e0f1a2b3c4d5e6f",
    },
    "status": "open",
}


def test_unrepresentable_in_a_packaged_scope(host: CelHost) -> None:
    """A finding's ``attempts`` is a schema-valid integer at 2^63, one past its int64 field."""
    program = _program(host, ScopeSlot.stage_check, "true")
    findings = {"items": [{**_FINDING, "attempts": 2**63}]}

    refused = _refusal(host, program, _stage_check(findings=findings))

    [finding] = refused.findings
    assert finding.code == ACTIVATION_UNREPRESENTABLE
    assert finding.message.startswith("variable version, field findings.items.0.attempts,")
    assert host.eval(program, _stage_check(findings={"items": [{**_FINDING, "attempts": 2**63 - 1}]})) == (
        Evaluation(True, None)
    )


def test_unrepresentable_double(verification_host: CelHost) -> None:
    """An integer that a ``double`` field could hold only by rounding it is found, at its path."""
    # On the generated test.verification scope: no shipped scope has a double field.
    bom = verification_host.load(TEST_VERIFICATION).pool.FindMessageTypeByName(
        "benchhand.contracts.record.bom_row.BomRow"
    )

    assert unrepresentable_path(bom, {"mass": 2**53 + 1}) == "mass"
    assert unrepresentable_path(bom, {"mass": 2**53}) is None
    assert unrepresentable_path(bom, {"mass": 10**400}) == "mass"


def test_unrepresentable_in_a_repeated_field(profiles: Path) -> None:
    """``record/common``'s ``load.direction`` is a list of numbers: an item a double can hold only by rounding is
    refused at its index."""
    schema, pointer = "record/common.schema.json", "/$defs/load"
    file = _message_file(
        "benchhand.contracts.record.common",
        "Load",
        _Field(name="direction", number=1, type=_Field.TYPE_DOUBLE, label=_Field.LABEL_REPEATED),
    )
    variable = _variable("load", schema, pointer)
    omit = _others(schema, pointer, "direction")
    load_host = _custom_host(
        profiles, "test.load", [file], (variable, "benchhand.contracts.record.common.Load"), omit
    )
    program = _program(load_host, ScopeSlot.gate_requirement, "load.direction[2] > 0.0")
    load = {
        "id": "grip",
        "kind": "static",
        "magnitude": {"status": "unknown", "reason": "r"},
        "direction": [0, 0, 1],
    }

    assert load_host.eval(program, {"load": load}) == Evaluation(True, None)
    [finding] = _refusal(load_host, program, {"load": {**load, "direction": [0, 0, 2**53 + 1]}}).findings
    assert finding.code == ACTIVATION_UNREPRESENTABLE
    assert finding.message.startswith("variable load, field direction.2,")


def test_unrepresentable_in_a_map_value(profiles: Path) -> None:
    """``provider/manifest``'s ``timeouts`` maps a name to an integer with no upper bound: a value past int64 is
    refused, its key written as ``*``."""
    schema = "provider/manifest.schema.json"
    file = _message_file("benchhand.contracts.provider.manifest", "Manifest")
    entry = file.message_type[0].nested_type.add(name="TimeoutsEntry")
    entry.options.map_entry = True
    entry.field.extend(
        [
            _Field(name="key", number=1, type=_Field.TYPE_STRING),
            _Field(name="value", number=2, type=_Field.TYPE_INT64),
        ]
    )
    file.message_type[0].field.add(
        name="timeouts",
        number=1,
        type=_Field.TYPE_MESSAGE,
        label=_Field.LABEL_REPEATED,
        type_name=".benchhand.contracts.provider.manifest.Manifest.TimeoutsEntry",
    )
    variable = _variable("manifest", schema, "")
    message_type = "benchhand.contracts.provider.manifest.Manifest"
    manifest_host = _custom_host(
        profiles, "test.manifest", [file], (variable, message_type), _others(schema, "", "timeouts")
    )
    program = _program(manifest_host, ScopeSlot.gate_requirement, "manifest.timeouts['solver/solve'] > 0")
    examples = json.loads((EXAMPLES / "provider" / "manifest.examples.json").read_text(encoding="utf-8"))
    manifest = examples["cases"][0]["valid"][0]

    fits = {**manifest, "timeouts": {"solver/solve": 2**63 - 1}}
    assert manifest_host.eval(program, {"manifest": fits}) == Evaluation(True, None)
    past = {**manifest, "timeouts": {"solver/solve": 2**63}}
    [finding] = _refusal(manifest_host, program, {"manifest": past}).findings
    assert finding.code == ACTIVATION_UNREPRESENTABLE
    assert finding.message.startswith("variable manifest, field timeouts.*,")


@pytest.fixture
def level_host(profiles: Path) -> CelHost:
    """A scope ``test.level`` whose one variable is the primitive ``int`` ``bom-row#/properties/level``."""
    return _custom_host(
        profiles,
        "test.level",
        [],
        (_variable("level", "record/bom-row.schema.json", "/properties/level"), "int"),
    )


@pytest.mark.parametrize(("level", "expected"), [(1.0, 2), (-0.0, 1), (3, 4)])
def test_primitive_integer_reads_as_an_int(level_host: CelHost, level: float, expected: int) -> None:
    """A schema-valid integral float for an ``int`` variable reaches CEL as an int, so int arithmetic on it runs."""
    program = _program(level_host, ScopeSlot.gate_requirement, f"level + 1 == {expected}")

    assert level_host.eval(program, {"level": level}) == Evaluation(True, None)


def test_primitive_integer_refuses_a_fraction(level_host: CelHost) -> None:
    program = _program(level_host, ScopeSlot.gate_requirement, "level == 1")

    [finding] = _refusal(level_host, program, {"level": 1.5}).findings

    assert finding.code == ACTIVATION_INVALID


def test_primitive_variable_cant_be_swapped_for_another_node_of_its_type(
    profiles: Path, level_host: CelHost, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The PR #86 review case: ``bom-row``'s ``qty`` (minimum 1) and ``level`` (minimum 0) are both integers, so
    the profile's ``int`` alone can't tell a declaration of one from the other. A copied profile folder whose
    ``test.level`` declaration points at ``qty``, with the manifest and descriptor set unchanged, would refuse
    ``level: 0``. No public route reaches it: the constructor takes only the slot mapping and the size bound, no
    public method takes a folder or a declaration, and a host built after the copy exists still reads the
    installed folder (here ``profiles``, through the private seam), where 0 passes."""
    copy = profiles.parent / "copy"
    shutil.copytree(profiles, copy)
    qty = ScopeDeclaration(
        name="test.level",
        slot=ScopeSlot.gate_requirement,
        variables=[_variable("level", "record/bom-row.schema.json", "/properties/qty")],
        omit=[],
    )
    _write_declaration(copy, qty)
    slots = {ScopeSlot.gate_requirement: "test.level"}

    assert list(inspect.signature(CelHost).parameters) == ["scopes", "max_artifact_bytes"]
    public = {name: member for name, member in vars(CelHost).items() if not name.startswith("_")}
    assert {name: list(inspect.signature(member).parameters) for name, member in public.items()} == {
        "load": ["self", "scope", "opener", "reads"],
        "check": ["self", "scope", "expression"],
        "program": ["self", "scope", "checked"],
        "prepare": ["self", "program", "activation"],
        "eval": ["self", "program", "activation"],
        "constant": ["self", "scope", "checked"],
        "identity": ["self", "scope"],
    }
    for handed_in in ({"profiles": copy}, {"declarations": [qty]}):
        with pytest.raises(TypeError):
            CelHost(slots, **cast(dict[str, Any], handed_in))

    for checked in (level_host, CelHost(slots)):
        program = _program(checked, ScopeSlot.gate_requirement, "level == 0")
        assert checked.eval(program, {"level": 0}) == Evaluation(True, None)
        [finding] = _refusal(checked, program, {"level": -1}).findings
        assert finding.code == ACTIVATION_INVALID

    # Only the private seam reaches the copy, and there the swap shows: 0 breaks the qty node.
    monkeypatch.setattr(host_module, "_profiles_root", copy)
    swapped = CelHost(slots)
    program = _program(swapped, ScopeSlot.gate_requirement, "level == 0")
    [finding] = _refusal(swapped, program, {"level": 0}).findings
    assert finding.code == ACTIVATION_INVALID


# --- a failed evaluation (FR-028) ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("1 / (stage.index - 5) == 0", "the evaluation divided by zero"),
        (
            "has(stage.built_on) && {'other': true}[stage.built_on]",
            "the evaluation read a map key that the map doesn't hold",
        ),
        (
            "has(stage.built_on) && dyn(stage.built_on) < dyn(1)",
            "no overload of an operator takes the values it got",
        ),
    ],
    ids=["division_by_zero", "missing_map_key", "type_mismatch"],
)
def test_eval_unknown(host: CelHost, expression: str, message: str) -> None:
    program = _program(host, ScopeSlot.void_scope, expression)

    finding = _unknown(host.eval(program, _void(built_on="v37")))

    assert (finding.subject, finding.message) == (VOID, message)
    assert "v37" not in finding.message


def test_eval_unknown_iteration_budget(host: CelHost) -> None:
    """cel-expr-python's comprehension budget runs out on a list of 10,000 entries. The flow puts no bound on an
    activation list (spec 001, FR-063), so the budget is what stops the comprehension."""
    program = _program(host, ScopeSlot.stage_check, "version.fast_checks.all(c, c.current)")
    entries = 10_000

    def checks(count: int) -> list[dict[str, object]]:
        return [{"id": f"check.c{index}", "status": "pass", "current": True} for index in range(count)]

    fits = _stage_check(fast_checks=checks(entries - 1))
    at_bound = _stage_check(fast_checks=checks(entries))

    assert host.eval(program, fits) == Evaluation(True, None)
    assert _unknown(host.eval(program, at_bound)).message == ITERATION_BUDGET_MESSAGE


def test_eval_unknown_wrong_output_type(host: CelHost) -> None:
    """A program whose checked output isn't its slot's type, such as a bundle's of another kind, is a failed
    evaluation, never a coerced value."""
    program = _bundle_program(host, VOID, "stage.built_on")

    assert _unknown(host.eval(program, _void())).message == OUTPUT_TYPE_MESSAGE


def test_eval_unknown_checked_list_of_int(host: CelHost) -> None:
    """A checked ``list(int)`` that evaluates to ``[]`` isn't the empty ``list(string)`` a rule list falls
    through on: its checked type decides, before the value is read."""
    program = _bundle_program(host, RIGOR, "record.requirements.map(r, size(r.id)).filter(n, n > 50)")
    assert program.output_type == "list(int)"

    assert _unknown(host.eval(program, _rigor())).message == OUTPUT_TYPE_MESSAGE


def test_eval_explanation_gives_its_text(host: CelHost) -> None:
    """A rigor explanation's ``string`` program is evaluated on the activation and gives its text (FR-029), though the
    rigor slot's output is a ``list(string)``."""
    program = _bundle_program(host, RIGOR, "'rigor is ' + policy.rigor", ProgramRole.explanation)

    assert host.eval(program, _rigor()) == Evaluation("rigor is standard", None)


def test_eval_explanation_that_is_no_string_fails_closed(host: CelHost) -> None:
    """An explanation program's checked type must be ``string``: the rigor slot's own ``list(string)`` isn't
    accepted for it, as it is for the output."""
    program = _bundle_program(host, RIGOR, "['rigor']", ProgramRole.explanation)

    assert _unknown(host.eval(program, _rigor())).message == EXPLANATION_TYPE_MESSAGE
    output = _bundle_program(host, RIGOR, "['rigor']", ProgramRole.output)
    assert host.eval(output, _rigor()) == Evaluation(("rigor",), None)


@pytest.mark.parametrize("slot", [ScopeSlot.dispatch, ScopeSlot.fidelity], ids=["dispatch", "fidelity"])
def test_eval_explanation_on_a_string_slot_gives_text_not_the_output(profiles: Path, slot: ScopeSlot) -> None:
    """A dispatch or fidelity slot's output is a ``string``, as an explanation's is: each program gives its own
    text, and a caller reads the role it holds, never the other's."""
    [void] = [scope for scope in _declarations() if scope.name == VOID]
    string_host = _host_with(profiles, void.model_copy(update={"slot": slot}), {slot: VOID})
    activation = _void()

    output = _bundle_program(string_host, VOID, "'unknown'", ProgramRole.output)
    assert string_host.eval(output, activation) == Evaluation("unknown", None)
    explanation = _bundle_program(string_host, VOID, "'no handler'", ProgramRole.explanation)
    assert string_host.eval(explanation, activation) == Evaluation("no handler", None)


@pytest.mark.parametrize(
    "error",
    [RuntimeError("INTERNAL: something about DR-012"), OverflowError("DR-012"), KeyError("DR-012")],
    ids=["runtime_error", "overflow_error", "key_error"],
)
def test_eval_unknown_engine_exception(host: CelHost, error: Exception) -> None:
    """Any exception the engine raises is a failed evaluation with a fixed message, never its text."""
    program = _program(host, ScopeSlot.void_scope, "true")
    spy = _Spy(error)

    finding = _unknown(host.eval(_spied(program, spy), _void()))

    assert len(spy.calls) == 1
    assert finding.message == EVAL_FAILED_MESSAGE


class _BrokenValue:
    """An engine result whose type can't be read."""

    def type(self) -> object:
        raise OverflowError("DR-012")


def test_eval_unknown_result_extraction(host: CelHost) -> None:
    program = _program(host, ScopeSlot.void_scope, "true")

    finding = _unknown(host.eval(_spied(program, _Spy(result=_BrokenValue())), _void()))

    assert finding.message == EVAL_FAILED_MESSAGE


# `CelHost.constant`: a checked expression's value with no activation (spec 001, FR-006).

_RULE_SCOPES = {
    ScopeSlot.dispatch: "rule_list.dispatch",
    ScopeSlot.fidelity: "rule_list.fidelity",
    ScopeSlot.rigor: RIGOR,
}


@pytest.mark.parametrize(
    ("slot", "expression", "expected"),
    [
        (ScopeSlot.dispatch, '"unknown"', "unknown"),
        (ScopeSlot.dispatch, '"\\x75nknown"', "unknown"),
        (ScopeSlot.fidelity, '"no" + "ne"', "none"),
        (ScopeSlot.rigor, '["a"].filter(x, false)', ()),
    ],
)
def test_a_constant_gives_its_value_in_a_scope_with_required_inputs(
    slot: ScopeSlot, expression: str, expected: object
) -> None:
    host = CelHost(_RULE_SCOPES)
    assert host.load(_RULE_SCOPES[slot]).manifest.variables  # the scope has inputs an activation must give
    checked = host.check(slot, expression).program
    assert checked is not None
    result = host.constant(slot, checked)
    assert (result.value, result.unknown) == (expected, None)


def test_an_expression_that_reads_a_scope_variable_is_no_constant() -> None:
    host = CelHost(_RULE_SCOPES)
    checked = host.check(ScopeSlot.dispatch, 'obligation.family == "x" ? "unknown" : "unknown"').program
    assert checked is not None
    result = host.constant(ScopeSlot.dispatch, checked)
    assert result.value is None
    assert result.unknown is not None


def test_a_constant_of_a_slot_the_host_has_no_scope_for_is_refused() -> None:
    host = CelHost(_RULE_SCOPES)
    checked = host.check(ScopeSlot.dispatch, '"unknown"').program
    assert checked is not None
    with pytest.raises(LookupError):
        host.constant(ScopeSlot.checks_by_iteration, checked)
