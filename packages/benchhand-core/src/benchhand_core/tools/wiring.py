# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body factory of each built tool, by tool name, which ``build_chain`` binds to a run's inputs (spec 011,
FR-060). Each tool's owner adds its entry.

``ToolRegistry.load`` refuses a descriptor with no body (011 FR-070), so each shipped tool not yet built binds a
stub that ends the call in an error with ``tool.not_built`` until its owner replaces it with the real body."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus

from benchhand_core.cel.rules_compile import rules_compile_body
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import PlaceholderBody, ToolBody
from benchhand_core.middleware.step import NO_PROVIDER_RAN, CallState, Envelope
from benchhand_core.record.finding import Severity
from benchhand_core.tools.flow_migrate import flow_migrate_body
from benchhand_core.tools.recheck_stamp import recheck_stamp_body
from benchhand_core.tools.recheck_verify import recheck_verify_body
from benchhand_core.tools.record_write_decision import record_write_decision_body
from benchhand_core.tools.version_verify import version_verify_body

TOOL_NOT_BUILT = "tool.not_built"
"""The code of the finding a stub body gives (provisional, from PR 124, bhn-5z9q)."""


def _not_built(tool: str) -> BodyFactory:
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


def _placeholder(tool: str) -> BodyFactory:
    """A factory of the marker for ``tool``, whose descriptor ships before its body: the registry neither lists
    nor dispatches it (spec 011 defines no marker for an unbuilt tool, so this is a STUB(bhn-90es))."""

    def factory(_inputs: RunInputs) -> ToolBody:
        return PlaceholderBody(tool)

    return factory


def _flow_migrate(_inputs: RunInputs) -> ToolBody:
    """Spec 001's ``flow.migrate`` body. It reads the project root from each call, not the run's inputs. It fails
    closed with ``flow.migration.profile_unavailable`` until bhn-fl87 loads the hybrid profile, and the
    flow-migration flag gates the tool."""
    return flow_migrate_body()


def _recheck_stamp(_inputs: RunInputs) -> ToolBody:
    """Spec 013's ``recheck.stamp`` body. It reads the project root from each call. Its evidence assessment fails
    closed until spec 007 reads a pinned blob source (``recheck.stamp.pinned_assessment``)."""
    return recheck_stamp_body()


def _recheck_verify(_inputs: RunInputs) -> ToolBody:
    """Spec 013's ``recheck.verify`` body. It reads the project root from each call."""
    return recheck_verify_body()


def _record_write_decision(_inputs: RunInputs) -> ToolBody:
    """Spec 012's ``record.write_decision`` body. It reads the project root from each call."""
    return record_write_decision_body()


def _rules_compile(_inputs: RunInputs) -> ToolBody:
    """Spec 009's ``rules.compile`` body, over spec 002's compile operation. It reads the project root from each
    call."""
    return rules_compile_body()


def _version_verify(_inputs: RunInputs) -> ToolBody:
    """Spec 003's ``version.verify`` body. It reads the project root from each call."""
    return version_verify_body()


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "config.get": _not_built("config.get"),  # STUB(bhn-4fhw)
        "config.list": _not_built("config.list"),  # STUB(bhn-4fhw)
        "config.set": _not_built("config.set"),  # STUB(bhn-4fhw)
        "env.doctor": _not_built("env.doctor"),  # STUB(bhn-95yf)
        "env.setup": _not_built("env.setup"),  # STUB(bhn-wqqi)
        "evidence.assess": _not_built("evidence.assess"),  # STUB(bhn-f9nh)
        "evidence.digest": _not_built("evidence.digest"),  # STUB(bhn-f9nh)
        "flow.guide": _placeholder("flow.guide"),  # STUB(bhn-itwi)
        "flow.impact": _not_built("flow.impact"),  # STUB(bhn-wn9bm)
        "flow.migrate": _flow_migrate,
        "jobs.cancel": _not_built("jobs.cancel"),  # STUB(bhn-3ca0.1)
        "jobs.result": _not_built("jobs.result"),  # STUB(bhn-3ca0.1)
        "jobs.start": _not_built("jobs.start"),  # STUB(bhn-3ca0.1)
        "jobs.status": _not_built("jobs.status"),  # STUB(bhn-3ca0.1)
        "provider.cli": _not_built("provider.cli"),  # STUB(bhn-mol-psm3.3)
        "provider.cli_admin": _not_built("provider.cli_admin"),  # STUB(bhn-mol-psm3.3)
        "recheck.stamp": _recheck_stamp,
        "recheck.verify": _recheck_verify,
        "record.validate": _not_built("record.validate"),  # STUB(bhn-f9nh)
        "record.write_decision": _record_write_decision,
        "result.retrieve": _placeholder("result.retrieve"),  # STUB(spec 008 T036, result.retrieve's body)
        "rules.compile": _rules_compile,
        "selection.assess": _not_built("selection.assess"),  # STUB(bhn-299p8)
        "version.parts": _placeholder("version.parts"),  # STUB(bhn-90es)
        "version.seal": _placeholder("version.seal"),  # STUB(bhn-mol-9jv.4)
        "version.verify": _version_verify,
    }
)
"""The body factory of each built tool, by tool name."""
