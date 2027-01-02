# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The benchhand CLI. Most subcommands arrive with Phase 3 (ADR-0001)."""

import typer

from benchhand.cli.completion import completion
from benchhand.cli.config import config
from benchhand.cli.debug import debug
from benchhand.cli.doctor import doctor
from benchhand.cli.edge import LimitOption
from benchhand.cli.gc import gc
from benchhand.cli.init import init
from benchhand.cli.install import install
from benchhand.cli.jobs import jobs
from benchhand.cli.mcp import mcp
from benchhand.cli.prime import prime
from benchhand.cli.providers import providers
from benchhand.cli.recovered import recovered
from benchhand.cli.replay import replay
from benchhand.cli.rules import rules
from benchhand.cli.serve import serve
from benchhand.cli.setup import setup

app = typer.Typer(no_args_is_help=True, help="benchhand: agent-guided mechanical CAD.")
app.add_typer(config, name="config")
app.add_typer(rules, name="rules")
app.command("setup")(setup)
app.add_typer(debug, name="debug")
app.add_typer(jobs, name="jobs")
app.add_typer(recovered, name="recovered")

CORE_COMMANDS = frozenset(
    {
        # FR-001: the launchers and the host registration
        "mcp",
        "serve",
        "install",
        # FR-001: the diagnosis and the settings
        "doctor",
        "setup",
        # beads bhn-sdf1k, bhn-z2pxg: the list of the providers and the shell completion scripts
        "providers",
        "completion",
        # design-v8.7 §9: the sweep of the project's local store, `benchhand gc`
        "gc",
        # bead bhn-hiwen: the creation of a project from the CLI, as project.open with init
        "init",
        "policy",
        "rules",
        "debug",
        # beads bhn-b6npy and bhn-ttpum: a finished job's timing, and the watch of one job until it ends
        "jobs",
        "config",
        "version",
        # bead bhn-ve3j8: the agent map and a topic, as flow.guide gives them, for a host that reads no MCP instructions
        "prime",
        # design-v8.7 §5: the cleanup of the files write plans moved aside
        "recovered",
        # design-v8.7 §5: the finish of an interrupted write plan, by --resume or --abort
        "replay",
        # Reserved, though no command is registered under it: `record migrate` was removed (owner, 2026-12-21)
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
        # design-v8.7 §13 cli/: the first word of each read-only command 0.3.0 adds on a v8 project
        "versions",
        "machine",
        "verify",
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
app.command("gc")(gc)
app.command("init")(init)
app.command("mcp")(mcp)
app.command("serve")(serve)
app.command("install")(install)
app.command("replay")(replay)
app.command("prime")(prime)
app.command("providers")(providers)
app.command("completion")(completion)
