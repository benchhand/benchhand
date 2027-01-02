# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand completion bash|zsh|fish`` (bead bhn-z2pxg).

It prints the shell's completion script on standard output, for a package's completions folder or a dotfiles
repository. Typer's own ``--install-completion`` and ``--show-completion`` act on the current shell, found from the
process that runs them, so they can't write a script for another one. This command names the shell, asks no process
and reads no project, and prints the script Typer builds for the same app, so the three give one script. The script
asks the program itself for each completion, as ``_BENCHHAND_COMPLETE`` says, and holds no list of commands."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

import typer
from typer._completion_shared import get_completion_script

from benchhand.cli.edge import LimitOption

PROGRAM = "benchhand"
COMPLETE_VARIABLE = "_BENCHHAND_COMPLETE"
"""The variable a completion script sets, and the app reads to answer it: Typer's name for it is the program's, in
capitals, with ``_`` for ``-``, inside ``_…_COMPLETE``."""


class Shell(StrEnum):
    """The shells the command prints a script for."""

    bash = "bash"
    zsh = "zsh"
    fish = "fish"


DESTINATIONS = {
    Shell.bash: "~/.local/share/bash-completion/completions/benchhand",
    Shell.zsh: "a file named `_benchhand` in a folder of `fpath`",
    Shell.fish: "~/.config/fish/completions/benchhand.fish",
}
"""Where each shell loads a completion script from, as the command's help says."""


def script_for(shell: Shell) -> str:
    """The completion script of ``shell`` for the ``benchhand`` program."""
    return get_completion_script(prog_name=PROGRAM, complete_var=COMPLETE_VARIABLE, shell=shell.value)


def completion(
    shell: Annotated[Shell, typer.Argument(help="The shell to print the completion script for.")],
    limit: LimitOption = None,
) -> None:
    """Print the shell completion script for bash, zsh or fish."""
    typer.echo(script_for(shell))


completion.__doc__ = (
    "Print the shell completion script for bash, zsh or fish.\n\n"
    "The script goes to standard output, for a package's completions folder or a dotfiles repository. "
    "Save it where the shell loads completions: "
    + ", ".join(f"for {shell.value} {where}" for shell, where in DESTINATIONS.items())
    + ". `--install-completion` installs it for the shell that runs the command instead."
)
