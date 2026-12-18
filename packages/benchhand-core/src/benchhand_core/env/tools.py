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

The body reports what it reads (FR-058): each ``benchhand.toml`` the loader read, through the run's inputs, and the
product record ``design/product.yaml`` that the plan reads, so the stamp names the bytes read under their roots. The
managed files are rendered by code, so no file of the package is read for them."""

from __future__ import annotations

from benchhand_contracts import Finding
from benchhand_contracts.models.env.setup_schema import SetupInput, StepState
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus

from benchhand_core.env.setup import (
    CONSENT_MISSING,
    PLAN_CHANGED,
    SOURCE_FAILED,
    SetupOutcome,
    SetupPlanner,
    installed_sources,
)
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.record import documents
from benchhand_core.record.finding import Severity
from benchhand_core.record.formats import MAX_TEXT_BYTES

__all__ = ["env_setup_body"]

_TOOL = "env.setup"
RETRY = "benchhand setup --yes"
"""The CLI command a refusal for missing consent names: the edge's retry that agrees to the plan (FR-033)."""
_NO_PROJECT = (
    "Setup needs a project folder, one with a design/ folder, so there is no plan to make or to run."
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
        _report_product(call)
        outcome = SetupPlanner(installed_sources(), inputs.home).call(root, arguments)
        return _envelope(outcome)

    return body


def _report_product(call: CallState) -> None:
    """Name the product record in the stamp, with the bytes read now. A record that can't be read, or lies outside
    the project, is the planner's to refuse (``setup.source_failed``), not this report's."""
    try:
        with call.report.open_input(documents.PRODUCT.path) as handle:
            handle.read(MAX_TEXT_BYTES + 1)
    except (InputOutsideRoots, OSError):
        pass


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
