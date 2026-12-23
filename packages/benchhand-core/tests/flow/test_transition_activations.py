# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The slot activations and the versions the sealed-version reader gives them (spec 001, data-model.md \"Flow activation\"; spec 003 FR-016)."""

from __future__ import annotations

import inspect
import json
import shutil
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from benchhand_contracts import schema_at, violations
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.record.common_schema import Outcome
from benchhand_core.cel import CelHost, CheckedProgram, Evaluation, Program
from benchhand_core.flow import (
    facts,
)
from benchhand_core.flow.activation import (
    edge_activation,
    gate_activation,
    read_sealed_version,
)
from benchhand_core.flow.cel import FlowCel
from benchhand_core.flow.facts import FactReader, NoLateFacts
from benchhand_core.gateflow.definition import FlowLoad, LoadedFlow
from benchhand_core.record.evidence.built import BundleKind
from benchhand_core.storage.labels import check_label_collisions, write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from pydantic import ValidationError
from record.evidence.conftest import build, seal, stage_results

from flow.legacy_loader import load_flow

from .conftest import shipped_rule_lists
from .transition_support import (
    ACTIVATION,
    _approval_request,
    _approve,
    _at,
    _bundle,
    _collide,
    _context,
    _decide,
    _gates,
    _packet,
    _passes,
    _passing_full_check,
    _project,
    _record,
    _refused_with,
    _request,
    _stage_of,
    _state,
    _Synthetic,
    _valid,
)
from .transition_support import flow as flow  # noqa: F401 - the fixture
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture
from .transition_support import shipped_flow as shipped_flow  # noqa: F401 - the fixture


def test_each_built_activation_validates_against_flow_activation(lamp_arm: Path, flow: LoadedFlow) -> None:
    sha = build(lamp_arm, carried=("build", "full"))
    record = _record(lamp_arm)
    _bundle(lamp_arm, "v1", "build", _packet(record, "pass"), sha, check="build")
    _bundle(lamp_arm, "v1", "full", _packet(record, "pass"), sha)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    context = _context(lamp_arm, flow, NoLateFacts())
    sealed = read_sealed_version(lamp_arm, record, "v1", legacy_record=True)
    assert sealed is not None

    gate = _valid("GateActivation", gate_activation(context, "layout_freeze", sealed, _request(quote="yes")))
    _valid("GateActivation", gate_activation(context, "intent"))
    edge = _valid(
        "EdgeActivation",
        edge_activation(context.record, context.facts, context.profile, frozen=context.frozen),
    )

    assert gate["version"] == {
        "label": "v1",
        "manifest_sha256": sha,
        "fast_checks": [{"id": "build", "status": "pass", "current": True}],
        "drawings": [{"id": "drawings.not_assessed", "published": False}],
        "failed": [],
        "outputs": [],
        "expected_checks": [
            {
                "check": "expected_checks.not_derived",
                "iteration": "full",
                "present": False,
                "bound": False,
                "sealed": False,
                "complete": False,
            }
        ],
        "results": [
            {
                "check": "results.not_derived",
                "bundle": ".benchhand/sealed/checks/results.not_derived",
                "obligation": "results.not_derived@product",
                "outcome": "missing",
                "due": True,
                "in_scope": True,
                "accepted_not_verified": False,
            }
        ],
    }
    assert gate["full_check"] == {
        "status": "pass",
        "version": "v1",
        "cases": [],
        "sweep": {"unproved_intervals": ["sweep.not_assessed"]},
    }
    assert gate["provisional"] == {"id": "DR-011"}
    assert gate["prev_human_gate"] == {"id": "variant", "kind": "single-human", "approved": False}
    assert (gate["light_review"], edge["critique"]) == ({}, {})


@pytest.mark.parametrize(
    ("fields", "approved"),
    [
        ({"quote": "Yes, approve it."}, True),
        ({}, False),  # an empty answer: no words of the user's
        ({"decision": "void", "quote": "No, not this one."}, False),  # declined
    ],
)
def test_only_an_approval_with_the_users_words_reads_approved(
    lamp_arm: Path, flow: LoadedFlow, fields: dict[str, Any], approved: bool
) -> None:
    built = gate_activation(_context(lamp_arm, flow, NoLateFacts()), "intent", request=_request(**fields))

    assert built.answer is not None
    assert (built.answer.present, built.answer.approved) == (True, approved)


def test_a_blank_answer_never_reaches_the_activation() -> None:
    with pytest.raises(ValidationError):
        _request(quote="   ")


def test_the_default_fact_reader_gives_no_late_fact_and_a_requirement_on_one_fails(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    reader = NoLateFacts()
    data = _valid("GateActivation", gate_activation(_context(lamp_arm, flow, reader), "variant"))

    assert (
        reader.concept_handoff(),
        reader.light_reviews("v1"),
        reader.critique(),
        reader.selection_current(),
    ) == (
        None,
        None,
        None,
        None,
    )
    assert "STUB(bhn-e3aj)" in inspect.getsource(facts.NoLateFacts)
    assert "handoff" not in data["record"]["concept"]  # type: ignore[index]
    assert not _passes(flow, "variant", "human", data, "record.concept.handoff.checked")


def test_flow_activation_selection_facts_gains_an_optional_boolean_current() -> None:
    """flow/activation 0.7.0: SelectionFacts.current is an optional boolean, not a Presence (spec 013, FR-074)."""
    selection = schema_at(f"{ACTIVATION}#/$defs/SelectionFacts")

    assert (selection["required"], selection["properties"]["current"]["type"]) == (["decision"], "boolean")
    assert violations(f"{ACTIVATION}#/$defs/SelectionFacts", {"decision": {"present": True}}) == []
    assert (
        violations(f"{ACTIVATION}#/$defs/SelectionFacts", {"decision": {"present": True}, "current": True})
        == []
    )
    assert (
        violations(
            f"{ACTIVATION}#/$defs/SelectionFacts",
            {"decision": {"present": True}, "current": {"present": True}},
        )
        != []
    )


class _SelectionCurrency(NoLateFacts):
    """A producer's selection-currency fact, as spec 013's B1 gives it."""

    def __init__(self, current: bool) -> None:
        self.current = current

    def selection_current(self) -> bool | None:
        return self.current


# The has()-guarded read every rule on the currency fact makes (spec 001, FR-060; spec 013, FR-074).
_CURRENT = "has(record.selection.current) && record.selection.current"


# The CEL host types each slot of flow.yaml by its packaged scope, as the engine's checker of record (spec 002).
_HOST_SCOPES = {
    ScopeSlot.gate_requirement: "flow.gate",
    ScopeSlot.edge_guard: "flow.edge",
    ScopeSlot.void_scope: "flow.void_scope",
    ScopeSlot.stage_check: "flow.stage_check",
}


def _host_load(host: CelHost, rule: str) -> FlowLoad:
    """The shipped flow.yaml with `rule` added to the layout_freeze gate's provisional step, loaded with the CEL
    host as its checker."""
    data = yaml.safe_load((files("benchhand_core.flow") / "data" / "flow.yaml").read_bytes())
    (gate,) = [gate for gate in data["gates"] if gate["id"] == "layout_freeze"]
    gate["requires"]["provisional"].append(rule)
    source = yaml.safe_dump(data, sort_keys=False).encode()
    return load_flow(source, cel=cast(FlowCel, host), rule_lists=shipped_rule_lists())


def _host_program(host: CelHost, load: FlowLoad, rule: str) -> Program:
    assert load.flow is not None, load.issues
    (requirement,) = [
        r for r in load.flow.requirements("layout_freeze", "provisional") if r.expression == rule
    ]
    assert isinstance(requirement.program, CheckedProgram)
    return host.program("flow.gate", requirement.program)


@pytest.mark.parametrize(
    "rule",
    [
        "!record.selection.current",
        "record.selection.current",
        "has(record.selection.current) || !record.selection.current",
        "!has(record.selection.current) ? !record.selection.current : false",
        "has(record.selection.decision) && !record.selection.current",
    ],
)
def test_the_loader_refuses_an_unguarded_read_of_the_selection_currency_fact(rule: str) -> None:
    """On the CEL host, a typed read of the absent fact gives false, so `!record.selection.current` would pass.
    The presence lint refuses each read no has() of its own path guards, and the load stops (spec 002, FR-031)."""
    load = _host_load(CelHost(_HOST_SCOPES), rule)

    assert load.flow is None
    assert [issue.code for issue in load.issues] == ["cel.presence.unguarded"]
    assert load.issues[0].pointer.startswith("/gates/")
    assert load.issues[0].pointer.endswith("/requires/provisional/3")


def test_the_loader_refuses_a_field_read_on_a_dynamic_receiver() -> None:
    """A field read on `dyn(...)` can't be told optional from required, so the lint refuses it and the load stops
    (spec 002, FR-031)."""
    load = _host_load(CelHost(_HOST_SCOPES), "dyn(record.selection).decision.present == true")

    assert load.flow is None
    assert [issue.code for issue in load.issues] == [
        "cel.presence.dynamic_receiver"
    ] * 2  # `.decision`, `.present`


@pytest.mark.parametrize(
    ("rule", "holds"),
    [
        (_CURRENT, (False, False, True)),
        ("has(record.selection.current) && !record.selection.current", (False, True, False)),
    ],
)
def test_a_guarded_read_of_the_selection_currency_fact_loads_and_evaluates_on_the_cel_host(
    lamp_arm: Path, flow: LoadedFlow, rule: str, holds: tuple[bool, bool, bool]
) -> None:
    """A rule whose read has() guards loads on the CEL host, and evaluates on a valid gate activation the builder
    gives with the fact absent, false and true. The `&&` guard gives false on an absent fact, never true, so a
    negated read fails closed."""
    host = CelHost(_HOST_SCOPES)
    program = _host_program(host, _host_load(host, rule), rule)
    readers = (NoLateFacts(), _SelectionCurrency(False), _SelectionCurrency(True))

    for reader, expected in zip(readers, holds, strict=True):
        gate = _valid("GateActivation", gate_activation(_context(lamp_arm, flow, reader), "layout_freeze"))
        assert host.eval(program, gate) == Evaluation(expected, None), reader


@pytest.mark.parametrize(
    ("reader", "holds"),
    [(NoLateFacts(), False), (_SelectionCurrency(False), False), (_SelectionCurrency(True), True)],
)
def test_an_absent_selection_currency_fact_fails_each_rule_that_reads_it(
    lamp_arm: Path, flow: LoadedFlow, reader: FactReader, holds: bool
) -> None:
    """The fact is read through FactReader.selection_current(). Absent, it is left out of the gate and edge
    activations, so a rule that reads it fails closed on both; only a producer's true passes it. Both run through
    the CEL host: the gate requirement as the loader checked it into the shipped flow, on the builder's gate
    activation, whose absent optional variables (version, answer and the rest) the host leaves unbound."""
    context = _context(lamp_arm, flow, reader)
    gate = _valid("GateActivation", gate_activation(context, "layout_freeze"))
    edge = _valid(
        "EdgeActivation", edge_activation(context.record, reader, context.profile, frozen=context.frozen)
    )
    host = CelHost(_HOST_SCOPES)
    gate_program = _host_program(host, _host_load(host, _CURRENT), _CURRENT)
    edge_rule = host.check(ScopeSlot.edge_guard, _CURRENT)
    assert edge_rule.issues == ()
    assert edge_rule.program is not None

    expected: dict[str, object] = {"decision": {"present": False}}
    if reader.selection_current() is not None:
        expected["current"] = holds
    assert gate["record"]["selection"] == edge["record"]["selection"] == expected  # type: ignore[index]
    assert "version" not in gate
    assert host.eval(gate_program, gate) == Evaluation(holds, None)
    assert host.eval(host.program("flow.edge", edge_rule.program), edge) == Evaluation(holds, None)


# --- versions from spec 003's sealed-version reader (003 FR-016) --------------------------------------------------

SEALED_V1 = ".benchhand/sealed/versions/v1"


def _models(root: Path) -> list[str]:
    return sorted(path.parent.name for path in (root / "design/parts").glob("*/model.py"))


def test_versions_from_sealed_reader(lamp_arm: Path, shipped_flow: LoadedFlow) -> None:
    """A version published only under `.benchhand/sealed/versions/` is read through spec 003's reader, with its
    manifest digest and its parts, and its passing full check credits the provisional gate; a build staged with the
    same passing result and never sealed is no version, so nothing on it is credited."""
    staged = lamp_arm.parent / "staged"
    shutil.copytree(lamp_arm, staged)

    sha = build(lamp_arm, carried=("full",))
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _decide(lamp_arm, 11, "parts", "provisional")
    assert not (lamp_arm / "hw").exists()
    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1")

    assert sealed is not None and sealed.full_check is not None
    assert (sealed.version.label, sealed.version.manifest_sha256) == ("v1", sha)
    assert sealed.full_check.status is Outcome.pass_
    assert sealed.parts is not None
    assert [(part.pn, part.outputs) for part in sealed.parts] == [(pn, []) for pn in _models(lamp_arm)]
    assert _gates(lamp_arm, shipped_flow, _Synthetic(), "v1")["parts"].state == "full_passed"

    folders = stage_results(staged, {"full": json.dumps(_packet(_record(staged), "pass")).encode()})
    _decide(staged, 11, "parts", "provisional")
    assert list(folders) == ["full"]
    assert not (staged / SEALED_V1).exists()

    for legacy_record in (False, True):
        assert read_sealed_version(staged, _record(staged), "v1", legacy_record=legacy_record) is None
    assert _gates(staged, shipped_flow, _Synthetic(), "v1")["parts"].state == "provisional"


def test_a_collided_label_from_the_sealed_reader_credits_nothing(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    """The evidence read alone would credit v1's passing full check; spec 003's reader finds a second seal of v1,
    a claim that names an earlier manifest, so the version reads unsealed and every bundle stale: its full check
    credits nothing and the provisional gate on it is void."""
    build(lamp_arm, carried=("full",))
    write_label_claim(ProjectLayout(lamp_arm.resolve()), "v1")
    (lamp_arm / SEALED_V1 / "record/notes.txt").write_text("resealed\n", encoding="utf-8")
    sha = build(lamp_arm, carried=("full",))
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _decide(lamp_arm, 11, "parts", "provisional")
    collisions = check_label_collisions(ProjectLayout(lamp_arm.resolve()))
    assert [(found.code, found.subject) for found in collisions] == [("version.label_collision", "v1")]

    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1")

    assert sealed is not None
    assert sealed.version.manifest_sha256 is None
    assert sealed.stale == frozenset(BundleKind)
    assert (sealed.full_check, sealed.parts) == (None, None)
    # A stale full check forms a pending VOID of the provisional gate (ADR-0026, amendment of 2026-12-16).
    assert _gates(lamp_arm, shipped_flow, _Synthetic(), "v1")["parts"].state == "void"


def _no_build_digest(root: Path) -> None:
    """Seal v1 with a manifest that names no build digest: the snapshot and the evidence digest still form, but spec
    003's reader refuses the manifest as no sealed version's (`version.file_changed`)."""
    build(root)
    folder = root / SEALED_V1
    published = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    seal(folder, **{key: value for key, value in published.items() if key not in ("files", "build_digest")})


@pytest.mark.parametrize(
    ("make", "code"),
    [
        pytest.param(_collide, "version.label_collision", id="a-collided-label"),
        pytest.param(_no_build_digest, "version.file_changed", id="a-manifest-the-reader-refuses"),
    ],
)
def test_an_approval_on_a_version_the_sealed_reader_refuses_writes_no_decision_and_leaves_the_stage(
    lamp_arm: Path, intent_flow: LoadedFlow, make: Callable[[Path], None], code: str
) -> None:
    """The intent gate needs no sealed-version fact, but its approval binds only a version spec 003's sealed-version
    reader accepts: on one it refuses, the approval is refused with the reader's own finding, no decision is written
    and the stage stays at intent."""
    _at(lamp_arm, "intent")
    make(lamp_arm)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    _refused_with(result, stage="intent")
    assert result.reason is not None and result.reason.startswith(f"{code}: ")
    assert [(found.code, found.subject) for found in result.findings] == [(code, "v1")]
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "intent"
    assert not list((lamp_arm / "design/decisions").glob("DR-011-*"))


def test_a_passing_full_packet_is_not_full_passed_while_the_full_step_fails(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    _passing_full_check(lamp_arm, "parts")

    # The default reader gives neither light review, so parts' full step doesn't hold.
    assert _gates(lamp_arm, shipped_flow, None, "v1")["parts"].state == "provisional"
    assert _gates(lamp_arm, shipped_flow, _Synthetic(), "v1")["parts"].state == "full_passed"
