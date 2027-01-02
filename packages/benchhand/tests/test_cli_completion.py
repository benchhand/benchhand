# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand completion bash|zsh|fish`` (bead bhn-z2pxg): each script loads in its own shell, and that shell's own
completion path, the function the script registered, completes a subcommand by asking the real ``benchhand`` program.

A shell that isn't installed, or whose ``--version`` doesn't run (a version manager's shim with no version set),
skips its case on a developer's machine. In CI it fails the case: CI installs the three shells, so a skip there would
count a case that ran nothing (PR #1816 review r1)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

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


def shell_of(name: str) -> str:
    """The shell ``name`` and the console script its completion calls: a case without them skips, or fails in CI."""
    found = installed(name)
    missing = f"needs {name}" if found is None else None
    if not PROGRAM.is_file():
        missing = f"{PROGRAM} isn't installed; the completion scripts call `benchhand`"
    if missing is not None:
        if os.environ.get("CI", "").lower() in {"1", "true", "yes"}:
            pytest.fail(f"{missing}, and CI installs it")
        pytest.skip(missing)
    assert found is not None
    return found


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


def test_bash_loads_the_script_and_completes_a_subcommand(tmp_path: Path) -> None:
    shell = shell_of("bash")
    path = script("bash", tmp_path)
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


def test_zsh_loads_the_script_and_its_registered_function_completes_a_subcommand(tmp_path: Path) -> None:
    """The completion system dispatches to ``$_comps[benchhand]``, the function ``compdef`` registered, with the
    line in ``words`` and ``CURRENT``. Outside the line editor ``_arguments`` can't offer anything, so a stand-in
    prints what the function hands it: the candidates the real program answered."""
    shell = shell_of("zsh")
    path = script("zsh", tmp_path)
    done = run(
        [
            shell,
            "-f",
            "-c",
            f"autoload -Uz compinit; compinit -u -d {tmp_path}/dump; source {path}; "
            '_arguments() { print -rl -- "$@"; }; '
            f"words=(benchhand {PREFIX}); CURRENT=2; "
            'print -r -- "registered: ${_comps[benchhand]}"; "${_comps[benchhand]}"',
        ],
        tmp_path,
    )

    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert lines[0] == "registered: _benchhand_completion"
    assert any(f'"{SUBCOMMAND}":' in line for line in lines[1:]), done.stdout


def test_fish_loads_the_script_and_completes_a_subcommand(tmp_path: Path) -> None:
    shell = shell_of("fish")
    path = script("fish", tmp_path)
    done = run([shell, "--no-config", "-c", f'source {path}; complete -C "benchhand {PREFIX}"'], tmp_path)

    assert done.returncode == 0, done.stderr
    assert [line.split("\t")[0] for line in done.stdout.splitlines()] == [SUBCOMMAND]


def test_an_unknown_shell_is_a_usage_error_that_names_the_three() -> None:
    done = subprocess.run(
        [PROGRAM, "completion", "powershell"], capture_output=True, text=True, timeout=TIMEOUT_S, check=False
    )

    assert done.returncode == 2
    assert all(name in done.stderr + done.stdout for name in ("bash", "zsh", "fish"))
