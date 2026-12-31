# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the area modules of ``benchhand_core.tools.wiring`` share: the stub factories and the factory that binds a
built body to the run's record limit.

``ToolRegistry.load`` refuses a descriptor with no body (011 FR-070), so each shipped tool not yet built binds a
stub that ends the call in an error with ``tool.not_built`` until its owner replaces it with the real body.

Each built body runs with the record limit the call's project resolved in force (``run_limits.in_force``:
``assembly.max_depth``), so an assembly read inside it applies it, not the registry default."""

from __future__ import annotations

from collections.abc import Callable

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus

from benchhand_core.config import in_force
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import PlaceholderBody, ToolBody
from benchhand_core.middleware.step import NO_PROVIDER_RAN, CallState, Envelope
from benchhand_core.record.finding import Severity
from benchhand_core.record.rules import run_limits

TOOL_NOT_BUILT = "tool.not_built"
"""The code of the finding a stub body gives (provisional, from PR 124, bhn-5z9q)."""


def not_built(tool: str) -> BodyFactory:
    """A factory of a stub body that fails the call, naming ``tool``; it reads and writes nothing."""

    def factory(_inputs: RunInputs) -> ToolBody:
        def body(_call: CallState) -> Envelope:
            message = f"{tool} isn't built yet"
            finding = codes.chain_finding(TOOL_NOT_BUILT, Severity.error, tool, message)
            return Envelope(
                status=EnvelopeStatus.error,
                warm=True,
                warm_reason=NO_PROVIDER_RAN,
                findings=[finding],
                next_actions=[],
            )

        return body

    return factory


def placeholder(tool: str) -> BodyFactory:
    """A factory of the marker for ``tool``, whose descriptor ships before its body: the registry neither lists
    nor dispatches it (spec 011 defines no marker for an unbuilt tool, so this is a STUB(bhn-90es))."""

    def factory(_inputs: RunInputs) -> ToolBody:
        return PlaceholderBody(tool)

    return factory


def built_factory(make: Callable[[], ToolBody]) -> BodyFactory:
    """A factory of the body ``make`` builds, run with the assembly depth of the call's project in force."""

    def factory(_inputs: RunInputs) -> ToolBody:
        body = make()

        def bounded(call: CallState) -> Envelope:
            held = in_force.current()  # the limits of the call's project, as bound (spec 009, FR-072)
            if held is None:
                return body(call)
            with run_limits.in_force(depth=held.values["assembly.max_depth"].value):
                return body(call)

        return bounded

    return factory
