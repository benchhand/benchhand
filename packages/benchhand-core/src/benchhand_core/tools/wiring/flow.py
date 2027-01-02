# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``flow.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware import CallState, Envelope
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.tools.build_facts import build_reader, open_jobs
from benchhand_core.tools.flow_guide import flow_guide_body
from benchhand_core.tools.flow_moves import flow_advance_body, flow_loop_back_body
from benchhand_core.tools.op_ids import minting
from benchhand_core.tools.wiring.shared import built_factory, placeholder


def _flow_guide(inputs: RunInputs) -> ToolBody:
    """Spec 008's ``flow.guide`` body over the run's session: the guide of the bound project's stage, or the
    open-project guide (design-v8.7 §5 Flow graph). Its conditions read the newest version's build from the run's job
    service."""
    return built_factory(lambda: flow_guide_body(inputs.session, build_reader(inputs.jobs)))(inputs)


def _flow_advance(inputs: RunInputs) -> ToolBody:
    """``flow.advance``: the stage moves along a transition whatever its conditions say (design-v8.7 §5 Flow graph),
    on the project the run's session bound. The run's job service starts before the move takes the store lock, which
    its start may take too, so the reply's build facts never wait for it. A move tells the edge's
    ``settings_written``, when it has one, of its write of ``benchhand.toml`` (bead bhn-l33a3)."""

    def made() -> ToolBody:
        written = getattr(inputs, "settings_written", None)
        advance = flow_advance_body(inputs.session, build_reader(inputs.jobs), written)

        def body(call: CallState) -> Envelope:
            open_jobs(inputs.jobs)
            return advance(call)

        return body

    return built_factory(made)(inputs)


def _flow_loop_back(inputs: RunInputs) -> ToolBody:
    """``flow.loop_back``: back to an earlier stage, with a proposed decision, in one write plan (§5 Loop back), on
    the project the run's session bound, telling the edge's ``settings_written``, when it has one, of its write of
    ``benchhand.toml`` (bead bhn-l33a3)."""
    written = getattr(inputs, "settings_written", None)
    return built_factory(lambda: flow_loop_back_body(inputs.session, written=written))(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "flow.advance": minting(_flow_advance),
        "flow.guide": _flow_guide,
        "flow.loop_back": minting(_flow_loop_back),
        "flow.impact": placeholder("flow.impact"),  # STUB(bhn-wn9bm)
    }
)
