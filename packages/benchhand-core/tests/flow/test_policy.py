# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The policy service (spec 001, FR-025 to FR-031, FR-033, FR-063, FR-074; research R3, R11).

Each case reads a real project, the reference lamp-arm record migrated to the current record version, with the
prototype's legacy flow or the hybrid profile, through the write boundary and the record store's decision writer.
"""

from __future__ import annotations

import contextlib
import datetime
import errno
import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import Finding, schema_at
from benchhand_contracts.models.record.policy_schema import Mode, Rigor
from benchhand_core.flow import boundary as boundary_module
from benchhand_core.flow import policy as policy_module
from benchhand_core.flow.boundary import WriteBoundary, WriteSession
from benchhand_core.flow.cel import ScopeSlot
from benchhand_core.flow.decisions import RecordStoreDecisionWriter
from benchhand_core.flow.findings import (
    CONFLICT,
    KEY_GATE_AUTO,
    LIMIT_EXCEEDED,
    OUTSIDE_ROOT,
    OVERRIDE_UNDECLARED_GATE,
    POLICY_UNDECLARED_GATE,
    POLICY_UNREADABLE,
    RELAXATION_UNCITED,
    TOO_MANY_ISSUES,
)
from benchhand_core.flow.limits import FlowLimits
from benchhand_core.flow.policy import (
    KEY_GATES,
    POLICY,
    DefaultChange,
    EffectivePolicy,
    GateModeChange,
    PolicyChange,
    PolicyChangeOutcome,
    PolicyLoad,
    PolicyService,
    RigorChange,
    Source,
    check_rigor,
)
from benchhand_core.gateflow.definition import Flow
from benchhand_core.record import documents, store
from benchhand_core.record.errors import WorkLimit
from benchhand_core.record.formats import MAX_TEXT_BYTES, MAX_YAML_DEPTH, render_yaml, split_front_matter
from benchhand_core.storage import lock as lock_module
from process_support import expect_line
from record_support import convert
from store_support import patch_store

from flow.legacy_loader import load_flow

from .conftest import LAMP_ARM_HW, SyntaxOnlyCel, flow_source, verified_bundles

TODAY = datetime.date(2026, 12, 4)
YAML_LIMIT = 1_048_576  # record.yaml_max_bytes by default
COMMITMENT_GATES = ("brief", "layout_freeze", "design_freeze", "release")
LEGACY_GATES = (
    "intent",
    "variant",
    "design_freeze",
    "release",
    "layout_freeze",
    "parts",
    "detail",
    "analysis",
)
AGENT_OWNED = ("intent", "variant", "parts", "detail", "analysis")


def _flow(folder: Path) -> Flow:
    load = load_flow(flow_source(folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(folder))
    assert load.flow is not None, load.issues
    return load.flow.flow


@pytest.fixture
def legacy(flow_folder: Path) -> Flow:
    return _flow(flow_folder)


@pytest.fixture
def hybrid(hybrid_folder: Path) -> Flow:
    return _flow(hybrid_folder)


def _service(root: Path, flow: Flow, **options: object) -> PolicyService:
    return PolicyService(WriteBoundary(root, RecordStoreDecisionWriter()), flow, **options)  # type: ignore[arg-type]


def _write_policy(root: Path, policy: object) -> None:
    text = policy if isinstance(policy, str) else yaml.safe_dump(policy, sort_keys=False)
    (root / POLICY).write_text(text, encoding="utf-8")


def _loaded(root: Path, flow: Flow, **options: object) -> EffectivePolicy:
    load = _service(root, flow, **options).load()
    assert load.policy is not None, load.findings
    assert load.findings == ()
    return load.policy


def _refused(load: PolicyLoad) -> list[Finding]:
    assert load.policy is None
    assert load.findings
    return list(load.findings)


def _tree(root: Path) -> dict[str, bytes]:
    """Every file of the project but the project lock, which taking the lock creates empty and which names no
    owner."""
    lock = root / ".benchhand" / "lock"
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and path != lock
    }


def _decision_files(root: Path) -> list[str]:
    return sorted(path.name for path in (root / "design" / "decisions").glob("DR-*-policy-change.md"))


# --- no policy file (FR-025, FR-033) -------------------------------------------------------------------------


def test_without_a_policy_file_every_gate_asks_and_the_rigor_is_standard(
    lamp_arm: Path, legacy: Flow
) -> None:
    assert not (lamp_arm / POLICY).exists()

    policy = _loaded(lamp_arm, legacy)

    assert tuple(policy.gates) == LEGACY_GATES
    for gate in LEGACY_GATES:
        mode = policy.mode(gate)
        assert (mode.mode, mode.source, mode.decision, mode.asks_user) == (
            Mode.ask,
            Source.no_policy,
            None,
            True,
        )
    assert (policy.default, policy.decision, policy.rigor) == (Mode.ask, None, Rigor.standard)


def test_without_a_policy_file_an_agent_owned_step_delegates_and_a_commitment_asks(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """FR-025 as amended: under the hybrid profile a human step asks as its asks_user says (FR-074)."""
    policy = _loaded(lamp_arm, hybrid)

    assert {gate: mode.source for gate, mode in policy.gates.items()} == dict.fromkeys(
        policy.gates, Source.no_policy
    )
    assert {gate for gate, mode in policy.gates.items() if not mode.asks_user} == set(AGENT_OWNED)
    assert {gate for gate, mode in policy.gates.items() if mode.asks_user} == set(COMMITMENT_GATES)
    assert all(mode.mode is Mode.ask for mode in policy.gates.values())


def test_a_migrated_project_without_a_policy_asks_at_every_gate(tmp_path: Path, legacy: Flow) -> None:
    """FR-033's regression case: record migrate's rules write no policy, even for the prototype's key-gates
    profile."""
    prototype = tmp_path / "prototype" / "hw"
    shutil.copytree(LAMP_ARM_HW, prototype)
    product = prototype / "product.yaml"
    product.write_text(product.read_text().replace('human_approval: "all"', 'human_approval: "key"', 1))
    root = tmp_path / "migrated"
    convert(prototype, root)
    assert not (root / "design" / "policy.yaml").exists()

    policy = _loaded(root, legacy)

    assert all((mode.mode, mode.source) == (Mode.ask, Source.no_policy) for mode in policy.gates.values())
    assert policy.rigor is Rigor.standard


# --- refusals at load (FR-026, FR-027, the spec's edge case) -------------------------------------------------


@pytest.mark.parametrize(
    ("policy", "pointer"),
    [
        ({"policy_version": 1, "gates": {"parts": {"mode": "chat"}}}, "/gates/parts"),
        ({"policy_version": 1, "gates": {"parts": {"mode": "auto"}}}, "/gates/parts"),
        ({"policy_version": 1, "default": "chat"}, ""),
        ({"policy_version": 1, "default": "auto"}, ""),
    ],
)
def test_a_relaxation_without_its_decision_is_refused_at_load(
    lamp_arm: Path, legacy: Flow, policy: dict[str, object], pointer: str
) -> None:
    _write_policy(lamp_arm, policy)

    findings = _refused(_service(lamp_arm, legacy).load())

    assert {(finding.path, finding.pointer or "") for finding in findings} == {(POLICY, pointer)}


@pytest.mark.parametrize("gate", COMMITMENT_GATES)
def test_auto_on_a_commitment_gate_is_refused_at_load(lamp_arm: Path, hybrid: Flow, gate: str) -> None:
    """record/policy 2.0.0 refuses it; the same entry on another gate loads. The finding's pointer names the
    gate."""
    entry = {"mode": "auto", "decision": "DR-001"}
    _write_policy(lamp_arm, {"policy_version": 1, "gates": {"parts": entry}})
    assert _loaded(lamp_arm, hybrid).mode("parts").mode is Mode.auto
    _write_policy(lamp_arm, {"policy_version": 1, "gates": {gate: entry}})

    findings = _refused(_service(lamp_arm, hybrid).load())

    assert {(finding.path, finding.pointer) for finding in findings} == {(POLICY, f"/gates/{gate}/mode")}


def test_a_policy_naming_a_gate_the_flow_does_not_declare_is_refused_at_load(
    lamp_arm: Path, legacy: Flow
) -> None:
    _write_policy(
        lamp_arm, {"policy_version": 1, "gates": {"brief": {"mode": "ask"}, "parts": {"mode": "ask"}}}
    )

    [finding] = _refused(_service(lamp_arm, legacy).load())

    assert (finding.code, finding.path, finding.pointer, finding.subject) == (
        POLICY_UNDECLARED_GATE,
        POLICY,
        "/gates",
        "brief",
    )
    assert "brief" not in finding.message


def test_a_policy_file_over_the_fixed_text_read_cap_gives_one_limit_finding(
    lamp_arm: Path, legacy: Flow
) -> None:
    """FR-063: the flow's byte bound is the record store's fixed text-read cap, and on those equal bounds an
    oversized policy reports the flow's, at load and at a change."""
    _write_policy(lamp_arm, "policy_version: 1\n" + "#" * MAX_TEXT_BYTES + "\n")
    service = _service(lamp_arm, legacy)

    [finding] = _refused(service.load())
    outcome = service.set(RigorChange(Rigor.regulated, "Regulated."), today=TODAY)

    assert (finding.code, finding.path) == (LIMIT_EXCEEDED, POLICY)
    assert f"{MAX_TEXT_BYTES} bytes" in finding.message
    assert [found.code for found in outcome.findings] == [LIMIT_EXCEEDED]


def test_a_policy_file_past_the_record_yaml_limit_and_under_the_text_cap_gives_record_too_large(
    lamp_arm: Path, legacy: Flow
) -> None:
    """A policy file is a record YAML file, so `record.yaml_max_bytes` bounds its read (bead bhn-kbhak)."""
    head = "policy_version: 1\n"
    _write_policy(lamp_arm, head + "#" + "x" * (YAML_LIMIT - len(head) - 1) + "\n")
    assert (lamp_arm / POLICY).stat().st_size == YAML_LIMIT + 1

    [finding] = _refused(_service(lamp_arm, legacy).load())

    assert (finding.code, finding.path, finding.subject) == (
        "record.too_large",
        POLICY,
        "record.yaml_max_bytes",
    )


def test_a_policy_file_between_the_two_bounds_is_refused_before_it_is_read(
    lamp_arm: Path, legacy: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 3 MiB policy file is past `record.yaml_max_bytes` and under the text-read cap: its size is checked
    against both before a byte of it is read, so the read never takes it whole (bead bhn-kbhak)."""
    _write_policy(lamp_arm, "policy_version: 1\n" + "#" * (3 * YAML_LIMIT) + "\n")
    read_sizes: list[int] = []
    real_read = os.read

    def read(fd: int, size: int) -> bytes:
        data = real_read(fd, size)
        read_sizes.append(len(data))
        return data

    monkeypatch.setattr(os, "read", read)

    [finding] = _refused(_service(lamp_arm, legacy).load())

    assert (finding.code, finding.path) == ("record.too_large", POLICY)
    assert max(read_sizes, default=0) < YAML_LIMIT


def test_a_policy_file_deeper_than_the_fixed_yaml_depth_gives_one_limit_finding(
    lamp_arm: Path, legacy: Flow
) -> None:
    nested = "[" * MAX_YAML_DEPTH + "ask" + "]" * MAX_YAML_DEPTH
    _write_policy(lamp_arm, f"policy_version: 1\ngates:\n  parts:\n    mode: {nested}\n")

    [finding] = _refused(_service(lamp_arm, legacy).load())

    assert (finding.code, finding.path) == (LIMIT_EXCEEDED, POLICY)
    assert f"{MAX_YAML_DEPTH} levels" in finding.message


def test_a_policy_file_that_is_a_link_is_refused_through_the_boundary(
    lamp_arm: Path, legacy: Flow, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_text("policy_version: 1\n")
    (lamp_arm / POLICY).symlink_to(outside)

    [finding] = _refused(_service(lamp_arm, legacy).load())

    assert finding.code == OUTSIDE_ROOT


# --- the effective modes (FR-025, FR-027, FR-074) -----------------------------------------------------------


def test_default_auto_leaves_the_commitment_gates_at_ask_and_relaxes_every_other(
    lamp_arm: Path, legacy: Flow
) -> None:
    _write_policy(lamp_arm, {"policy_version": 1, "default": "auto", "decision": "DR-005"})

    policy = _loaded(lamp_arm, legacy)

    for gate in ("design_freeze", "release", "layout_freeze"):
        mode = policy.mode(gate)
        assert (mode.mode, mode.source, mode.decision) == (Mode.ask, Source.key_gate, None)
    for gate in ("intent", "variant", "parts", "detail", "analysis"):
        mode = policy.mode(gate)
        assert (mode.mode, mode.source, mode.decision) == (Mode.auto, Source.default, "DR-005")


def test_default_chat_applies_to_a_commitment_gate(lamp_arm: Path, legacy: Flow) -> None:
    """Only auto is kept off a commitment gate: chat still asks the user, in the conversation."""
    _write_policy(lamp_arm, {"policy_version": 1, "default": "chat", "decision": "DR-005"})

    mode = _loaded(lamp_arm, legacy).mode("design_freeze")

    assert (mode.mode, mode.source, mode.decision) == (Mode.chat, Source.default, "DR-005")


def test_a_legacy_key_gates_policy_keeps_intent_and_variant_at_ask_and_relaxes_only_the_middle_gates(
    lamp_arm: Path, legacy: Flow
) -> None:
    """FR-032's legacy key-gates policy is `default: auto` with explicit `ask` entries for `intent` and `variant`;
    bare `default: auto`, above, relaxes those two as well."""
    _write_policy(
        lamp_arm,
        {
            "policy_version": 1,
            "default": "auto",
            "decision": "DR-005",
            "gates": {"intent": {"mode": "ask"}, "variant": {"mode": "ask"}},
        },
    )

    policy = _loaded(lamp_arm, legacy)

    asking = {gate: policy.mode(gate).source for gate in policy.gates if policy.needs_approval(gate)}
    assert asking == {
        "intent": Source.gate,
        "variant": Source.gate,
        "layout_freeze": Source.key_gate,
        "design_freeze": Source.key_gate,
        "release": Source.key_gate,
    }
    for gate in ("parts", "detail", "analysis"):
        mode = policy.mode(gate)
        assert (mode.mode, mode.source, mode.decision) == (Mode.auto, Source.default, "DR-005")


def test_a_gate_entry_sets_its_own_mode_and_cites_its_own_decision(lamp_arm: Path, legacy: Flow) -> None:
    _write_policy(
        lamp_arm,
        {
            "policy_version": 1,
            "default": "auto",
            "decision": "DR-005",
            "gates": {"layout_freeze": {"mode": "chat", "decision": "DR-004"}, "parts": {"mode": "ask"}},
            "rigor": "regulated",
        },
    )

    policy = _loaded(lamp_arm, legacy)

    assert (policy.mode("layout_freeze").mode, policy.mode("layout_freeze").source) == (
        Mode.chat,
        Source.gate,
    )
    assert policy.mode("layout_freeze").decision == "DR-004"
    assert (policy.mode("parts").mode, policy.mode("parts").source, policy.mode("parts").decision) == (
        Mode.ask,
        Source.gate,
        None,
    )
    assert policy.rigor is Rigor.regulated


def test_a_gate_entry_makes_an_agent_owned_step_ask_and_the_default_does_not(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """FR-074: a policy may make an agent-owned step ask, with no citation; the default leaves it delegated."""
    _write_policy(lamp_arm, {"policy_version": 1, "default": "ask", "gates": {"detail": {"mode": "ask"}}})

    policy = _loaded(lamp_arm, hybrid)

    assert (policy.mode("detail").asks_user, policy.mode("detail").source) == (True, Source.gate)
    assert (policy.mode("parts").asks_user, policy.mode("parts").source) == (False, Source.default)
    assert policy.mode("brief").asks_user


def test_a_gate_requirement_reads_the_gates_mode(lamp_arm: Path, legacy: Flow) -> None:
    """FR-029: the policy facts a requirement sees are the gate's effective mode and the rigor."""
    _write_policy(lamp_arm, {"policy_version": 1, "default": "auto", "decision": "DR-005"})
    policy = _loaded(lamp_arm, legacy)
    cel = SyntaxOnlyCel()
    program = cel.check(
        ScopeSlot.gate_requirement, 'policy.mode == "auto" && policy.rigor == "standard"'
    ).program

    def holds(gate: str) -> object:
        return cel.eval(program, {"policy": policy.facts(gate).model_dump(mode="json")})

    assert holds("parts") is True
    assert holds("release") is False


# --- the test-only override (FR-028, R11) --------------------------------------------------------------------


def test_the_override_sets_a_gates_mode_over_the_policy(lamp_arm: Path, hybrid: Flow) -> None:
    _write_policy(lamp_arm, {"policy_version": 1, "gates": {"parts": {"mode": "ask"}}})

    policy = _loaded(lamp_arm, hybrid, mode_override={"parts": Mode.auto, "release": Mode.chat})

    assert (policy.mode("parts").mode, policy.mode("parts").source) == (Mode.auto, Source.override)
    assert (policy.mode("release").mode, policy.mode("release").source) == (Mode.chat, Source.override)
    assert policy.mode("detail").source is Source.default


@pytest.mark.parametrize("gate", COMMITMENT_GATES)
def test_the_override_refuses_auto_on_a_commitment_gate(lamp_arm: Path, hybrid: Flow, gate: str) -> None:
    [finding] = _refused(_service(lamp_arm, hybrid, mode_override={gate: Mode.auto}).load())

    assert (finding.code, finding.subject) == (KEY_GATE_AUTO, gate)


def test_the_override_refuses_a_gate_the_flow_does_not_declare(lamp_arm: Path, legacy: Flow) -> None:
    [finding] = _refused(_service(lamp_arm, legacy, mode_override={"brief": Mode.ask}).load())

    assert (finding.code, finding.subject) == (OVERRIDE_UNDECLARED_GATE, "brief")


def test_the_key_gates_are_the_four_commitment_gates() -> None:
    assert frozenset(COMMITMENT_GATES) == KEY_GATES


def test_no_policy_field_sets_a_mode_for_tests(lamp_arm: Path, legacy: Flow) -> None:
    """The contract's fields are the five it has always had, and any other field is refused at load."""
    contract = schema_at("https://benchhand.dev/contracts/record/policy.schema.json")
    assert set(contract["properties"]) == {"policy_version", "default", "decision", "gates", "rigor"}
    _write_policy(lamp_arm, {"policy_version": 1, "mode_override": {"release": "auto"}})

    _refused(_service(lamp_arm, legacy).load())


# --- changes (FR-030) ----------------------------------------------------------------------------------------


def test_each_change_writes_one_decision_record_that_holds_it(lamp_arm: Path, legacy: Flow) -> None:
    service = _service(lamp_arm, legacy)
    changes: list[PolicyChange] = [
        GateModeChange("parts", Mode.auto, "Let parts close on a passing check.", decision="DR-005"),
        DefaultChange(Mode.chat, "Ask me in the chat.\nUnless it's a freeze.", decision="DR-004"),
        RigorChange(Rigor.regulated, "We ship to a regulated market."),
    ]
    written = []
    for change in changes:
        before = _decision_files(lamp_arm)
        outcome = service.set(change, today=TODAY)
        assert outcome.findings == ()
        assert outcome.decision_id is not None
        [new] = sorted(set(_decision_files(lamp_arm)) - set(before))
        assert new.startswith(f"{outcome.decision_id}-")
        written.append((lamp_arm / "design" / "decisions" / new).read_text())
        assert outcome.policy == service.load().policy

    titles = [split_front_matter(text)[0]["title"] for text in written]
    assert titles == [
        "The gate policy sets parts to auto",
        "The gate policy sets the default mode to chat",
        "The gate policy sets the rigor to regulated",
    ]
    assert "> Ask me in the chat.\n> Unless it's a freeze." in written[1]
    assert "DR-004" in written[1]
    policy = _loaded(lamp_arm, legacy)
    assert (policy.mode("parts").mode, policy.mode("parts").decision) == (Mode.auto, "DR-005")
    assert (policy.mode("detail").mode, policy.mode("detail").decision) == (Mode.chat, "DR-004")
    assert policy.rigor is Rigor.regulated


def test_a_change_keeps_every_other_field_of_the_policy(lamp_arm: Path, legacy: Flow) -> None:
    _write_policy(
        lamp_arm, {"policy_version": 1, "gates": {"detail": {"mode": "chat", "decision": "DR-002"}}}
    )

    outcome = _service(lamp_arm, legacy).set(DefaultChange(Mode.ask, "Ask again."), today=TODAY)

    assert outcome.decision_id is not None
    assert yaml.safe_load((lamp_arm / POLICY).read_text()) == {
        "policy_version": 1,
        "gates": {"detail": {"mode": "chat", "decision": "DR-002"}},
        "default": "ask",
    }


@pytest.mark.parametrize(
    ("change", "code", "subject"),
    [
        (
            GateModeChange("release", Mode.auto, "Release on its own.", decision="DR-005"),
            KEY_GATE_AUTO,
            "release",
        ),
        (GateModeChange("parts", Mode.chat, "Chat about parts."), RELAXATION_UNCITED, "parts"),
        (DefaultChange(Mode.auto, "Close everything."), RELAXATION_UNCITED, None),
        (GateModeChange("brief", Mode.ask, "Ask at the brief."), POLICY_UNDECLARED_GATE, "brief"),
    ],
)
def test_a_change_the_load_would_refuse_writes_nothing(
    lamp_arm: Path, legacy: Flow, change: PolicyChange, code: str, subject: str | None
) -> None:
    before = _tree(lamp_arm)

    outcome = _service(lamp_arm, legacy).set(change, today=TODAY)

    [finding] = outcome.findings
    assert (finding.code, finding.subject, outcome.decision_id, outcome.policy) == (code, subject, None, None)
    assert _tree(lamp_arm) == before


def test_a_change_to_a_refused_policy_file_writes_nothing(lamp_arm: Path, legacy: Flow) -> None:
    _write_policy(lamp_arm, {"policy_version": 1, "gates": {"parts": {"mode": "chat"}}})
    before = _tree(lamp_arm)

    outcome = _service(lamp_arm, legacy).set(RigorChange(Rigor.regulated, "Regulated."), today=TODAY)

    assert outcome.decision_id is None
    assert outcome.findings
    assert _tree(lamp_arm) == before


# --- rigor (FR-031) ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Result:
    value: tuple[str, ...] | None
    unknown: Finding | None = None


def _gives(*messages: str, runs: list[str] | None = None, name: str = "") -> Callable[[], _Result]:
    def evaluate() -> _Result:
        if runs is not None:
            runs.append(name)
        return _Result(messages)

    return evaluate


def _policy(rigor: Rigor) -> EffectivePolicy:
    return EffectivePolicy({}, Mode.ask, None, rigor)


def test_under_standard_no_rigor_list_runs_and_rigor_holds() -> None:
    runs: list[str] = []

    result = check_rigor(_policy(Rigor.standard), _gives("a message", runs=runs, name="flow"))

    assert (result.applies, result.held, result.messages, runs) == (False, True, (), [])


def test_under_regulated_rigor_is_the_union_of_every_lists_messages_once_each_in_first_given_order() -> None:
    runs: list[str] = []
    contributed = {
        "b-provider": _gives("m2", "m1", runs=runs, name="b"),
        "a-provider": _gives("m1", "m3", runs=runs, name="a"),
    }

    result = check_rigor(
        _policy(Rigor.regulated), _gives("m3", "m4", "m1", runs=runs, name="flow"), contributed
    )

    assert runs == ["a", "b", "flow"]
    assert result.messages == ("m1", "m3", "m2", "m4")
    assert (result.applies, result.held) == (True, False)


def test_under_regulated_rigor_holds_only_when_the_union_is_empty() -> None:
    assert check_rigor(_policy(Rigor.regulated), _gives(), {"a": _gives()}).held
    assert not check_rigor(_policy(Rigor.regulated), _gives(), {"a": _gives("m1")}).held


def test_a_rigor_list_that_fails_to_evaluate_never_holds() -> None:
    unknown = Finding.model_validate(
        {"code": "cel.eval.unknown", "severity": "error", "path": "flow/rigor.celpolicy", "message": "failed"}
    )

    result = check_rigor(_policy(Rigor.regulated), lambda: _Result(None, unknown))

    assert result.messages == ()
    assert result.unknown is not None
    assert not result.held


# --- round 1: the hybrid default, the session snapshot, read failures and the issue cap -----------------------


def test_default_auto_leaves_all_four_commitment_gates_at_ask_under_the_hybrid_profile(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _write_policy(lamp_arm, {"policy_version": 1, "default": "auto", "decision": "DR-005"})

    policy = _loaded(lamp_arm, hybrid)

    for gate in COMMITMENT_GATES:
        mode = policy.mode(gate)
        assert (mode.mode, mode.source, mode.decision, mode.asks_user) == (
            Mode.ask,
            Source.key_gate,
            None,
            True,
        )
    for gate in AGENT_OWNED:
        mode = policy.mode(gate)
        assert (mode.mode, mode.source, mode.asks_user) == (Mode.auto, Source.default, False)


def test_a_save_after_the_session_read_never_persists_a_mode_that_no_decision_records(
    lamp_arm: Path, legacy: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editor saves the policy after the write session read it, and reverts the save before the publish's
    check. The change is made on the bytes the session read, so the save plays no part in it."""
    _write_policy(lamp_arm, {"policy_version": 1})
    original = (lamp_arm / POLICY).read_bytes()
    transient = yaml.safe_dump(
        {"policy_version": 1, "gates": {"parts": {"mode": "auto", "decision": "DR-009"}}}
    )
    real_write, real_commit = WriteBoundary.write, WriteSession.commit

    @contextlib.contextmanager
    def saving_after_the_read(
        self: WriteBoundary, paths: Iterable[str], **options: Any
    ) -> Iterator[WriteSession]:
        with real_write(self, paths, **options) as session:
            (lamp_arm / POLICY).write_text(transient, encoding="utf-8")
            yield session

    def reverted_before_the_publish(self: WriteSession, *args: object) -> object:
        (lamp_arm / POLICY).write_bytes(original)
        return real_commit(self, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(WriteBoundary, "write", saving_after_the_read)
    monkeypatch.setattr(WriteSession, "commit", reverted_before_the_publish)

    outcome = _service(lamp_arm, legacy).set(RigorChange(Rigor.regulated, "Regulated."), today=TODAY)
    monkeypatch.undo()

    if outcome.decision_id is None:  # a refusal is the other safe outcome
        assert [finding.code for finding in outcome.findings] == [CONFLICT]
        assert (lamp_arm / POLICY).read_bytes() == original
    else:
        assert yaml.safe_load((lamp_arm / POLICY).read_text()) == {"policy_version": 1, "rigor": "regulated"}
    assert _loaded(lamp_arm, legacy).mode("parts").mode is Mode.ask


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_a_policy_file_that_cannot_be_read_is_refused_never_read_as_absent(
    lamp_arm: Path, legacy: Flow
) -> None:
    _write_policy(lamp_arm, {"policy_version": 1, "default": "chat", "decision": "DR-005"})
    (lamp_arm / POLICY).chmod(0)
    try:
        load = _service(lamp_arm, legacy).load()
        outcome = _service(lamp_arm, legacy).set(RigorChange(Rigor.regulated, "Regulated."), today=TODAY)
    finally:
        (lamp_arm / POLICY).chmod(0o644)

    [finding] = _refused(load)
    assert (finding.code, finding.path, finding.pointer) == (POLICY_UNREADABLE, POLICY, None)
    assert finding.message == "the policy file can't be read (EACCES), so no policy is taken in its place"
    assert [found.code for found in outcome.findings] == [POLICY_UNREADABLE]
    assert outcome.decision_id is None


def test_one_load_reports_at_most_its_issue_bound_then_the_count_of_the_rest(
    lamp_arm: Path, legacy: Flow
) -> None:
    """FR-063: the cap covers every finding of the load, the policy's and the override's."""
    gates = {f"absent_{index}": {"mode": "ask"} for index in range(3)}
    _write_policy(lamp_arm, {"policy_version": 1, "gates": gates})
    override = {"brief": Mode.ask, "release": Mode.auto}

    findings = _refused(
        _service(lamp_arm, legacy, limits=FlowLimits(max_issues=2), mode_override=override).load()
    )

    assert [finding.code for finding in findings] == [
        POLICY_UNDECLARED_GATE,
        POLICY_UNDECLARED_GATE,
        TOO_MANY_ISSUES,
    ]
    assert findings[-1].message.startswith("3 more issues aren't reported")


def test_the_issue_bound_caps_the_contract_findings_too(lamp_arm: Path, legacy: Flow) -> None:
    gates = {gate: {"mode": "chat"} for gate in ("parts", "detail", "analysis", "intent")}
    _write_policy(lamp_arm, {"policy_version": 1, "gates": gates})

    findings = _refused(_service(lamp_arm, legacy, limits=FlowLimits(max_issues=2)).load())

    assert len(findings) == 3
    assert findings[-1].code == TOO_MANY_ISSUES


# --- round 2: read failures and a failed commit -------------------------------------------------------------


def _fail_transaction_write(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the commit's record transaction fail with EIO at its first write."""

    def failing(self: store.RecordTransaction, path: str, text: str) -> None:
        raise OSError(errno.EIO, "injected")

    monkeypatch.setattr(store.RecordTransaction, "write", failing)


def test_an_os_error_on_the_sessions_own_read_is_an_unreadable_refusal(
    lamp_arm: Path, legacy: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The policy reads fine until the write session holds the flock; its own read then fails."""
    _write_policy(lamp_arm, {"policy_version": 1})
    before = _tree(lamp_arm)
    in_session: list[bool] = []
    real_write = WriteBoundary.write

    @contextlib.contextmanager
    def marking(self: WriteBoundary, paths: Iterable[str], **options: Any) -> Iterator[WriteSession]:
        in_session.append(True)
        with real_write(self, paths, **options) as session:
            yield session

    def failing_in_session(read: Callable[..., bytes | None]) -> Callable[..., bytes | None]:
        def confined(root: object, path: str, **options: Any) -> bytes | None:
            if in_session and path == POLICY:
                raise PermissionError(13, "denied: /a/host/path/design/policy.yaml")
            return read(root, path, **options)

        return confined

    monkeypatch.setattr(WriteBoundary, "write", marking)
    monkeypatch.setattr(policy_module, "read_confined", failing_in_session(policy_module.read_confined))
    monkeypatch.setattr(boundary_module, "read_confined", failing_in_session(boundary_module.read_confined))

    outcome = _service(lamp_arm, legacy).set(RigorChange(Rigor.regulated, "Regulated."), today=TODAY)

    [finding] = outcome.findings
    assert (finding.code, finding.path) == (POLICY_UNREADABLE, POLICY)
    assert "EACCES" in finding.message
    assert "host" not in finding.message
    assert outcome.decision_id is None
    assert _tree(lamp_arm) == before


def test_a_failure_of_the_commits_own_write_is_not_masked_as_unreadable(
    lamp_arm: Path, legacy: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fail_transaction_write(monkeypatch)

    with pytest.raises(OSError):
        _service(lamp_arm, legacy).set(RigorChange(Rigor.regulated, "Regulated."), today=TODAY)


# --- round 3: a record bound below the flow's byte bound -----------------------------------------------------


def test_a_file_past_the_record_bound_alone_keeps_the_record_refusal(
    lamp_arm: Path, legacy: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch_store(monkeypatch, "MAX_DOCUMENT_BYTES", WorkLimit("record.text_bytes", 64, "bytes"))
    _write_policy(lamp_arm, "policy_version: 1\n" + "# padding\n" * 8)
    assert 64 < (lamp_arm / POLICY).stat().st_size <= 128
    service = _service(lamp_arm, legacy)

    [finding] = _refused(service.load())

    assert (finding.code, finding.path) == ("record.too_large", POLICY)


# --- round 4: a reader writes nothing, needs no write access, and takes no lock -------------------------------


def _paths_and_bytes(root: Path) -> dict[str, bytes | None]:
    """Every path below `root`, folders included, with each file's bytes: the fence counts here."""
    return {
        str(path.relative_to(root)): path.read_bytes() if path.is_file() else None
        for path in sorted(root.rglob("*"))
    }


def test_a_first_read_on_a_project_without_a_flow_folder_creates_nothing(
    lamp_arm: Path, legacy: Flow
) -> None:
    """FR-052: a read changes nothing, not even the flow's fence."""
    shutil.rmtree(lamp_arm / ".benchhand" / "flow", ignore_errors=True)
    _write_policy(lamp_arm, {"policy_version": 1, "rigor": "regulated"})
    before = _paths_and_bytes(lamp_arm)

    load = _service(lamp_arm, legacy).load()

    assert load.policy is not None, load.findings
    assert load.policy.rigor is Rigor.regulated
    assert _paths_and_bytes(lamp_arm) == before
    assert not (lamp_arm / ".benchhand" / "flow").exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens a file whatever its mode")
def test_a_read_works_on_a_read_only_machine_folder_and_lock(lamp_arm: Path, legacy: Flow) -> None:
    """FR-081: a reader takes no lock and needs no write access, so a read-only `.benchhand/` and lock file read."""
    service = _service(lamp_arm, legacy)
    assert service.set(RigorChange(Rigor.regulated, "Regulated."), today=TODAY).decision_id is not None
    folder = lamp_arm / ".benchhand"
    lock = folder / "lock"
    assert lock.is_file()
    lock.chmod(0o444)
    folder.chmod(0o555)
    try:
        before = _paths_and_bytes(lamp_arm)
        load = service.load()
        after = _paths_and_bytes(lamp_arm)
        modes = (stat.S_IMODE(lock.stat().st_mode), stat.S_IMODE(folder.stat().st_mode))
    finally:
        folder.chmod(0o755)
        lock.chmod(0o644)

    assert load.policy is not None, load.findings
    assert load.policy.rigor is Rigor.regulated
    assert after == before
    assert modes == (0o444, 0o555)


def _paused_load(
    service: PolicyService, monkeypatch: pytest.MonkeyPatch, write: Callable[[int], object], pauses: int
) -> tuple[PolicyLoad, list[str]]:
    """A load whose first `pauses` reads of the policy each stop once the bytes are read, while `write(n)` runs
    to completion for the n-th of them; then the load goes on. Its result, and every policy read it made."""
    real_read = policy_module.read_confined
    reads: list[str] = []
    writing: list[bool] = []

    def pausing_read(root: object, path: str, **options: Any) -> bytes | None:
        data = real_read(root, path, **options)  # type: ignore[arg-type]
        if path == POLICY and not writing:
            reads.append(path)
            if len(reads) <= pauses:
                writing.append(True)
                write(len(reads))
                writing.clear()
        return data

    monkeypatch.setattr(policy_module, "read_confined", pausing_read)
    load = service.load()
    monkeypatch.undo()
    return load, reads


def test_a_flow_write_between_the_readers_reads_is_read_again(
    lamp_arm: Path, legacy: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-061 with spec 005 FR-081: a whole flow write, one record transaction, lands after the load read the
    policy and before it samples the generation again: the load reads once more and gives the new policy."""
    _write_policy(lamp_arm, {"policy_version": 1})
    service = _service(lamp_arm, legacy)
    changes: list[PolicyChangeOutcome] = []

    load, reads = _paused_load(
        service,
        monkeypatch,
        lambda _: changes.append(service.set(RigorChange(Rigor.regulated, "Regulated."), today=TODAY)),
        pauses=1,
    )

    [change] = changes
    assert change.decision_id is not None
    assert reads == [POLICY, POLICY]
    assert load.policy is not None, load.findings
    assert load.policy.rigor is Rigor.regulated


def test_a_record_transaction_between_the_readers_reads_is_read_again(
    lamp_arm: Path, legacy: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spec 005 FR-081: a whole record transaction, a save of the policy, lands after the load read the policy and
    before it samples the generation again. The generation changed, so the load reads once more and gives the
    saved policy, never the bytes of before it."""
    _write_policy(lamp_arm, {"policy_version": 1})
    saved = render_yaml({"policy_version": 1, "rigor": "regulated"})
    service = _service(lamp_arm, legacy)

    load, reads = _paused_load(
        service,
        monkeypatch,
        lambda _: store.save_document_text(lamp_arm, documents.POLICY, saved),
        pauses=1,
    )

    assert reads == [POLICY, POLICY]
    assert load.policy is not None, load.findings
    assert load.policy.rigor is Rigor.regulated


def test_a_record_transaction_during_each_of_the_readers_passes_refuses_the_read(
    lamp_arm: Path, legacy: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spec 005 FR-081: a whole record transaction lands during both passes of a load. The load reads twice, no
    more, and refuses with record.read_inconsistent, the record's own finding, rather than give a policy of no one
    state."""
    _write_policy(lamp_arm, {"policy_version": 1})
    texts = [render_yaml({"policy_version": 1, "rigor": rigor}) for rigor in ("regulated", "standard")]
    service = _service(lamp_arm, legacy)

    load, reads = _paused_load(
        service,
        monkeypatch,
        lambda n: store.save_document_text(lamp_arm, documents.POLICY, texts[n - 1]),
        pauses=2,
    )

    assert reads == [POLICY, POLICY]
    assert load.policy is None
    assert [(finding.code, finding.path) for finding in load.findings] == [
        ("record.read_inconsistent", store.TXN_GENERATION)
    ]


def test_a_policy_change_where_the_state_folder_resolves_outside_the_project_gives_storage_path_refused(
    lamp_arm: Path, legacy: Flow, tmp_path: Path
) -> None:
    """PR #226 review r2, P1 (spec 003 FR-063): `.benchhand` is a link to a folder outside the project. The flow
    write's lock path resolves outside, so the call gives one storage.path_refused, writes nothing and creates
    nothing outside."""
    shutil.rmtree(lamp_arm / ".benchhand", ignore_errors=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (lamp_arm / ".benchhand").symlink_to(outside)
    before = _tree(lamp_arm)

    outcome = _service(lamp_arm, legacy).set(RigorChange(Rigor.regulated, "Regulated."), today=TODAY)

    assert outcome.decision_id is None
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        ("storage.path_refused", ".benchhand/lock")
    ]
    assert [finding.code for finding in outcome.records] == ["storage.path_refused"]
    assert list(outside.iterdir()) == []
    assert _tree(lamp_arm) == before


# --- PR #184 round 2: the record journal's recovery reaches the policy outcome ------------------------------

_KILLED_RECORD_WRITER = r"""
import os, sys
from pathlib import Path

from benchhand_core.record import store
from benchhand_core.record.store import commit

root, path, text = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
real = commit._write_target

def replaced_then_killed(root, at, data):
    real(root, at, data)
    if at == path:
        os._exit(9)  # killed after its first write: the journal stays, and no roll-back runs

commit._write_target = replaced_then_killed
with store.RecordTransaction(root) as transaction:
    transaction.write(path, text)
"""
"""A record writer that dies, without a roll-back, right after it replaces `path` by `text`."""


def test_a_policy_change_after_a_killed_record_writer_reports_the_record_recovery_beside_its_success(
    lamp_arm: Path, legacy: Flow
) -> None:
    """PR #184 review r2, P2 (spec 005 FR-081 with spec 001 FR-061): a record writer is killed after it replaced
    product.yaml, leaving its journal. A policy change then restores the journal in its write session and
    succeeds; its outcome carries the record recovery apart from its own result."""
    product = documents.PRODUCT.path
    earlier = (lamp_arm / product).read_bytes()
    command = [
        sys.executable,
        "-c",
        _KILLED_RECORD_WRITER,
        str(lamp_arm),
        product,
        earlier.decode() + "# lost\n",
    ]
    assert subprocess.run(command, check=False, timeout=60).returncode == 9
    assert (lamp_arm / store.TXN_JOURNAL).is_file()

    outcome = _service(lamp_arm, legacy).set(RigorChange(Rigor.regulated, "Regulated."), today=TODAY)

    assert outcome.decision_id is not None and outcome.findings == ()
    assert [(finding.code, finding.path) for finding in outcome.records] == [
        ("record.transaction_recovered", store.TXN_JOURNAL)
    ]
    assert (lamp_arm / product).read_bytes() == earlier
    assert not (lamp_arm / store.TXN_JOURNAL).exists()


# --- PR #184 round 3: a journal refusal is the policy change's one result -----------------------------------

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


def test_a_policy_change_that_meets_a_live_record_writer_gives_storage_busy_before_it_reads_or_judges(
    lamp_arm: Path, legacy: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #184 review r3, medium (spec 001 FR-061): the project's decision ids are exhausted, and a child holds a
    record transaction of assembly.yaml mid-way, with the project lock. A policy change waits out the lock's
    bound, here shortened, and gives exactly one storage.busy, not decision.ids_exhausted: its write session's lock
    refuses first, and no journal settle, policy read, snapshot read or check of the change runs. Every file is
    byte-identical."""
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)
    source = store.read_decision(
        lamp_arm, next(iter(sorted((lamp_arm / documents.DECISIONS_DIR).iterdir()))).name
    )
    last = replace(source, slug="last", front=source.front.model_copy(update={"id": "DR-999"}))
    path, text = store.render_new_decision(last)
    (lamp_arm / path).write_text(text, encoding="utf-8")
    ran: list[str] = []
    policy_bytes = policy_module._policy_bytes

    def counted(*args: Any) -> Any:
        ran.append("policy read")
        return policy_bytes(*args)

    monkeypatch.setattr(policy_module, "_policy_bytes", counted)
    for module, name in (
        (policy_module, "_change_refusals"),
        (policy_module, "_override_refusals"),
        (boundary_module, "settle_journal"),
        (boundary_module, "read_confined"),
    ):
        real = getattr(module, name)

        def spy(*args: Any, _real: Callable[..., Any] = real, _name: str = name, **kwargs: Any) -> Any:
            ran.append(_name)
            return _real(*args, **kwargs)

        monkeypatch.setattr(module, name, spy)
    assembly = documents.ASSEMBLY.path
    command = [
        sys.executable,
        "-c",
        _STOPPED_RECORD_WRITER,
        str(lamp_arm),
        assembly,
        (lamp_arm / assembly).read_text(encoding="utf-8") + "\n",
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
        try:
            expect_line(process, "stopped\n")
            before = _tree(lamp_arm)
            outcome = _service(lamp_arm, legacy).set(RigorChange(Rigor.regulated, "Regulated."), today=TODAY)
            after = _tree(lamp_arm)
            out, _ = process.communicate(timeout=60)
        finally:
            if process.poll() is None:
                process.kill()
    assert process.returncode == 0 and out == "committed\n"

    assert outcome.decision_id is None
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        ("storage.busy", ".benchhand/lock")
    ]
    assert [finding.code for finding in outcome.records] == ["storage.busy"]
    assert ran == []
    assert after == before
