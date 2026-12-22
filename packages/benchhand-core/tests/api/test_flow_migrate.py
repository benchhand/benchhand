# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`flow.migrate` end to end in-process (spec 001, FR-075; spec 011, FR-001): the packaged registry binds the body
to its descriptor behind the flow-migration flag, and a call through the chain previews, then applies the preview
the user saw by its digest."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.flow.migration_surface import PROFILE_UNAVAILABLE, MigrationTarget
from benchhand_core.gateflow.definition import Flow
from benchhand_core.middleware import (
    CallContext,
    CallState,
    ChainSlots,
    Envelope,
    Surface,
    ToolBody,
    ToolRegistry,
)
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.findings import DISPATCH_UNKNOWN_TOOL
from benchhand_core.middleware.registry import REGISTRY_FOLDER
from benchhand_core.record import documents
from benchhand_core.record.store import save_decision
from benchhand_core.tools.flow_migrate import NO_PROJECT, TOOL, flow_migrate_body
from flow.conftest import lamp_arm as lamp_arm  # a migrated lamp-arm project root
from flow.test_migration import LEGACY_GATES, TODAY, facts_of, killed_record_writer
from flow.test_migration import files_under as all_files
from flow.test_migration_surface import hybrid as hybrid  # the shipped hybrid profile, as a fixture

FLAGS_FILE = (
    Path(__file__).resolve().parents[4] / "packages" / "benchhand" / "src" / "benchhand" / "flags.yaml"
)
FLAG = "flow-migration"


@pytest.fixture
def legacy(lamp_arm: Path) -> Path:
    for decision in LEGACY_GATES:
        save_decision(lamp_arm, decision)
    return lamp_arm


def files_under(root: Path) -> dict[str, bytes]:
    """Every file under `root` but the chain's audit log, which every call through the chain appends to (spec 011,
    FR-045)."""
    audit = f"{AUDIT_PATH.as_posix()}/"
    return {path: data for path, data in all_files(root).items() if not path.startswith(audit)}


def _stand_in(call: CallState) -> Envelope:
    raise AssertionError("only flow.migrate runs in these tests")


def _bodies(body: ToolBody) -> dict[str, ToolBody]:
    """`body` for flow.migrate and a stand-in for every other shipped entry, which the registry requires (FR-070)."""
    shipped = json.loads((REGISTRY_FOLDER / "registry.json").read_text())["tools"]
    return {**{entry["descriptor"]["name"]: _stand_in for entry in shipped}, TOOL: body}


def _registry(target: MigrationTarget | None, *, enabled: frozenset[str] = frozenset({FLAG})) -> ToolRegistry:
    body = flow_migrate_body(lambda: target, lambda: TODAY)
    return ToolRegistry.load(_bodies(body), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=enabled)


def _call(registry: ToolRegistry, arguments: dict, root: Path | None) -> Envelope:
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    return registry.chain(ChainSlots()).call(TOOL, json.dumps(arguments).encode(), context)


def test_a_preview_offers_the_apply_and_the_apply_makes_the_move(legacy: Path, hybrid: Flow) -> None:
    registry = _registry(MigrationTarget(hybrid, facts_of(legacy)))
    before = files_under(legacy)
    shown = _call(registry, {}, legacy)
    assert files_under(legacy) == before
    assert shown.status is EnvelopeStatus.ok
    payload = shown.model_dump(mode="json")["payload"]
    assert payload["applied"] is False and payload["preview"]["status"] == "ready"
    [action] = shown.next_actions
    assert action.tool == TOOL and action.needs_user
    assert action.arguments == {"apply": True, "preview_sha256": payload["preview"]["preview_sha256"]}
    applied = _call(registry, action.arguments or {}, legacy)
    assert applied.status is EnvelopeStatus.ok and applied.next_actions == []
    assert applied.model_dump(mode="json")["payload"]["applied"] is True
    assert files_under(legacy) != before


def test_an_apply_over_an_interrupted_record_journal_reports_its_recovery_and_keeps_the_digest_shown(
    legacy: Path, hybrid: Flow
) -> None:
    """PR #184 review r5, medium (spec 005, FR-081): a record writer of product.yaml is killed after its replace, so
    its journal stays. The apply of the digest shown before settles that journal in its write session: the tool's
    result reports the recovery, record.transaction_recovered, beside the call's own findings, and the preview it
    carries still has the digest the user passed back, since the report is no part of the preview."""
    registry = _registry(MigrationTarget(hybrid, facts_of(legacy)))
    shown = _call(registry, {}, legacy)
    [action] = shown.next_actions
    product = documents.PRODUCT.path
    killed_record_writer(legacy, product, (legacy / product).read_text(encoding="utf-8") + "# interrupted\n")

    applied = _call(registry, action.arguments or {}, legacy)

    assert applied.status is EnvelopeStatus.ok, applied.findings
    assert [finding.code for finding in applied.findings] == ["record.transaction_recovered"]
    payload = applied.model_dump(mode="json")["payload"]
    assert payload["applied"] is True
    assert payload["preview"]["preview_sha256"] == (action.arguments or {})["preview_sha256"]
    assert not (legacy / ".benchhand" / "record-txn" / "journal").exists()


def test_an_apply_of_a_stale_digest_is_refused_with_a_preview_again(legacy: Path, hybrid: Flow) -> None:
    registry = _registry(MigrationTarget(hybrid, facts_of(legacy)))
    before = files_under(legacy)
    refused = _call(registry, {"apply": True, "preview_sha256": "0" * 64}, legacy)
    assert refused.status is EnvelopeStatus.refused and refused.reason
    assert [action.arguments for action in refused.next_actions] == [{}]
    assert files_under(legacy) == before


def test_an_apply_without_its_digest_is_refused_by_the_contract(legacy: Path, hybrid: Flow) -> None:
    registry = _registry(MigrationTarget(hybrid, facts_of(legacy)))
    before = files_under(legacy)
    refused = _call(registry, {"apply": True}, legacy)
    assert refused.status is not EnvelopeStatus.ok and refused.payload is None
    assert files_under(legacy) == before


def test_a_call_with_no_project_or_no_profile_is_an_error_with_one_fixed_finding(
    legacy: Path, hybrid: Flow
) -> None:
    no_project = _call(_registry(MigrationTarget(hybrid, facts_of(legacy))), {}, None)
    assert no_project.status is EnvelopeStatus.error
    assert [finding.code for finding in no_project.findings] == [NO_PROJECT]
    no_profile = _call(_registry(None), {}, legacy)
    assert no_profile.status is EnvelopeStatus.error
    assert [finding.code for finding in no_profile.findings] == [PROFILE_UNAVAILABLE]


def test_with_the_flag_off_the_tool_is_in_no_view_and_no_call_reaches_it(legacy: Path, hybrid: Flow) -> None:
    registry = _registry(MigrationTarget(hybrid, facts_of(legacy)), enabled=frozenset())
    assert all(TOOL not in registry.view(surface) for surface in Surface)
    before = files_under(legacy)
    refused = _call(registry, {"apply": True, "preview_sha256": "0" * 64}, legacy)
    assert DISPATCH_UNKNOWN_TOOL in {finding.code for finding in refused.findings}
    assert files_under(legacy) == before


def test_the_shipped_body_fails_closed_until_the_hybrid_profile_loads(legacy: Path) -> None:
    registry = ToolRegistry.load(
        _bodies(flow_migrate_body()), defined_flags=defined_flags(FLAGS_FILE), enabled_flags={FLAG}
    )
    before = files_under(legacy)
    for arguments in ({}, {"apply": True, "preview_sha256": "0" * 64}):
        answer = _call(registry, arguments, legacy)
        assert answer.status is EnvelopeStatus.error and answer.payload is None
        assert [finding.code for finding in answer.findings] == [PROFILE_UNAVAILABLE]
    assert files_under(legacy) == before
