# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The benchhand CLI. Most subcommands arrive with Phase 3 (ADR-0001)."""

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, NoReturn

import typer

from benchhand.cli.config import config
from benchhand.cli.debug import debug
from benchhand.cli.doctor import doctor
from benchhand.cli.edge import Edge, LimitOption
from benchhand.cli.rules import rules
from benchhand.cli.setup import setup
from benchhand.flags import FLAGS_FILE, RECORD_MIGRATION

if TYPE_CHECKING:
    from benchhand_core.record.migrate import Migration

app = typer.Typer(no_args_is_help=True, help="benchhand: agent-guided mechanical CAD.")
record = typer.Typer(no_args_is_help=True, help="Work on a project's design/ record.")
app.add_typer(record, name="record")
app.add_typer(config, name="config")
app.add_typer(rules, name="rules")
app.command("setup")(setup)
app.add_typer(debug, name="debug")

CORE_COMMANDS = frozenset(
    {
        # FR-001: the launchers and the host registration
        "mcp",
        "serve",
        "install",
        # FR-001: the diagnosis and the settings
        "doctor",
        "setup",
        "policy",
        "rules",
        "debug",
        "config",
        "version",
        "record",
        # FR-049: the first word of each read-only subcommand
        "inspect",
        "measure",
        "parts",
        "diff",
        "view",
        "docs",
        "standards",
        "docset",
    }
)
"""The first word of every command the CLI offers of its own, registered here or not yet (spec 009, FR-001, FR-049).
A provider named like one of them is never mounted, so it can't take the name, or what the command is granted, such
as ``doctor``'s settings-check exemption, before the core command arrives (FR-053)."""


@app.callback()
def root() -> None:
    """benchhand: agent-guided mechanical CAD."""


@app.command()
def version(limit: LimitOption = None) -> None:
    """Print the benchhand version."""
    from importlib.metadata import version as v

    typer.echo(v("benchhand"))


app.command("doctor")(doctor)


@record.callback()
def record_group() -> None:
    """Work on a project's design/ record."""


@record.command("migrate")
def record_migrate(  # noqa: PLR0913  (each command takes --limit, FR-072)
    ctx: typer.Context,
    limit: LimitOption = None,
    hw: Annotated[Path | None, typer.Argument(help="The project's prototype hw/ directory.")] = None,
    apply: Annotated[bool, typer.Option("--apply", help="Deprecated: refused, writes nothing.")] = False,
    resume: Annotated[bool, typer.Option("--resume", help="Deprecated: refused, writes nothing.")] = False,
    undo: Annotated[
        Path | None,
        typer.Option("--undo", help="Deprecated: refused, writes nothing.", metavar="BACKUP"),
    ] = None,
) -> None:
    """Experimental, not offered in this release: the dry run of migrating a prototype record
    (record_version 2) to record version 3. Off unless the record-migration feature flag is on.

    Migrate is deprecated: it prints the changes and writes nothing. --apply, --resume and --undo refuse
    with migrate.deprecated."""
    edge = ctx.find_object(Edge)
    if edge is None or not edge.flags.record_migration:
        _refuse_disabled()
    from benchhand_core.record.documents import LEGACY
    from benchhand_core.record.migrate import migrate
    from benchhand_core.record.migrate import undo as undo_migration

    if undo is not None:
        if hw is not None or apply or resume:
            raise typer.BadParameter("--undo BACKUP takes no HW, --apply or --resume")
        _print_migration(undo_migration(undo), diffs=False)
        return
    if hw is None or hw.absolute().name != LEGACY:
        raise typer.BadParameter(f"{hw}: expected the project's {LEGACY}/ directory")
    # every --apply and --resume form refuses with migrate.deprecated (FR-002), --resume alone included
    values = edge.limits.values
    result = migrate(
        hw.absolute().parent,
        apply=apply,
        resume=resume,
        max_depth=values["assembly.max_depth"].value,
        quote_max_chars=values["record.quote_max_chars"].value,
        yaml_max_bytes=values["record.yaml_max_bytes"].value,
    )
    _print_migration(result, diffs=not (apply or resume))


def _refuse_disabled() -> NoReturn:
    """Print the feature.disabled finding for record migrate and exit 1, as for any refusal."""
    typer.echo(
        f"error feature.disabled {RECORD_MIGRATION.key}: benchhand record migrate is not offered in this "
        "release; nothing was changed"
    )
    typer.echo(
        f'  fix: to try it anyway, set flags.{RECORD_MIGRATION.key}.defaultVariant to "on" in {FLAGS_FILE}'
    )
    raise typer.Exit(1)


def _print_migration(result: "Migration", *, diffs: bool) -> None:
    """Print a Migration: the changes (with diffs on a dry run), the findings, and the count; exit 1 on a
    refusal."""
    from benchhand_core.record.migrate import MigrationStatus

    for change in result.changes:
        typer.echo(f"# {change.path}: {', '.join(change.rules)}")
        if diffs:
            typer.echo(change.diff(), nl=False)
    for finding in (*result.findings, *result.remaining):
        where = f"{finding.path}{'#' + finding.pointer if finding.pointer else ''}"
        typer.echo(f"{finding.severity.value} {finding.code} {where}: {finding.message}")
        if finding.action:
            typer.echo(f"  fix: {finding.action}")
    typer.echo(f"{result.status.value}: {len(result.changes)} files")
    if result.status == MigrationStatus.refused or result.refusals:
        raise typer.Exit(1)
