# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body factory of each built tool, by tool name, which ``build_chain`` binds to a run's inputs (spec 011,
FR-060). Each tool's owner adds its entry.

``ToolRegistry.load`` refuses a descriptor with no body (011 FR-070), so each shipped tool not yet built binds a
stub that ends the call in an error with ``tool.not_built`` until its owner replaces it with the real body.

Each built body runs with the record limit the run resolved in force (``run_limits.in_force``), so a record read
inside it applies ``[record] yaml_max_bytes``, not the registry default."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus

from benchhand_core.cel.rules_compile import rules_compile_body
from benchhand_core.config.tools import config_get_body, config_list_body, config_set_body
from benchhand_core.env.tools import env_doctor_body
from benchhand_core.kernel.link import HostLink
from benchhand_core.kernel.tools import export_body, inspect_body, sdk_describe_body
from benchhand_core.machines.library import library_dir
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import PlaceholderBody, ToolBody
from benchhand_core.middleware.step import NO_PROVIDER_RAN, CallState, Envelope
from benchhand_core.providers import ProviderHost
from benchhand_core.record.finding import Severity
from benchhand_core.record.rules import run_limits
from benchhand_core.tools.evidence_job import JobThresholds
from benchhand_core.tools.evidence_tools import evidence_assess_body, evidence_digest_body
from benchhand_core.tools.flow_guide import flow_guide_body
from benchhand_core.tools.flow_migrate import flow_migrate_body
from benchhand_core.tools.machine_tools import (
    machine_edit_body,
    machine_list_body,
    machine_new_body,
    machine_show_body,
)
from benchhand_core.tools.profile_tools import (
    project_check_profile_body,
    project_questions_body,
    project_record_profile_body,
)
from benchhand_core.tools.project_open import project_open_body
from benchhand_core.tools.provider_cli import provider_cli_body
from benchhand_core.tools.recheck_stamp import recheck_stamp_body
from benchhand_core.tools.recheck_verify import recheck_verify_body
from benchhand_core.tools.record_approve_decision import record_approve_decision_body
from benchhand_core.tools.record_read import record_read_body
from benchhand_core.tools.record_validate import record_validate_body
from benchhand_core.tools.record_write_decision import record_write_decision_body
from benchhand_core.tools.recovered import recovered_clear_body, recovered_list_body
from benchhand_core.tools.result_retrieve import result_retrieve_body
from benchhand_core.tools.version_parts import version_parts_body
from benchhand_core.tools.version_seal import version_seal_body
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


def _provider_cli(tool: str) -> BodyFactory:
    """A factory of the body of ``tool``, ``provider.cli`` or ``provider.cli_admin``, over the run's provider host,
    the ``providers`` of the edge's inputs. An edge with no host, such as a run outside a project, binds none, so the
    tool is neither listed nor dispatched (FR-051, FR-053; spec 010 B11)."""

    def factory(inputs: RunInputs) -> ToolBody:
        host = getattr(inputs, "providers", None)
        if not isinstance(host, ProviderHost):
            return PlaceholderBody(tool)
        return provider_cli_body(host)

    return factory


def _kernel_tool(tool: str) -> BodyFactory:
    """A factory of the body of the kernel tool ``tool`` over the run's provider host, the ``providers`` of the edge's
    inputs. An edge with no host, such as a run outside a project, binds none, so the tool is neither listed nor
    dispatched (spec 016, FR-053)."""

    def factory(inputs: RunInputs) -> ToolBody:
        host = getattr(inputs, "providers", None)
        if not isinstance(host, ProviderHost):
            return PlaceholderBody(tool)
        link = HostLink(host)
        return export_body(link) if tool == "model.export" else inspect_body(tool, link)

    return factory


def _env_doctor(inputs: RunInputs) -> ToolBody:
    """The ``env.doctor`` body over the run's provider host, the ``providers`` of the edge's inputs, and the CLI's
    core command names, their ``reserved_names``, which no provider is mounted under (spec 009, FR-053). An edge with
    no host, such as a run outside a project, gives no provider checks."""
    host = getattr(inputs, "providers", None)
    if not isinstance(host, ProviderHost):
        return env_doctor_body(inputs)
    return env_doctor_body(inputs, providers=host, reserved=getattr(inputs, "reserved_names", frozenset()))


def built_factory(make: Callable[[], ToolBody]) -> BodyFactory:
    """A factory of the body ``make`` builds, run with the record YAML bound the run resolved in force."""

    def factory(inputs: RunInputs) -> ToolBody:
        body = make()
        yaml_bytes = inputs.yaml_max_bytes

        def bounded(call: CallState) -> Envelope:
            with run_limits.in_force(yaml_bytes=yaml_bytes):
                return body(call)

        return bounded

    return factory


# Each built body reads the project root from each call, not the run's inputs.
_flow_migrate = built_factory(flow_migrate_body)
"""Spec 001's ``flow.migrate`` body. It fails closed with ``flow.migration.profile_unavailable`` until bhn-fl87
loads the hybrid profile, and the flow-migration flag gates the tool."""

_recheck_stamp = built_factory(recheck_stamp_body)
"""Spec 013's ``recheck.stamp`` body. Its evidence assessment fails closed until spec 007 reads a pinned blob
source (``recheck.stamp.pinned_assessment``)."""

_recheck_verify = built_factory(recheck_verify_body)
"""Spec 013's ``recheck.verify`` body."""

_record_read = built_factory(record_read_body)
"""The ``record.read`` body, the baseline tool of spec 014's record resources (bhn-1co8s)."""

_record_write_decision = built_factory(record_write_decision_body)
"""``record.write_decision`` on the v8 layout (design-v8.7 §5 Decisions)."""

_record_approve_decision = built_factory(record_approve_decision_body)
"""``record.approve_decision``, the user's approval of a decision (design-v8.7 §5 Decisions, O18)."""

_record_validate = built_factory(record_validate_body)
"""Spec 007's ``record.validate`` body, which reads the packaged flow the record pins."""


def _evidence_assess(inputs: RunInputs) -> ToolBody:
    """Spec 007's ``evidence.assess`` body, over the latest sealed version or the one the call names. A version over
    the job thresholds the run resolved runs as a job of the run's job service."""
    thresholds = JobThresholds.of(inputs.limits)
    return built_factory(lambda: evidence_assess_body(jobs=inputs.jobs, thresholds=thresholds))(inputs)


_evidence_digest = built_factory(evidence_digest_body)
"""Spec 007's ``evidence.digest`` body, over the same version choice."""

_rules_compile = built_factory(rules_compile_body)
"""Spec 009's ``rules.compile`` body, over spec 002's compile operation."""


_result_retrieve = built_factory(result_retrieve_body)
"""Spec 008's ``result.retrieve`` body. It reads the project and the session from each call's context."""


_project_questions = built_factory(project_questions_body)
"""Spec 005's ``project.questions`` body. It reads the project root from each call."""

_project_record_profile = built_factory(project_record_profile_body)
"""Spec 005's ``project.record_profile`` body."""

_project_check_profile = built_factory(project_check_profile_body)
"""Spec 005's ``project.check_profile`` body."""


_version_verify = built_factory(version_verify_body)
"""Spec 003's ``version.verify`` body. It reads the project root from each call."""


_version_parts = built_factory(version_parts_body)
"""Spec 003's ``version.parts`` body. It reads the project root from each call."""


def _version_seal(inputs: RunInputs) -> ToolBody:
    """Spec 003's ``version.seal`` body. A seal over the long-call threshold, or with a key, runs as a job of the
    run's job service."""
    return built_factory(lambda: version_seal_body(jobs=inputs.jobs))(inputs)


def _project_open(inputs: RunInputs) -> ToolBody:
    """The ``project.open`` body over the run's session, the ``session`` of the edge's inputs (spec 014, FR-027;
    design-v8.7 §5 Open)."""
    return built_factory(lambda: project_open_body(inputs.session))(inputs)


def _flow_guide(inputs: RunInputs) -> ToolBody:
    """Spec 008's ``flow.guide`` body over the run's session: the guide of the bound project's stage, or the
    open-project guide (design-v8.7 §5 Flow graph)."""
    return built_factory(lambda: flow_guide_body(inputs.session))(inputs)


def _library(inputs: RunInputs) -> Callable[[], Path | None]:
    """Where the run's machine library is: the folder under its environment's ``XDG_CONFIG_HOME`` or its home."""
    return lambda: library_dir(inputs.environ, inputs.home)


def _machine_new(inputs: RunInputs) -> ToolBody:
    """The ``machine.new`` body over the run's machine library (design-v8.7 §7)."""
    return machine_new_body(_library(inputs))


def _machine_edit(inputs: RunInputs) -> ToolBody:
    """The ``machine.edit`` body over the run's machine library."""
    return machine_edit_body(_library(inputs))


def _machine_list(inputs: RunInputs) -> ToolBody:
    """The ``machine.list`` body over the run's machine library and session."""
    return machine_list_body(_library(inputs), inputs.session)


def _machine_show(inputs: RunInputs) -> ToolBody:
    """The ``machine.show`` body over the run's machine library and session."""
    return machine_show_body(_library(inputs), inputs.session)


_sdk_describe = built_factory(sdk_describe_body)
"""Spec 016's ``sdk.describe`` body, ``part-sdk``'s baseline tool. It reads the SDK's signature listing."""


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "config.get": config_get_body,
        "config.list": config_list_body,
        "config.set": config_set_body,
        "contracts.describe": _placeholder("contracts.describe"),  # STUB(bhn-o6zcf)
        "env.doctor": _env_doctor,
        "env.setup": _not_built("env.setup"),  # STUB(bhn-wqqi)
        "env.warm": _not_built("env.warm"),  # STUB(bhn-mol-rk7c.1)
        "evidence.assess": _evidence_assess,
        "evidence.digest": _evidence_digest,
        "flow.guide": _flow_guide,
        "flow.impact": _not_built("flow.impact"),  # STUB(bhn-wn9bm)
        "flow.migrate": _flow_migrate,
        "jobs.cancel": _not_built("jobs.cancel"),  # STUB(bhn-3ca0.1)
        "jobs.result": _not_built("jobs.result"),  # STUB(bhn-3ca0.1)
        "jobs.start": _not_built("jobs.start"),  # STUB(bhn-3ca0.1)
        "jobs.status": _not_built("jobs.status"),  # STUB(bhn-3ca0.1)
        "machine.edit": _machine_edit,
        "machine.list": _machine_list,
        "machine.new": _machine_new,
        "machine.show": _machine_show,
        # Spec 016's kernel tools: each model.* tool is behind the flag kernel-tools. STUB(bhn-ktmb): each body
        # lands with its K-block.
        "model.build": _not_built("model.build"),  # STUB(bhn-ktmb)
        "model.diff": _not_built("model.diff"),  # STUB(bhn-ktmb)
        "model.export": _kernel_tool("model.export"),
        "model.inspect": _kernel_tool("model.inspect"),
        "model.interference": _kernel_tool("model.interference"),
        "model.mass_props": _kernel_tool("model.mass_props"),
        "model.measure": _kernel_tool("model.measure"),
        "model.section": _kernel_tool("model.section"),
        "project.open": _project_open,
        "project.check_profile": _project_check_profile,
        "project.questions": _project_questions,
        "project.record_profile": _project_record_profile,
        "provider.cli": _provider_cli("provider.cli"),
        "provider.cli_admin": _provider_cli("provider.cli_admin"),
        "recheck.stamp": _recheck_stamp,
        "recovered.clear": recovered_clear_body,
        "recovered.list": recovered_list_body,
        "recheck.verify": _recheck_verify,
        "record.read": _record_read,
        "record.validate": _record_validate,
        "record.write_decision": _record_write_decision,
        "record.approve_decision": _record_approve_decision,
        "result.retrieve": _result_retrieve,
        "rules.compile": _rules_compile,
        "sdk.describe": _sdk_describe,
        "selection.assess": _not_built("selection.assess"),  # STUB(bhn-299p8)
        "version.parts": _version_parts,
        "version.seal": _version_seal,
        "version.verify": _version_verify,
    }
)
"""The body factory of each built tool, by tool name."""
