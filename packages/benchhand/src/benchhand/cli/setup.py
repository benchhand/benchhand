# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand setup [--yes]``: the two-call consent protocol over the ``env.setup`` tool (spec 009, FR-032,
FR-033, FR-055; research R8).

The tool body can't prompt, so the edge makes the calls and holds the user's answer:

1. Call 1, ``apply: false``, returns the plan. The edge prints it, on stderr with ``--json`` so that stdout holds the
   one envelope of the run. A plan with no step ends the run, exit 0.
2. With ``--yes``, or a yes at the prompt, call 2 is ``apply: true, consent: true`` with the plan's digest, and
   ``download_freecad`` is set by ``--yes`` or by the separate FreeCAD prompt, so a user can decline the download
   and still agree to the rest.
3. With no terminal and no ``--yes`` call 2 is ``apply: true, consent: false``, which the body refuses with
   ``setup.consent_missing`` and a retry that names ``benchhand setup --yes`` (exit 1). No setup effect follows.
4. A no at the prompt ends with call 1's envelope, exit 0: the user asked for nothing.

Each call is audited by the chain. A plan the chain refuses (``setup.source_failed``) ends the run with that
envelope. An apply refused with ``setup.plan_changed`` prints the new plan the refusal holds, as call 1's plan was
printed, and applies nothing. Outside a project the run is refused before any call, with the one ``refused``
envelope on stdout for ``--json``. Usage errors and help make no call."""

from __future__ import annotations

import json
import sys
from typing import Annotated, Any

import typer
from benchhand_contracts import Envelope
from benchhand_contracts.models.env.setup_schema import SetupResult, StepState
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.env.setup import (
    FREECAD_DOWNLOAD_STEP,
    PLAN_CHANGED,
    SOURCE_FAILED,
    SetupOutcome,
    project_command,
    render_plan,
)

from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.output import print_envelope

TOOL = "env.setup"
COMMAND = "setup"
ENVIRONMENT_STEP_PREFIX = "provider.environment."
"""The start of the id of a step that built a provider's environment."""
WARM_HINT = (
    "A plain `benchhand doctor` can't see the environments this run built, so it reads them unknown. "
    "Run `{command}`, which resolves each provider's environment key now and reuses a finished environment for "
    "that key. It builds a new one when the key changed, for example when an unlocked provider resolved a newer "
    "wheel. The first doctor verdict it prints is from before the warm-up; the environments' final states follow it "
    "(on stderr with --json)."
)
PLAN_QUESTION = "Apply this plan?"
FREECAD_QUESTION = "Download FreeCAD?"


def has_terminal() -> bool:
    """Whether the user can be asked: input from a terminal, and a terminal on stderr to show the question, which
    never goes to stdout (``--json`` keeps that for the envelope)."""
    return sys.stdin.isatty() and sys.stderr.isatty()


def _call(edge: Edge, arguments: dict[str, Any]) -> Envelope:
    return edge.call(TOOL, json.dumps(arguments).encode())


def _plan_of(envelope: Envelope) -> SetupResult | None:
    """The plan a call's payload holds, or None when the call has none, such as a refusal before any plan."""
    return None if envelope.payload is None else SetupResult.model_validate(envelope.payload)


def _show_plan(envelope: Envelope, plan: SetupResult, *, as_json: bool) -> None:
    """Print the plan as the user reviews it: on stderr with ``--json``, else on stdout, before the prompt."""
    refusal = SOURCE_FAILED if any(finding.code == SOURCE_FAILED for finding in envelope.findings) else None
    typer.echo(render_plan(SetupOutcome(plan, refusal=refusal)), nl=False, err=as_json)


def _show_run(envelope: Envelope) -> str:
    """The lines of an applied run: each step's state, why it was skipped or what to run next, and what stays
    unavailable. A plan that was not applied adds none, as the plan was printed before."""
    plan = _plan_of(envelope)
    if plan is None or not plan.applied:
        return ""
    lines: list[str] = []
    for step in plan.steps:
        detail = step.skip_reason or step.fix
        lines.append(f"{step.state.value} {step.id}" + (f": {detail}" if detail else ""))
    if plan.unavailable:
        lines.append(f"unavailable until FreeCAD is present: {', '.join(plan.unavailable)}")
    if any(
        step.id.startswith(ENVIRONMENT_STEP_PREFIX) and step.state is StepState.done for step in plan.steps
    ):
        lines.append(WARM_HINT.format(command=project_command(("doctor", "--warm"), plan.project_root)))
    return "".join(f"{line}\n" for line in lines)


def _answers(plan: SetupResult, *, yes: bool) -> tuple[bool, bool] | None:
    """The user's consent to the plan and to the FreeCAD download as ``(consent, download)``: ``--yes`` gives both,
    a prompt asks, and with no terminal and no ``--yes`` both are no (FR-033). A no at the prompt is None: the run
    ends with the plan. The download is asked only when the plan has that step, and only after a yes to the plan."""
    if yes:
        return True, True
    if not has_terminal():
        return False, False
    if not typer.confirm(PLAN_QUESTION, default=False, err=True):
        return None
    downloads = any(step.id == FREECAD_DOWNLOAD_STEP for step in plan.steps)
    return True, downloads and typer.confirm(FREECAD_QUESTION, default=False, err=True)


def setup(  # noqa: PLR0913  (each command takes --limit, --project and --json)
    ctx: typer.Context,
    yes: Annotated[
        bool, typer.Option("--yes", help="Agree to the plan and to the FreeCAD download without asking.")
    ] = False,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Show the setup plan for this project, and apply it once you agree.

    The plan lists what setup would install, download and write. Without a terminal and without --yes it shows
    the plan and changes nothing."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    edge.require_project(project, tool=TOOL, as_json=json_output)
    planned = _call(edge, {"apply": False})
    plan = _plan_of(planned)
    if plan is not None:
        _show_plan(planned, plan, as_json=json_output)
    if plan is None or planned.status is not EnvelopeStatus.ok or not plan.steps:
        _finish(edge, planned, json_output)
    assert plan is not None  # _finish leaves, so the run goes on only with a plan
    answers = _answers(plan, yes=yes)
    if answers is None:
        _finish(edge, planned, json_output)
    assert answers is not None
    arguments = {
        "apply": True,
        "consent": answers[0],
        "download_freecad": answers[1],
        "plan_sha256": plan.plan_sha256,
    }
    applied = _call(edge, arguments)
    _show_replacement(applied, as_json=json_output)
    _finish(edge, applied, json_output)


def _show_replacement(envelope: Envelope, *, as_json: bool) -> None:
    """Print the new plan of an apply refused with ``setup.plan_changed``, as the first plan was printed: the user
    reviews it before any later run applies it, and this run applies nothing (FR-059, FR-067). The envelope's
    payload holds the same plan for ``--json``."""
    replacement = _plan_of(envelope)
    if replacement is not None and any(finding.code == PLAN_CHANGED for finding in envelope.findings):
        typer.echo("The plan changed after it was reviewed. The new plan:", err=as_json)
        _show_plan(envelope, replacement, as_json=as_json)


def _finish(edge: Edge, envelope: Envelope, as_json: bool) -> None:
    """Print the envelope that ends the run, and leave with its exit code."""
    code = print_envelope(envelope, command=COMMAND, as_json=as_json, home=edge.home, show=_show_run)
    raise typer.Exit(code)
