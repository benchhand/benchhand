# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Print the envelope of a chained call and leave with its exit code (spec 009, FR-005 to FR-009; research R4).

With ``--json``, stdout holds the whole envelope as one JSON document and nothing else (FR-008). Without it, each
finding is one line, ``severity code location: message``, with its fix on the next line, and the findings come in
the envelope's order, the first actionable one first (FR-009). A command adds its own lines for the payload through
``show``. The exit code is the table of ``exit_codes`` (FR-006)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

import typer
from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus

from benchhand.cli.exit_codes import exit_code

JsonOption = Annotated[
    bool, typer.Option("--json", help="Print the result as one JSON envelope on stdout, and nothing else.")
]
"""The ``--json`` option of a command that prints an envelope (FR-008)."""


def finish(envelope: Envelope, *, as_json: bool, show: Callable[[Envelope], None] | None = None) -> None:
    """Print ``envelope``, as JSON or as text with ``show``'s lines for an ``ok`` payload, then raise ``typer.Exit``
    with its exit code when that isn't 0."""
    if as_json:
        typer.echo(envelope.model_dump_json(by_alias=True, exclude_none=True))
    else:
        _print_text(envelope, show)
    code = exit_code(envelope)
    if code:
        raise typer.Exit(code)


def _print_text(envelope: Envelope, show: Callable[[Envelope], None] | None) -> None:
    for finding in envelope.findings:
        where = finding.path or finding.subject or "-"
        typer.echo(f"{finding.severity.value} {finding.code} {where}: {finding.message}")
        if finding.action:
            typer.echo(f"  fix: {finding.action}")
    if envelope.status is EnvelopeStatus.refused and envelope.reason:
        typer.echo(f"refused: {envelope.reason}")
    elif show is not None and envelope.status is EnvelopeStatus.ok:
        show(envelope)
