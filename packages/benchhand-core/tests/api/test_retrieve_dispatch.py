# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A handle the chain issues is retrieved through the same chain's dispatch (spec 008 FR-039, FR-045; spec 011
FR-058, FR-063; bead bhn-ozek, review round 2).

The shipped registry is loaded through ``build_chain`` with every factory of the wiring, but one read tool's body
returns a failing check of 300 errors, so that the real cut saves it whole in the process's store, which a chain
with no store of its own uses (``ChainSlots.store``). Each part is then fetched with ``chain.call("result.retrieve",
...)``, following the handle of the part before."""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from types import MappingProxyType

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.envelope import bounded
from benchhand_core.envelope.bounded import RESULT_BOUND_BYTES
from benchhand_core.envelope.store import PartFound, ResultStore
from benchhand_core.middleware import CallContext, Chain, Envelope, Surface
from benchhand_core.middleware.build import RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.tools import wiring
from envelope.test_bounded import failing_check
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain
from pydantic_core import to_json

WHOLE_TOOL = "env.doctor"
"""A read tool whose output contract a failing check meets; its shipped body isn't built yet."""
RETRIEVE = "result.retrieve"


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> ResultStore:
    """A fresh store as the process's: the one the chain's cut saves to and the retrieve body reads."""
    fresh = ResultStore()
    monkeypatch.setattr(bounded, "_process_store", fresh)
    return fresh


@pytest.fixture
def chain(monkeypatch: pytest.MonkeyPatch) -> Chain:
    def factory(_inputs: RunInputs) -> ToolBody:
        return lambda _call: failing_check()

    bodies = {**wiring.BODIES, WHOLE_TOOL: factory}
    monkeypatch.setattr(wiring, "BODIES", MappingProxyType(bodies))
    _registry, built = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    return built


def context(project: Path) -> CallContext:
    return CallContext(
        project_root=project, session_id="s-a", call_id="c1", benchhand_version="0.3.0", surface=Surface.mcp
    )


def wire(item: object) -> object:
    return json.loads(to_json(getattr(item, "to_wire", lambda: item)()))


def handle_of(envelope: Envelope) -> str | None:
    return None if envelope.truncated is None else str(envelope.truncated.handle)


# Dispatch refuses result.retrieve until bhn-q0xm binds its body. With that body as it stands on its branch, the
# test still fails: the body sizes each part to the whole bound, so the chain cuts the retrieved part again and its
# handle names a saved result.retrieve part, not the next part of env.doctor's whole.
@pytest.mark.xfail(strict=True, reason="STUB(bhn-q0xm)")
def test_a_handle_the_chain_issues_is_retrieved_through_its_dispatch(
    store: ResultStore, chain: Chain, tmp_path: Path
) -> None:
    where = context(tmp_path)
    sent = chain.call(WHOLE_TOOL, b"{}", where)
    first = handle_of(sent)
    assert first is not None, sent.findings
    found = store.lookup(where, first)
    assert isinstance(found, PartFound)

    parts: list[Envelope] = []
    follow: str | None = first
    while follow is not None:
        part = chain.call(RETRIEVE, json.dumps({"handle": follow}).encode(), where)
        assert part.status is EnvelopeStatus.ok, [item.code for item in part.findings]
        assert len(to_json(part.to_wire())) <= RESULT_BOUND_BYTES
        assert part.payload is not None
        assert part.payload["tool"] == WHOLE_TOOL
        parts.append(part)
        follow = handle_of(part)
        assert len(parts) < 400

    shown = [item for item in sent.findings if not item.after_cut]
    every = itertools.chain(shown, *(part.findings for part in parts))
    joined = [wire(item) for item in every if not item.synthetic and not item.after_cut]
    assert joined == [wire(item) for item in found.whole.findings]
