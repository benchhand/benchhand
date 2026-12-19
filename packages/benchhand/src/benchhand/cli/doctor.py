# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand doctor`` (spec 009, FR-019 to FR-030, FR-053): the check sources of the host over one ``DoctorService``.

This is the command's body as far as bhn-vuf2 needs it: the provider checks are wired in with the CLI's core command
names, so a provider named like one shows ``cli.provider_name_reserved`` in its manifest check. The call through the
chain, the stamped inputs, the envelope, ``--allow-unsupported`` and the output rules are bhn-wh1k's (T017). Until
then the command prints the check table, or with ``--json`` the one ``DoctorReport``, and exits 1 unless the report's
status is ``pass``."""

from __future__ import annotations

import typer
from benchhand_contracts.models.env.doctor_schema import DoctorReport, DoctorStatus
from benchhand_core.env import ConfigCheck, DoctorService, phase3_sources
from benchhand_core.env.providers import provider_checks, provider_names

from benchhand.cli.edge import Edge, Host, JsonOption, LimitOption


def doctor(ctx: typer.Context, limit: LimitOption = None, as_json: JsonOption = False) -> None:
    """Check the host and each provider."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    report = _report(edge)
    typer.echo(_json(report) if as_json else _table(report))
    raise typer.Exit(0 if report.status is DoctorStatus.pass_ else 1)


def _report(edge: Edge) -> DoctorReport:
    from benchhand.cli.app import CORE_COMMANDS  # noqa: PLC0415  (the app registers this command, so it imports us)

    host = edge.providers
    sources = phase3_sources(
        environ=Host.current().environ,
        config=ConfigCheck(edge.loaded.findings, edge.limits),
        project_root=edge.project_root,
        providers=() if host is None else provider_checks(host, CORE_COMMANDS),
    )
    names = () if host is None else provider_names(host.inspect())
    return DoctorService(sources, benchhand_version=edge.benchhand_version, provider_names=names).run()


def _json(report: DoctorReport) -> str:
    return report.model_dump_json(by_alias=True, exclude_none=True)


def _table(report: DoctorReport) -> str:
    lines = [f"doctor: {report.status.value}"]
    for check in report.checks:
        lines.append(f"{check.status.value:7} {check.id}: {check.reason or check.title}")
        if check.fix:
            lines.append(f"  fix: {check.fix}")
    return "\n".join(lines)
