# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand completion bash|zsh|fish`` (bead bhn-z2pxg): each script loads in its own shell, where the shell is
installed, and that shell completes a subcommand by asking the real ``benchhand`` program.

A shell that isn't installed, or whose ``--version`` doesn't run (a version manager's shim with no version set),
skips its case. The scripts are Typer's, built for the same app as ``--show-completion``, so the test also holds that
the command and ``--show-completion`` print one script."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from benchhand.cli import main
from benchhand.cli.completion import Shell

PROGRAM = Path(sys.executable).parent / "benchhand"
SUBCOMMAND = "providers"
PREFIX = "prov"
TIMEOUT_S = 120


def installed(shell: str) -> str | None:
    """The path of ``shell`` when it is on PATH and runs, else None."""
    found = shutil.which(shell)
    if found is None:
        return None
    try:
        ran = subprocess.run([found, "--version"], capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return found if ran.returncode == 0 else None


def script(shell: str, folder: Path) -> Path:
    """The script ``benchhand completion <shell>`` prints, saved in ``folder``."""
    printed = subprocess.run(
        [PROGRAM, "completion", shell],
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=TIMEOUT_S,
        check=True,
    )
    path = folder / f"benchhand.{shell}"
    path.write_text(printed.stdout)
    return path


def environment(folder: Path) -> dict[str, str]:
    """The test's environment with the program's folder first on PATH, so the scripts find ``benchhand``, and no
    completion variable of its own."""
    inherited = {key: value for key, value in os.environ.items() if not key.endswith("_COMPLETE")}
    return inherited | {"PATH": f"{PROGRAM.parent}{os.pathsep}{inherited['PATH']}", "HOME": str(folder)}


def run(command: list[str], folder: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=folder,
        env=environment(folder),
        capture_output=True,
        text=True,
        timeout=TIMEOUT_S,
        check=False,
    )


def test_the_program_is_the_console_script_the_scripts_call() -> None:
    assert PROGRAM.is_file(), f"{PROGRAM} isn't installed; the completion scripts call `benchhand`"


@pytest.mark.skipif(installed("bash") is None, reason="needs bash")
def test_bash_loads_the_script_and_completes_a_subcommand(tmp_path: Path) -> None:
    path = script("bash", tmp_path)
    shell = installed("bash")
    assert shell is not None
    done = run(
        [
            shell,
            "-c",
            f"source {path}; COMP_WORDS=(benchhand {PREFIX}); COMP_CWORD=1; _benchhand_completion benchhand; "
            'printf "%s\\n" "${COMPREPLY[@]}"; complete -p benchhand',
        ],
        tmp_path,
    )

    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert lines[0] == SUBCOMMAND
    assert lines[-1].endswith(
        "_benchhand_completion benchhand"
    )  # the script registered itself for the program


@pytest.mark.skipif(installed("zsh") is None, reason="needs zsh")
def test_zsh_loads_the_script_and_the_command_it_evals_completes_a_subcommand(tmp_path: Path) -> None:
    path = script("zsh", tmp_path)
    shell = installed("zsh")
    assert shell is not None
    loaded = run(
        [
            shell,
            "-f",
            "-c",
            f"autoload -Uz compinit; compinit -u -d {tmp_path}/dump; source {path}; print -r -- ${{_comps[benchhand]}}",
        ],
        tmp_path,
    )
    evaled = subprocess.run(
        [PROGRAM],
        cwd=tmp_path,
        env=environment(tmp_path)
        | {"_TYPER_COMPLETE_ARGS": f"benchhand {PREFIX}", "_BENCHHAND_COMPLETE": "complete_zsh"},
        capture_output=True,
        text=True,
        timeout=TIMEOUT_S,
        check=False,
    )

    assert loaded.returncode == 0, loaded.stderr
    assert loaded.stdout.strip() == "_benchhand_completion"  # compdef registered the function for the program
    assert f'"{SUBCOMMAND}"' in evaled.stdout  # what the function evals offers the subcommand


@pytest.mark.skipif(installed("fish") is None, reason="needs fish")
def test_fish_loads_the_script_and_completes_a_subcommand(tmp_path: Path) -> None:
    path = script("fish", tmp_path)
    shell = installed("fish")
    assert shell is not None
    done = run([shell, "--no-config", "-c", f'source {path}; complete -C "benchhand {PREFIX}"'], tmp_path)

    assert done.returncode == 0, done.stderr
    assert [line.split("\t")[0] for line in done.stdout.splitlines()] == [SUBCOMMAND]


@pytest.mark.parametrize("shell", [each.value for each in Shell])
def test_the_command_prints_the_script_of_the_shell_it_names_whatever_shell_runs_it(
    shell: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--show-completion`` prints the script of the shell that runs it, found from the process; this command prints
    the named shell's, so each script answers to the variable of its own shell and of the program's name."""
    monkeypatch.chdir(Path(__file__).parent)
    with pytest.raises(SystemExit) as left:
        main(["completion", shell])
    printed = capsys.readouterr().out

    assert left.value.code in (0, None)
    assert f"_BENCHHAND_COMPLETE=complete_{shell}" in printed
    assert printed.count("benchhand") >= 2


def test_an_unknown_shell_is_a_usage_error_that_names_the_three() -> None:
    done = subprocess.run(
        [PROGRAM, "completion", "powershell"], capture_output=True, text=True, timeout=TIMEOUT_S, check=False
    )

    assert done.returncode == 2
    assert all(name in done.stderr + done.stdout for name in ("bash", "zsh", "fish"))
