# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``env.setup`` (spec 009, FR-032, FR-033, FR-055, FR-058, FR-059; research R8; data-model.md,
"Setup input and result"). It is an admin operation that only ``benchhand setup`` runs, through the chain: the edge
makes one call for the plan and, once the user agreed to that plan, a second that applies it. The body can't prompt,
so each call is honest on its own and the chain audits each.

The body holds no plan logic: ``SetupPlanner`` plans and runs the steps of ``installed_sources()``, and this module
only places its outcome in an envelope:

- a plan, or a run with no failed step, is ``ok``, with the declined download's warning when there is one; a run
  with a failed step is ``error``, its finding first, and the payload still lists every step;
- an apply without consent is ``refused`` with ``setup.consent_missing``, whose next action names the CLI command
  ``benchhand setup --yes`` and keeps ``needs_user: true``; a plan that changed after review is ``refused`` with
  ``setup.plan_changed`` and the new plan; a plan that couldn't be made in full is ``refused`` with
  ``setup.source_failed`` and what it could make. A refusal runs no step and writes nothing.

The body reports what it reads (FR-058): each ``benchhand.toml`` the loader read, through the run's inputs, and each
project file a source plans from, each part file whose ``[[load_case]]`` decides the solver step, and on the old
layout the product record ``design/product.yaml``, which the planner reads once through the call's
``ToolReport.open_input``, so the stamp names the very bytes the plan was made from. The managed files the old
layout's storage source compares are read by spec 003's own bounded read, and each is reported with the sha256 of
the bytes read; one outside the project is kept as the report's refusal, and one removed since its read leaves the
call unstamped. Their content is rendered by code, so no file of the package is read for them."""

from __future__ import annotations

from collections.abc import Mapping

from benchhand_contracts import Finding
from benchhand_contracts.models.env.setup_schema import SetupInput, StepState
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus

from benchhand_core.env.providers import ProviderEnvironmentSource, warm_provider
from benchhand_core.env.setup import (
    CONSENT_MISSING,
    PLAN_CHANGED,
    SOURCE_FAILED,
    PackageRead,
    Reported,
    SetupOutcome,
    SetupPlanner,
    StepSource,
    installed_sources,
)
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolBody, ToolReport
from benchhand_core.middleware.build import RunInputs
from benchhand_core.middleware.containment import NamedRoot
from benchhand_core.providers import ProviderHost
from benchhand_core.record.finding import Severity

__all__ = ["env_setup_body"]

_TOOL = "env.setup"
RETRY = "benchhand setup --yes"
"""The CLI command a refusal for missing consent names: the edge's retry that agrees to the plan (FR-033)."""
_NO_PROJECT = (
    "Setup needs a project folder, one with a benchhand.toml, so there is no plan to make or to run."
)


def env_setup_body(inputs: RunInputs) -> ToolBody:
    """The body of ``env.setup``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, SetupInput):
            raise TypeError("env.setup runs only on its validated arguments")
        inputs.report_config(call)
        root = call.context.project_root
        if root is None:
            return _no_project()
        if (refusal := _cache_refusal(inputs)) is not None:
            return refusal
        planner = SetupPlanner(
            (*installed_sources(), *_provider_sources(inputs, call.report)),
            inputs.home,
            call.report.open_input,
            _reporter(call.report),
            _package_reader(call.report),
        )
        return _envelope(planner.call(root, arguments))

    return body


def _provider_sources(inputs: RunInputs, report: ToolReport) -> tuple[StepSource, ...]:
    """The provider-environment source over the run's provider host, last in plan order, so a ``freecad`` step can
    follow the download (bhn-vlrmb). Each step's warm-up opens the provider's inputs, its settings, manifest and
    lock, through the call's ``report`` (FR-058), and warms that one provider. A run with no host, or a host with no
    environment builder (no ``uv``, which ``UvSource`` plans), has none."""
    host = getattr(inputs, "providers", None)
    if not isinstance(host, ProviderHost) or (cache := host.environment_cache) is None:
        return ()

    def warm(name: str, wait_s: float) -> bool:
        opened = host.open_inputs(report, [name])
        return warm_provider(host.discover, lambda only: host.warm(opened, only), host.check_inputs)(
            name, wait_s
        )

    return (ProviderEnvironmentSource(host, warm, cache),)


def _cache_refusal(inputs: RunInputs) -> Envelope | None:
    """The refusal of a run whose host has ``uv`` but no environment builder, as ``BENCHHAND_CACHE_DIR`` names no
    cache: setup can't build the selected providers' environments, so it refuses with the cache's own finding
    rather than plan without them and report nothing to set up (PR #1572 review)."""
    host = getattr(inputs, "providers", None)
    if not isinstance(host, ProviderHost) or (finding := host.cache_refusal) is None:
        return None
    again = EnvelopeNextAction(
        tool=_TOOL,
        arguments={},
        reason="Set BENCHHAND_CACHE_DIR to an absolute path, or unset it, then run benchhand setup again.",
        needs_user=True,
    )
    return _refused(finding, None, again)


_GONE = "a managed file setup compared was removed after it was read"


def _reporter(report: ToolReport) -> Reported:
    """Report each project file a source read by itself to ``report``, by its project-relative path with the sha256
    of the bytes read, in path order (FR-058)."""

    def reported(reads: Mapping[str, str]) -> None:
        for path, sha256 in sorted(reads.items()):
            try:
                report.pre_read_input(None, path, sha256=sha256)
            except InputOutsideRoots:
                continue  # kept as the report's refusal, so the call is left unstamped
            except FileNotFoundError:
                report.unstampable = _GONE

    return reported


def _package_reader(report: ToolReport) -> PackageRead:
    """Report each file of the package a source read, such as the supported FreeCAD list, to ``report`` under the
    ``package`` root with the bytes read (FR-058)."""

    def read(path: str, data: bytes) -> None:
        try:
            report.pre_read_input(NamedRoot.package, path, data=data)
        except InputOutsideRoots:
            return  # kept as the report's refusal, so the call is left unstamped
        except FileNotFoundError:
            report.unstampable = "a file of the package setup read was removed after it was read"

    return read


def _no_project() -> Envelope:
    finding = Finding.model_validate(
        {
            "code": SOURCE_FAILED,
            "severity": Severity.error,
            "subject": _TOOL,
            "message": _NO_PROJECT,
            "action": "Run benchhand setup in a project folder, or name one with --project DIR.",
        }
    )
    again = EnvelopeNextAction(
        tool=_TOOL, arguments={}, reason="Run the setup again from a project folder.", needs_user=True
    )
    return _refused(finding, None, again)


def _envelope(outcome: SetupOutcome) -> Envelope:
    """The envelope of ``outcome``: a refusal with its next action, or the plan or run with its findings."""
    if outcome.refusal is None:
        failed = any(step.state is StepState.failed for step in outcome.result.steps)
        return build(
            ResultParts(
                status=EnvelopeStatus.error if failed else EnvelopeStatus.ok,
                findings=outcome.findings,
                payload=_payload(outcome),
            )
        )
    return _refused(outcome.findings[0], outcome, _next_action(outcome))


def _payload(outcome: SetupOutcome) -> object:
    return outcome.result.model_dump(mode="json", by_alias=True, exclude_none=True)


def _refused(finding: Finding, outcome: SetupOutcome | None, again: EnvelopeNextAction) -> Envelope:
    return build(
        ResultParts(
            status=EnvelopeStatus.refused,
            findings=[finding],
            payload=None if outcome is None else _payload(outcome),
            reason=finding.message,
            next_actions=[again],
        )
    )


def _next_action(outcome: SetupOutcome) -> EnvelopeNextAction:
    """What follows a refusal. A refusal for consent keeps the user in the loop and names the CLI command that
    agrees to this plan; the others name how to see the plan again."""
    if outcome.refusal == CONSENT_MISSING:
        reason = f"Ask the user to review the plan, then run `{RETRY}` to agree to it and apply it."
        arguments = {"apply": True, "consent": True, "plan_sha256": outcome.result.plan_sha256}
        return EnvelopeNextAction(tool=_TOOL, arguments=arguments, reason=reason, needs_user=True)
    if outcome.refusal == PLAN_CHANGED:
        reason = "Preview the new plan again, and have the user review it before it is applied."
        return EnvelopeNextAction(tool=_TOOL, arguments={}, reason=reason, needs_user=True)
    reason = "Run benchhand doctor to find what is missing, then run benchhand setup again."
    return EnvelopeNextAction(tool="env.doctor", arguments={}, reason=reason, needs_user=False)
