# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A handle the chain issues is retrieved through the same chain's dispatch (spec 008 FR-039, FR-045, FR-048; spec
011 FR-058, FR-063; bead bhn-ozek, review rounds 2 and 3).

The shipped registry is loaded through ``build_chain`` with every factory of the wiring, but one read tool's body
returns a failing check of 300 errors, so that the real cut saves it whole. The chain holds its own store and the
least result bound the configuration allows, so a retrieve body that read the process's store or sized its part to
the default bound would show. Each part is then fetched with ``chain.call("result.retrieve", ...)``, following the
handle of the part before."""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from types import MappingProxyType

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.envelope import bounded
from benchhand_core.envelope.store import PartFound, ResultStore
from benchhand_core.middleware import CallContext, Chain, ChainSlots, Envelope, Surface
from benchhand_core.middleware.build import RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.middleware.findings import CHAIN_RESERVE_BYTES
from benchhand_core.tools import wiring
from envelope.test_bounded import failing_check
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain
from middleware.test_cut_seam import MINIMUM_BOUND
from pydantic_core import to_json

WHOLE_TOOL = "env.doctor"
"""A read tool whose output contract a failing check meets; its shipped body isn't built yet."""
RETRIEVE = "result.retrieve"


@pytest.fixture
def process_store(monkeypatch: pytest.MonkeyPatch) -> ResultStore:
    """A fresh store as the process's, which a chain with a store of its own never uses."""
    fresh = ResultStore()
    monkeypatch.setattr(bounded, "_process_store", fresh)
    return fresh


@pytest.fixture
def store() -> ResultStore:
    """The chain's own store (``ChainSlots.store``), the one its cut saves to and its retrieve body reads."""
    return ResultStore()


@pytest.fixture
def chain(monkeypatch: pytest.MonkeyPatch, store: ResultStore) -> Chain:
    def factory(_inputs: RunInputs) -> ToolBody:
        return lambda _call: failing_check()

    bodies = {**wiring.BODIES, WHOLE_TOOL: factory}
    monkeypatch.setattr(wiring, "BODIES", MappingProxyType(bodies))
    slots = ChainSlots(store=store, result_bound=MINIMUM_BOUND)
    _registry, built = build_chain(
        Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS, slots=slots
    )
    return built


def context(project: Path) -> CallContext:
    return CallContext(
        project_root=project, session_id="s-a", call_id="c1", benchhand_version="0.3.0", surface=Surface.mcp
    )


def wire(item: object) -> object:
    return json.loads(to_json(getattr(item, "to_wire", lambda: item)()))


def handle_of(envelope: Envelope) -> str | None:
    return None if envelope.truncated is None else str(envelope.truncated.handle)


def test_a_handle_the_chain_issues_is_retrieved_through_its_dispatch(
    process_store: ResultStore, store: ResultStore, chain: Chain, tmp_path: Path
) -> None:
    """Each part fits the configured bound as the chain stamps it, so the chain never cuts it again: every handle
    names the next part of env.doctor's saved whole in the chain's store, and the findings join back to it."""
    where = context(tmp_path)
    sent = chain.call(WHOLE_TOOL, b"{}", where)
    first = handle_of(sent)
    assert first is not None, sent.findings
    found = store.lookup(where, first)
    assert isinstance(found, PartFound)

    parts: list[Envelope] = []
    follow: str | None = first
    while follow is not None:
        named = store.lookup(where, follow)
        assert isinstance(named, PartFound)
        assert named.tool == WHOLE_TOOL  # never a saved result.retrieve part: the chain cut no part again
        part = chain.call(RETRIEVE, json.dumps({"handle": follow}).encode(), where)
        assert part.status is EnvelopeStatus.ok, [item.code for item in part.findings]
        assert part.provenance is not None
        assert len(to_json(part.to_wire())) <= MINIMUM_BOUND - CHAIN_RESERVE_BYTES  # the stamped reply, uncut
        assert part.payload is not None
        assert part.payload["tool"] == WHOLE_TOOL
        assert part.payload["part"] == len(parts) + 2  # the part the call sent is the first
        parts.append(part)
        follow = handle_of(part)
        assert len(parts) < 400

    shown = [item for item in sent.findings if not item.after_cut]
    every = itertools.chain(shown, *(part.findings for part in parts))
    joined = [wire(item) for item in every if not item.synthetic and not item.after_cut]
    assert joined == [wire(item) for item in found.whole.findings]
    assert len(parts) > 1
    assert process_store.session_results(where) == 0
