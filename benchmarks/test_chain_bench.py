# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The result envelope and the middleware chain for one synchronous call. The call has no project root, so the audit
step writes nothing, and the tool body answers from memory."""

from __future__ import annotations

import json

import pytest
from bench_support import no_argument_schemas, read_tool_descriptor
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.envelope.bounded import ResultStore
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import BoundTool, CallContext, CallState, Chain, ChainSlots, Envelope, Surface
from pytest_codspeed import BenchmarkFixture

TOOL = "benchmark.lookup"
SMALL_ROWS = 50
OVER_BOUND_ROWS = 4000  # about 400 KB of JSON, past the 60 KiB result bound the MCP surface sends


def _rows(count: int) -> dict[str, object]:
    return {
        "rows": [
            {"id": index, "name": f"part-{index}", "mass_g": index * 0.5, "note": "x" * 40}
            for index in range(count)
        ]
    }


def _chain(payload: dict[str, object]) -> Chain:
    def body(_call: CallState) -> Envelope:
        return build(ResultParts(status=EnvelopeStatus.ok, payload=payload))

    return Chain(
        {TOOL: BoundTool(read_tool_descriptor(TOOL), body)},
        ChainSlots(store=ResultStore()),
        schemas={TOOL: no_argument_schemas(TOOL)},
    )


@pytest.fixture
def call_context() -> CallContext:
    return CallContext(
        project_root=None,
        session_id="session",
        call_id="call-1",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )


def test_envelope_build_and_wire(benchmark: BenchmarkFixture) -> None:
    payload = _rows(SMALL_ROWS)

    def build_and_serialise() -> bytes:
        envelope = build(ResultParts(status=EnvelopeStatus.ok, payload=payload))
        return json.dumps(envelope.to_wire()).encode("utf-8")

    benchmark(build_and_serialise)


def test_chain_call_sync_tool(benchmark: BenchmarkFixture, call_context: CallContext) -> None:
    chain = _chain(_rows(SMALL_ROWS))
    assert chain.call(TOOL, b"{}", call_context).status is EnvelopeStatus.ok
    benchmark(chain.call, TOOL, b"{}", call_context)


def test_chain_call_result_over_bound(benchmark: BenchmarkFixture, call_context: CallContext) -> None:
    """The cut: the result is past the bound, so the chain keeps the whole in its store and sends a part."""
    chain = _chain(_rows(OVER_BOUND_ROWS))
    assert chain.call(TOOL, b"{}", call_context).to_wire()["findings"][0]["code"] == "chain.result.over_bound"
    benchmark(chain.call, TOOL, b"{}", call_context)
