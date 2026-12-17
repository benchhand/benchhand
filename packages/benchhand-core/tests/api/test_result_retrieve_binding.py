# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``result.retrieve`` bound in spec 011's registry (spec 008 FR-039, FR-040; spec 011 FR-058, FR-069, FR-070; bead
bhn-q0xm).

Each test loads the shipped registry through ``build_chain`` and calls the real chain. The handles come from the real
``bound()`` and a real ``ResultStore``, which these tests make the process's store."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.envelope.retrieve_schema import RetrieveRequest
from benchhand_core.envelope import bounded
from benchhand_core.envelope.bounded import RESULT_BOUND_BYTES, Fit, bound
from benchhand_core.envelope.retrieve import retrieve
from benchhand_core.envelope.store import ResultStore
from benchhand_core.middleware import CallContext, CallState, Chain, PlaceholderBody, Surface, ToolRegistry
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.registry import ENTRY_WITHOUT_BODY, RegistryRefused
from benchhand_core.tools import wiring
from envelope.test_bounded import failing_check
from middleware.recording import Log, spy_on_cut
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain

TOOL = "result.retrieve"
WHOLE_TOOL = "record.validate"


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> ResultStore:
    """A fresh store as the process's, which the body reads when it names none."""
    fresh = ResultStore()
    monkeypatch.setattr(bounded, "_process_store", fresh)
    return fresh


@pytest.fixture
def chain_and_registry() -> tuple[ToolRegistry, Chain]:
    return build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)


def context(project: Path, session: str, surface: Surface = Surface.mcp) -> CallContext:
    return CallContext(
        project_root=project, session_id=session, call_id="c1", benchhand_version="0.3.0", surface=surface
    )


def saved_handle(where: CallContext) -> str:
    """The handle of a 300-error result, cut under ``where``."""
    cut = bound(failing_check(), where, RESULT_BOUND_BYTES, tool=WHOLE_TOOL)
    assert cut.fit is Fit.cut
    assert cut.envelope.truncated is not None
    return cut.envelope.truncated.handle


def call(chain: Chain, handle: str, where: CallContext) -> Envelope:
    return chain.call(TOOL, json.dumps({"handle": handle}).encode(), where)


def test_body_bound_once(
    store: ResultStore,
    chain_and_registry: tuple[ToolRegistry, Chain],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry, chain = chain_and_registry
    assert not isinstance(wiring.BODIES[TOOL](Inputs()), PlaceholderBody)
    assert TOOL in registry.view(Surface.mcp)
    runs: list[str] = []
    real = retrieve

    def counting(where: CallContext, handle: str, **options: Any) -> Envelope:
        runs.append(handle)
        return real(where, handle, **options)

    monkeypatch.setattr("benchhand_core.tools.result_retrieve.retrieve", counting)
    where = context(tmp_path, "s-a")
    handle = saved_handle(where)

    result = call(chain, handle, where)

    assert runs == [handle]
    assert result.status is EnvelopeStatus.ok
    assert result.payload is not None
    assert (result.payload["tool"], result.payload["whole_status"], result.payload["part"]) == (
        WHOLE_TOOL,
        "ok",
        2,
    )
    assert result.provenance is not None
    assert result.provenance.tool == TOOL


def test_registry_load_refuses_without_the_body() -> None:
    """FR-070: the descriptor needs its body, so a wiring without it doesn't load."""
    bodies = {name: factory(Inputs()) for name, factory in wiring.BODIES.items() if name != TOOL}
    with pytest.raises(RegistryRefused) as refused:
        ToolRegistry.load(bodies, defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert [finding.code for finding in refused.value.findings] == [ENTRY_WITHOUT_BODY]


def test_context_project_and_session_used(
    store: ResultStore, chain_and_registry: tuple[ToolRegistry, Chain], tmp_path: Path
) -> None:
    _registry, chain = chain_and_registry
    project, other_project = tmp_path / "lamp", tmp_path / "desk"
    saved = context(project, "s-a")
    handle = saved_handle(saved)

    same = call(chain, handle, saved)
    other_project_call = call(chain, handle, context(other_project, "s-a"))
    other_session_call = call(chain, handle, context(project, "s-b"))

    assert (same.status, same.payload["part"] if same.payload else None) == (EnvelopeStatus.ok, 2)
    for refused, code in (
        (other_project_call, "envelope.handle_unknown"),
        (other_session_call, "envelope.handle_expired"),
    ):
        assert refused.status is EnvelopeStatus.refused
        assert refused.payload is None
        assert [finding.code for finding in refused.findings][:1] == [code]
        assert [action.tool for action in refused.next_actions] == ["flow.guide"]


def test_no_own_middleware(
    store: ResultStore,
    chain_and_registry: tuple[ToolRegistry, Chain],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry, chain = chain_and_registry
    where = context(tmp_path, "s-a")
    handle = saved_handle(where)

    body = wiring.BODIES[TOOL](Inputs())
    state = CallState(descriptor=None, context=where)
    state.input = RetrieveRequest(handle=handle)
    bare = body(state)

    # The body alone stamps, audits and validates nothing: it is exactly the retrieve call's part.
    assert bare.provenance is None
    assert not (tmp_path / AUDIT_PATH).exists()
    assert bare.model_dump(mode="json") == retrieve(where, handle).model_dump(mode="json")

    # The chain stamps, audits and cuts it, as for every tool.
    log = spy_on_cut(Log(), monkeypatch)
    result = call(chain, handle, where)
    assert log.events == ["cut"]
    assert (tmp_path / AUDIT_PATH).exists()
    assert result.provenance is not None
    assert registry.schemas(TOOL).input.id.endswith("/contracts/envelope/retrieve.schema.json")
