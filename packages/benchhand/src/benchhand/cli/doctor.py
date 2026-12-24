# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand doctor`` (spec 009, FR-019 to FR-031, FR-054; research R4, R7).

The command runs the ``env.doctor`` tool through the chain, on surface ``cli``, and prints its envelope through
``print_envelope``: with ``--json`` the one envelope, otherwise the check table, then the findings the envelope carries.
Until spec 008's machine finding lands, the checks stay in the payload and the envelope has no finding of its own
(STUB(bhn-xl9n)). The exit code is the mapping's (FR-006): a failed required check exits 1, and so does a required check
that is ``unknown``, since nothing was checked and it never passes. ``--allow-unsupported`` is the tool's
``allow_unsupported`` argument. The service holds the work; the command only parses its arguments and prints."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from benchhand_contracts import Envelope
from benchhand_contracts.models.env.doctor_schema import DoctorCheck, DoctorReport

from benchhand.cli.edge import PROJECT_OPTION, Edge, JsonOption, LimitOption
from benchhand.cli.output import print_envelope

TOOL = "env.doctor"
DoctorProjectOption = Annotated[
    Path | None,
    typer.Option(
        PROJECT_OPTION,
        metavar="DIR",
        help="The project folder, which holds design/ or benchhand.toml; default: the working directory.",
    ),
]
"""``doctor`` binds a project on either layout (``edge.V8_COMMANDS``), so its ``--project`` says both markers."""


def doctor(
    ctx: typer.Context,
    limit: LimitOption = None,
    project: DoctorProjectOption = None,
    json_output: JsonOption = False,
    allow_unsupported: Annotated[
        bool,
        typer.Option(
            "--allow-unsupported",
            help="Accept a FreeCAD that isn't on the supported list; its results are then UNKNOWN.",
        ),
    ] = False,
) -> None:
    """Check this machine and say how to fix what isn't met.

    Installs, downloads and starts nothing."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    edge.check_project_given(project)
    arguments = json.dumps({"allow_unsupported": allow_unsupported}).encode()
    envelope = edge.call(TOOL, arguments)
    raise typer.Exit(
        print_envelope(envelope, command="doctor", as_json=json_output, home=edge.home, show=_show_report)
    )


def _show_report(envelope: Envelope) -> str:
    """The check table of an ``ok`` envelope's report, one block for each check, then the report's own line."""
    report = DoctorReport.model_validate(envelope.payload)
    lines = [line for check in report.checks for line in _check_lines(check)]
    lines.append(
        f"{report.status.value}: the required checks only, in {report.elapsed_ms} ms, "
        f"benchhand {report.benchhand_version}"
    )
    if report.results_unknown:
        lines.append(
            "UNKNOWN: a FreeCAD that isn't on the supported list was accepted, so its results are unknown"
        )
    return "".join(f"{line}\n" for line in lines)


def _check_lines(check: DoctorCheck) -> list[str]:
    """One check: its status, id and title, then its reason, its facts and its fix, each on a line of its own."""
    kind = "required" if check.required else "optional"
    lines = [f"{check.status.value} {check.id} ({kind}): {check.title}"]
    if check.reason:
        lines.append(f"  reason: {check.reason}")
    lines.extend(f"  {fact.name}: {fact.value}" for fact in check.facts or ())
    if check.fix:
        lines.append(f"  fix: {check.fix}")
    return lines
