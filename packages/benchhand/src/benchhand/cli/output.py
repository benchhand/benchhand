# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a command prints for an envelope, and how each outcome splits across the streams (spec 009, FR-007 to
FR-009, FR-064, FR-065; bead bhn-x2rw; research R4).

The output table of FR-064:

| Outcome                                      | stdout                                   | stderr                    | Exit        |
| -------------------------------------------- | ---------------------------------------- | ------------------------- | ----------- |
| usage error, before any call                 | nothing                                  | the usage message         | 2           |
| edge failure before dispatch                 | with ``--json`` one ``error`` envelope   | the finding               | 2           |
|                                              | whose first finding is ``infra.``        |                           |             |
| input that doesn't parse, a refusal          | the envelope, or its text                | nothing more              | by FR-006   |
| a tool result (``ok`` or ``pending``)        | the envelope, or its text                | a one-line status         | by FR-006   |
| a command's second result (``--json``)       | nothing: the first result is the one     | the envelope, a status    | by FR-006   |

A usage error is Click's, or the edge's own for a malformed ``--limit`` (``print_usage_failure``), which prints on
stderr alone in both modes. ``print_envelope`` prints the envelope on stdout and
flushes it before it writes the status line on stderr, so a caller that reads stdout never meets the status line.
The status line is the progress of a tool result, so a refusal and an error, which print nothing more, carry none.

With ``--json`` stdout is the one envelope, whole: the CLI never cuts it (FR-008) and never changes it, so the
text equals what the MCP surface sends before its bound. Without it, each finding is one line,
``<severity> <code> <location>: <message>``, and its fix is the next line, ``  fix: <action>``, with the first
actionable finding first (FR-009). A refusal ends with ``refused: <reason>``, and a command adds the lines of an
``ok`` payload through ``show``, such as the limits of ``config list``. Each human-readable stream, the text on stdout and every diagnostic on stderr,
shows a path under the host's home as ``~`` (FR-065); the JSON envelope is left as built, as the MCP surface sends it.
A command passes the home of its edge, ``Edge.home``; ``main`` passes that of the host for an edge failure.

The CLI keeps no list of finding codes: the exit code is ``exit_codes.exit_code`` of the envelope printed."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import typer
from benchhand_contracts import Envelope, Finding
from benchhand_contracts.models.common.finding_schema import Finding as FindingModel
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus

from benchhand.cli.exit_codes import INFRA_PREFIX, exit_code

EDGE_FAILED = f"{INFRA_PREFIX}edge_failed"
"""The first finding of the envelope an edge failure before dispatch prints with ``--json``, so that the exit code
is 2 by the mapping, whatever the findings after it are (FR-064)."""
EDGE_FAILED_FIX = "run `benchhand doctor` for each file and setting, or fix what the message names"
USAGE_EXIT = 2
_FIX_PREFIX = "  fix: "
NO_PROVIDER = "no provider ran"
"""The warm reason of an envelope the CLI builds itself, as no call ran."""
_PRINTED_STATUSES = frozenset({EnvelopeStatus.ok, EnvelopeStatus.pending})
"""The statuses of a tool result, which print a status line on stderr."""


def envelope_wire(envelope: Envelope) -> dict[str, Any]:
    """The JSON value of ``envelope``, by the contract's names, with each field that was set. A top-level field that
    is null is absent, as the contract has it; a null inside the payload stays. ``--json`` prints it, and the MCP
    server returns it as a tool result's structured content (spec 014, FR-021)."""
    fields = envelope.model_dump(mode="json", by_alias=True, exclude_unset=True)
    return {name: value for name, value in fields.items() if value is not None}


def render_json(envelope: Envelope) -> str:
    """The one JSON document of ``envelope``: ``envelope_wire`` as JSON text."""
    return json.dumps(envelope_wire(envelope))


PayloadText = Callable[[Envelope], str]
"""The text of an ``ok`` envelope's payload, which a command gives ``print_envelope``: whole lines, each ending
with a newline, after the findings."""


FindingCovered = Callable[[Envelope, FindingModel], bool]
"""Whether a command's payload text already says a finding of the envelope, so the text prints it once. The exit code
and ``--json`` still see every finding."""


def show_payload(envelope: Envelope) -> str:
    """The payload of an ``ok`` envelope as indented JSON, so the text output shows what the tool returned."""
    if envelope.payload is None:
        return ""
    return json.dumps(envelope.payload, indent=2) + "\n"


def render_text(
    envelope: Envelope,
    home: Path | None = None,
    show: PayloadText | None = None,
    covered: FindingCovered | None = None,
) -> str:
    """The text output of ``envelope`` (FR-009): one line per finding, its fix on the next line, in the
    envelope's order, which spec 008's builder sets with the first actionable finding first (research R5). A
    refusal with a reason ends with ``refused: <reason>``; an ``ok`` envelope ends with ``show``'s lines for its
    payload. A finding that ``covered`` accepts is left out: ``show``'s lines already say it. Ends with a newline,
    and is empty when there is nothing to print. A path under ``home`` is shown as ``~``."""
    lines: list[str] = []
    for finding in envelope.findings:
        if covered is not None and covered(envelope, finding):
            continue
        lines.append(f"{finding.severity.value} {finding.code}{_location(finding)}: {finding.message}")
        if finding.action is not None:
            lines.append(f"{_FIX_PREFIX}{finding.action}")
    text = "".join(f"{line}\n" for line in lines)
    if envelope.status is EnvelopeStatus.refused and envelope.reason:
        text += f"refused: {envelope.reason}\n"
    elif show is not None and envelope.status is EnvelopeStatus.ok:
        text += show(envelope)
    return _under_home(text, home)


def _location(finding: FindingModel) -> str:
    """`` <location>`` of ``finding``, or nothing when it has none. A file with no line is the file alone; an
    argument is its pointer, which is ``""`` for the whole arguments."""
    where = finding.path or finding.host_path
    if where is not None:
        for part in (finding.line, finding.column):
            if part is None:
                break
            where = f"{where}:{part}"
        return f" {where}{'#' + finding.pointer if finding.pointer else ''}"
    if finding.argument is not None:
        return f" arguments#{finding.argument.pointer}" if finding.argument.pointer else " arguments"
    return "" if finding.subject is None else f" {finding.subject}"


def _under_home(text: str, home: Path | None) -> str:
    """``text`` with each path under ``home`` written as ``~`` (FR-065); the folder must end where a name ends."""
    if home is None or str(home) in {"", "/"}:
        return text
    return re.sub(rf"(?<![\w/.~-]){re.escape(str(home))}(?![\w.-])", "~", text)


def status_line(envelope: Envelope, command: str) -> str:
    """The one-line status of a tool result, ``<command>: <verdict or status>``, for stderr."""
    outcome = envelope.verdict.value if envelope.verdict is not None else envelope.status.value
    return f"{command}: {outcome}"


def print_envelope(  # noqa: PLR0913 - the envelope, then each keyword of how it prints
    envelope: Envelope,
    *,
    command: str,
    as_json: bool,
    home: Path | None,
    show: PayloadText | None = None,
    secondary: bool = False,
    covered: FindingCovered | None = None,
) -> int:
    """Print ``envelope`` as the table says and return its exit code (FR-006). Stdout gets the envelope, as JSON or
    as text with ``show``'s lines for an ``ok`` payload, and is flushed whole before stderr gets the status line of
    a tool result, so the two never mix. A refusal and an error print nothing on stderr. ``home`` is the host's
    home, ``Edge.home``, which the text shows as ``~``; it is required so that no caller leaves it out, and the
    JSON is never changed by it. With ``secondary`` the envelope is a command's second result, such as the warm-up
    of ``doctor --warm``: in JSON mode stdout already holds the command's one envelope (FR-008), so it goes to stderr
    instead; the text goes on to stdout as ever. ``covered`` leaves a finding out of the text when the command's
    ``show`` lines already say it; the exit code and the JSON still hold every finding."""
    typer.echo(
        render_json(envelope) if as_json else render_text(envelope, home, show, covered),
        nl=as_json,
        err=secondary and as_json,
    )
    if envelope.status in _PRINTED_STATUSES:
        typer.echo(_under_home(status_line(envelope, command), home), err=True)
    return exit_code(envelope)


def edge_failure_envelope(message: str, findings: Sequence[FindingModel]) -> Envelope:
    """The ``error`` envelope of an edge failure before dispatch: ``infra.edge_failed`` first, with the fixed
    ``message`` of the failure, then the failure's own ``findings``, so its exit code is 2 by FR-006."""
    first = Finding(
        code=EDGE_FAILED,
        severity=Severity.error,
        subject="benchhand",
        message=message,
        action=EDGE_FAILED_FIX,
    )
    return Envelope(
        status=EnvelopeStatus.error,
        warm=True,
        warm_reason=NO_PROVIDER,
        findings=[first, *(finding.model_copy(deep=True) for finding in findings)],
        next_actions=[],
    )


def print_edge_failure(
    message: str, findings: Sequence[FindingModel], *, as_json: bool, home: Path | None
) -> int:
    """Print an edge failure before dispatch and return 2 (FR-064): the finding on stderr, one line for the failure
    and one for each finding, and with ``as_json`` the ``error`` envelope on stdout, flushed first. Without
    ``--json`` stdout stays empty. The stderr text shows a path under ``home`` as ``~``; the envelope is as built."""
    envelope = edge_failure_envelope(message, findings)
    if as_json:
        typer.echo(render_json(envelope))
    _print_diagnostic(message, findings, home)
    return exit_code(envelope)


def print_usage_failure(message: str, findings: Sequence[FindingModel], *, home: Path | None) -> int:
    """Print a usage error the edge found, such as a malformed ``--limit``, and return 2 (FR-064): the same lines on
    stderr as an edge failure, and nothing on stdout in either mode, ``--json`` included."""
    _print_diagnostic(message, findings, home)
    return USAGE_EXIT


def _print_diagnostic(message: str, findings: Sequence[FindingModel], home: Path | None) -> None:
    """The stderr lines of a failure before dispatch: the message, then each finding's code and message and its fix."""
    lines = [f"error {message}"]
    for finding in findings:
        lines.append(f"  {finding.code}: {finding.message}")
        if finding.action is not None:
            lines.append(f"{_FIX_PREFIX}{finding.action}")
    typer.echo(_under_home("".join(f"{line}\n" for line in lines), home), nl=False, err=True)
