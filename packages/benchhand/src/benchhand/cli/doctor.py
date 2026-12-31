# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand doctor`` (spec 009, FR-019 to FR-031, FR-054; research R4, R7).

The command runs the ``env.doctor`` tool through the chain, on surface ``cli``, and prints its envelope through
``print_envelope``: with ``--json`` the one envelope, otherwise the check table, then the findings the envelope carries
that the table doesn't already say. Each check that isn't ``pass`` or ``skip`` is also a finding of the envelope
(``doctor.<id>.<status>``), which the table prints with the check, so the text prints it once (bead bhn-prt1e). The exit code is the mapping's (FR-006): a failed required check exits 1, and so does a required check
that is ``unknown``, since nothing was checked and it never passes. ``--allow-unsupported`` is the tool's
``allow_unsupported`` argument. The service holds the work; the command only parses its arguments and prints.

``--warm`` (FR-024) runs the plain doctor, then the ``env.warm`` tool, which returns once the warm-up runs, each one
chained call with its own audit entry (FR-070). The tool returns on the start, as FR-024 says; this one-shot command
ends the warm-up when it ends, so it then waits for the warm-up, at most ``WAIT_SECONDS``, and prints two times apart:
the first response, when the tool returned, and the warm-up completion (spec 010, SC-006). The wait is the command's,
not the tool's. At the end, closing the host cancels and joins the workers within the warmer's own ``CLOSE_SECONDS``,
a second budget after the wait. With ``--json`` stdout holds one envelope, the doctor's (FR-008); the ``env.warm``
envelope, its status line and the times go to stderr. A warm-up that didn't end in time, or left an environment that is not ``ready`` or
``prebuilt``, exits 1. An environment the warm-up builds none for (a ``freecad`` provider's) is named ``not_run`` with its
reason and exits 1 too: it was not warmed. Outside a project there is no provider to warm: the command refuses before any call, with the one ``refused``
envelope of ``Edge.require_project`` under ``--json`` (FR-011)."""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Annotated

import typer
from benchhand_contracts import Envelope
from benchhand_contracts.models.common.finding_schema import Finding
from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck, DoctorReport
from benchhand_contracts.models.env.warm_schema import WarmReport
from benchhand_core.env.providers import WAIT_SECONDS

from benchhand.cli.edge import PROJECT_OPTION, Edge, JsonOption, LimitOption
from benchhand.cli.output import print_envelope

TOOL = "env.doctor"
_BUILT = ("ready", "prebuilt")
"""The availabilities of an environment that is built: a warm-up that ends on any other leaves it unbuilt."""
DoctorProjectOption = Annotated[
    Path | None,
    typer.Option(
        PROJECT_OPTION,
        metavar="DIR",
        help="The project folder, which holds benchhand.toml; default: the working directory.",
    ),
]
"""``doctor``'s ``--project``, which names the project file that marks a project (``edge.resolve_server_project``)."""
WARM_TOOL = "env.warm"


def doctor(  # noqa: PLR0913 - one parameter for each command-line option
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
    warm: Annotated[
        bool,
        typer.Option(
            "--warm",
            help="Then start building the provider environments, and wait for it, reporting two times.",
        ),
    ] = False,
) -> None:
    """Check this machine and say how to fix what isn't met.

    Installs, downloads and starts nothing, unless --warm builds the provider environments."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    edge.check_project_given(project)
    if warm:
        edge.require_project(project, tool=TOOL, as_json=json_output)
    arguments = json.dumps({"allow_unsupported": allow_unsupported}).encode()
    envelope = edge.call(TOOL, arguments)
    code = print_envelope(
        envelope,
        command="doctor",
        as_json=json_output,
        home=edge.home,
        show=_show_report,
        covered=_in_the_table,
    )
    if warm:
        code = max(code, _warm(edge, json_output))
    raise typer.Exit(code)


def _warm(edge: Edge, as_json: bool) -> int:
    """Run ``env.warm``, print its envelope, then wait for the warm-up and print the two times and each
    environment's state. The exit code is the envelope's, or 1 for a warm-up that left an environment unbuilt, or
    one it builds none for, or didn't end within ``WAIT_SECONDS``."""
    started = time.monotonic()
    envelope = edge.call(WARM_TOOL, b"{}")
    first_ms = _ms(started)
    code = print_envelope(
        envelope, command="doctor --warm", as_json=as_json, home=edge.home, show=_show_warm, secondary=True
    )
    if envelope.status.value != "ok" or edge.providers is None:
        return code
    ended = edge.providers.wait_warm(WAIT_SECONDS)
    lines = [f"warm-up first response: {first_ms} ms"]
    lines.append(f"warm-up completion: {_ms(started)} ms" if ended else _unfinished())
    failed = False
    for entry in edge.providers.inspect().providers:
        if entry.authorization != "runnable":
            continue
        if entry.warm_gap is not None:
            lines.append(f"  {entry.name}: not_run ({entry.warm_gap})")
            failed = True
        elif entry.builds_environment:
            state = entry.environment
            failure = "" if state.failure is None else f" ({state.failure.code})"
            failed = failed or state.failure is not None or state.availability not in _BUILT
            lines.append(f"  {entry.name}: {state.warm_up}, {state.availability}{failure}")
    typer.echo("".join(f"{line}\n" for line in lines), nl=False, err=as_json)
    return max(code, 0 if ended and not failed else 1)


def _ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def _unfinished() -> str:
    return f"warm-up completion: not within {WAIT_SECONDS} s, so its builds stop with this command"


def _show_warm(envelope: Envelope) -> str:
    """One line for each environment: its warm-up state and progress, and whether the call reused a warm-up."""
    report = WarmReport.model_validate(envelope.payload)
    lines = []
    for each in report.environments:
        progress = f": {each.warm.progress}" if each.warm.progress else ""
        reused = " (reused)" if each.reused else ""
        lines.append(f"{each.environment}: {each.warm.state.value}{progress}{reused}\n")
    return "".join(lines) or "no provider environment to warm\n"


_LOCATION = ("path", "pointer", "host_path", "line", "column")
"""The fields of a finding that say where it is."""

_QUIET = (CheckStatus.pass_, CheckStatus.skip)
"""The statuses of a check that has no finding."""


def _in_the_table(envelope: Envelope, finding: Finding) -> bool:
    """Whether ``finding`` is the one of a check the table already prints, with the check's reason, facts and fix: a
    ``doctor.<id>.<status>`` finding whose subject is that check. The text prints it once, in the table (bead
    bhn-prt1e); ``--json`` and the exit code still hold it. A finding that names a file, line or column stays in the
    text: the table has no place for that location."""
    if envelope.payload is None or not finding.code.startswith("doctor."):
        return False
    if any(getattr(finding, name) is not None for name in _LOCATION):
        return False
    report = DoctorReport.model_validate(envelope.payload)
    return any(check.id == finding.subject and check.status not in _QUIET for check in report.checks)


def _counts(checks: Iterable[DoctorCheck]) -> str:
    """How many checks ended in each status, such as ``2 pass, 1 warn``, or ``none``."""
    counted = Counter(check.status.value for check in checks)
    return ", ".join(f"{number} {status}" for status, number in counted.items()) or "none"


def _summary(report: DoctorReport) -> str:
    """The report's line: its status, which the required checks alone give, then how every check ended, required
    and optional apart, so the line says which checks it counted and that the optional ones ran."""
    required = [check for check in report.checks if check.required]
    optional = [check for check in report.checks if not check.required]
    return (
        f"{report.status.value}: required checks ({_counts(required)}); optional checks ({_counts(optional)}), "
        f"which don't change it; in {report.elapsed_ms} ms, benchhand {report.benchhand_version}"
    )


def _show_report(envelope: Envelope) -> str:
    """The check table of an ``ok`` envelope's report, one block for each check, then the report's own line."""
    report = DoctorReport.model_validate(envelope.payload)
    lines = [line for check in report.checks for line in _check_lines(check)]
    lines.append(_summary(report))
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
