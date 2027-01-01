# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand init [FOLDER]``: create the project in a folder from the CLI (bead bhn-hiwen).

The command runs the tool ``project.open`` with ``init`` through the chain, on ``FOLDER`` or the working directory,
and prints its envelope through ``print_envelope``, so its result, its refusals and its exit code are those of an
agent's ``project.open`` call with ``init: true`` (``benchhand_core.tools.project_open``). The run binds that folder
at start whatever it holds (``edge.INIT_COMMAND``), so the call opens the session's own folder. A folder that holds a
project already is opened, and nothing new is written but what any open writes.

The open's one confirmation, ``adopt_repository``, is ``--allow-enclosing-repo``: without it, a folder below the root
of the git repository that holds it is refused with ``git.enclosing_repo``, which names the root, and nothing is
written; the fix line on stderr names the command that confirms it. The second, ``allow_new_identity``, is
``--allow-new-identity``: without it, a folder whose benchhand.toml names no project id but whose history holds
versions or location refs of one is refused with ``project.identity_conflict`` (bead bhn-9us1z), and the fix line says
to keep the recorded id or to confirm a new one. The command only parses its arguments."""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Annotated, Any

import typer
from benchhand_contracts import Envelope
from benchhand_core.project.open import ENCLOSING_REPO, IDENTITY_CONFLICT

from benchhand.cli.edge import INIT_FOLDER_PARAM, Edge, JsonOption, LimitOption
from benchhand.cli.output import print_envelope

TOOL = "project.open"
COMMAND = "init"
ALLOW_ENCLOSING_REPO = "--allow-enclosing-repo"
ALLOW_NEW_IDENTITY = "--allow-new-identity"
_CONFIRMATIONS = {"adopt_repository": ALLOW_ENCLOSING_REPO, "allow_new_identity": ALLOW_NEW_IDENTITY}
"""The ``project.open`` argument of each confirmation, with the flag that gives it."""


def _show(envelope: Envelope) -> str:
    """The project the folder holds: its id and its folder."""
    payload = envelope.payload
    if not isinstance(payload, dict) or "project_id" not in payload:
        return ""
    return f"project {payload['project_id']} in {payload['root']}\n"


def _command(envelope: Envelope, folder: Path) -> str:
    """The ``benchhand init`` command that makes the ``project.open`` call the envelope names as its next action:
    each confirmation the call holds, those the user already gave and the one asked for, is its flag."""
    arguments: dict[str, Any] = {}
    for action in envelope.next_actions or ():
        if action.tool == TOOL:
            arguments = dict(action.arguments or {})
            break
    flags = [flag for key, flag in _CONFIRMATIONS.items() if arguments.get(key)]
    return " ".join(["benchhand", COMMAND, *flags, shlex.quote(str(folder))])


def _confirm_hint(envelope: Envelope, folder: Path) -> None:
    """For a ``git.enclosing_repo`` refusal, the command that confirms the repository, on stderr in both modes: the
    envelope names the ``project.open`` call, the CLI user runs this. The envelope is printed as built."""
    if any(finding.code == ENCLOSING_REPO for finding in envelope.findings):
        command = _command(envelope, folder)
        typer.echo(f"  fix: run `{command}` to keep the project's history in that repository", err=True)


def _identity_hint(envelope: Envelope, folder: Path) -> None:
    """For a ``project.identity_conflict`` refusal, the two ways on, on stderr in both modes: keep the recorded id
    in benchhand.toml, or run the command that confirms a new identity."""
    if any(finding.code == IDENTITY_CONFLICT for finding in envelope.findings):
        command = _command(envelope, folder)
        typer.echo(
            "  fix: put the recorded [project] id back in benchhand.toml to keep the project", err=True
        )
        typer.echo(
            f"  or run `{command}` to give the folder a new project; the old versions stay orphaned", err=True
        )


def init(  # noqa: PLR0913  (each command takes --limit and --json, and two confirmations)
    ctx: typer.Context,
    folder: Annotated[
        Path | None,
        typer.Argument(
            metavar="FOLDER", help="The folder to create the project in; default: the working directory."
        ),
    ] = None,
    allow_enclosing_repo: Annotated[
        bool,
        typer.Option(
            ALLOW_ENCLOSING_REPO,
            help="Use the git repository whose root lies above the folder for the project's history.",
        ),
    ] = False,
    allow_new_identity: Annotated[
        bool,
        typer.Option(
            ALLOW_NEW_IDENTITY,
            help="Give the folder a new project id although its history holds versions of another project.",
        ),
    ] = False,
    limit: LimitOption = None,
    json_output: JsonOption = False,
) -> None:
    """Create a benchhand project in a folder, or open the one it holds.

    It writes benchhand.toml with a new project id and flow.toml with the shipped check lists, and creates a git
    repository with an unborn main when no repository holds the folder. A folder below the root of a git repository
    is refused until you confirm that repository with --allow-enclosing-repo. A folder whose history holds versions
    of a project whose id benchhand.toml no longer names is refused unless you keep that id or pass
    --allow-new-identity."""
    del limit  # main() reads --limit before the command runs
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    edge.check_project_given(folder)
    root = edge.project_root
    if root is None:
        raise typer.BadParameter("the folder can't be resolved", param_hint=INIT_FOLDER_PARAM.upper())
    arguments: dict[str, Any] = {"folder": str(root), "init": True}
    if allow_enclosing_repo:
        arguments["adopt_repository"] = True
    if allow_new_identity:
        arguments["allow_new_identity"] = True
    envelope = edge.call(TOOL, json.dumps(arguments).encode())
    code = print_envelope(envelope, command=COMMAND, as_json=json_output, home=edge.home, show=_show)
    _confirm_hint(envelope, root)
    _identity_hint(envelope, root)
    raise typer.Exit(code)
