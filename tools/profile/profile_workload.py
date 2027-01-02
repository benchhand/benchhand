# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``task profile -- [--memray] [--pyinstrument] <command> [args...]``: profile one workload (ADR-0035,
docs/performance.md).

The workload is a command run from the checkout's environment, such as ``benchhand doctor`` or
``python -m pytest tests/test_acceptance_journey.py -k lamp``. Each run writes into ``profile/<UTC stamp>/``, which git
ignores:

- ``py-spy.speedscope.json`` and ``py-spy.svg``: ``py-spy record --subprocesses --idle --native``, one run per file, so
  the workload runs twice. Open the first in https://www.speedscope.app, the second in a browser.
- with ``--memray``, ``memray.bin`` and ``memray.html``: ``memray run --follow-fork``, then its flamegraph.
- with ``--pyinstrument``, ``pyinstrument.html``: one wall-clock call tree of the command.

memray and pyinstrument run a Python program, so ``<command>`` is then ``python`` with its arguments or a console
script on ``PATH``, such as ``benchhand``. A profiler's failure is reported and the next one still runs; the exit
status is the first failure's."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

OUTPUT = Path("profile")
"""Where the runs go, below the checkout; .gitignore lists it."""
PY_SPY = ("--subprocesses", "--idle", "--native")


def _python_program(command: list[str]) -> list[str]:
    """``command`` as the arguments after a Python profiler's own: a script path and its arguments, or ``-m`` and a
    module. Raises SystemExit for a command that isn't a Python program."""
    first, rest = command[0], command[1:]
    if Path(first).name.startswith("python"):
        return rest
    found = shutil.which(first)
    if found is None:
        raise SystemExit(f"profile: {first} isn't on PATH")
    with Path(found).open("rb") as script:
        if b"python" not in script.readline():
            raise SystemExit(
                f"profile: {first} isn't a Python program, so memray and pyinstrument can't run it"
            )
    return [found, *rest]


def _py_spy(command: list[str], kind: str, out: Path) -> list[str]:
    return ["py-spy", "record", *PY_SPY, "--format", kind, "-o", str(out), "--", *command]


def _python_m(module: str, *args: str) -> list[str]:
    return [sys.executable, "-m", module, *args]


def plan(
    command: list[str], folder: Path, *, memray: bool, pyinstrument: bool
) -> list[tuple[str, list[str]]]:
    """The profiler runs of ``command``, each named, writing into ``folder``."""
    runs = [
        ("py-spy speedscope", _py_spy(command, "speedscope", folder / "py-spy.speedscope.json")),
        ("py-spy svg", _py_spy(command, "flamegraph", folder / "py-spy.svg")),
    ]
    if memray:
        program, recorded = _python_program(command), str(folder / "memray.bin")
        runs.append(("memray", _python_m("memray", "run", "--follow-fork", "-o", recorded, *program)))
        html = str(folder / "memray.html")
        runs.append(("memray flamegraph", _python_m("memray", "flamegraph", "-o", html, recorded)))
    if pyinstrument:
        html = str(folder / "pyinstrument.html")
        runs.append(
            ("pyinstrument", _python_m("pyinstrument", "-r", "html", "-o", html, *_python_program(command)))
        )
    return runs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="task profile --", description="Profile one workload with py-spy, and memray or pyinstrument."
    )
    parser.add_argument("--memray", action="store_true", help="also record memory with memray")
    parser.add_argument("--pyinstrument", action="store_true", help="also run pyinstrument once")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="the workload and its arguments")
    given = parser.parse_args(argv)
    command = given.command[1:] if given.command[:1] == ["--"] else given.command
    if not command:
        parser.error("name the workload: task profile -- <command> [args...]")
    folder = OUTPUT / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    folder.mkdir(parents=True, exist_ok=True)
    status = 0
    for name, args in plan(command, folder, memray=given.memray, pyinstrument=given.pyinstrument):
        print(f"profile: {name}", file=sys.stderr)
        done = subprocess.run(args, check=False)  # noqa: S603 - the developer's own workload and the pinned profilers
        if done.returncode != 0:
            print(f"profile: {name} exited {done.returncode}", file=sys.stderr)
            status = status or done.returncode
    print(f"profile: written to {folder}/", file=sys.stderr)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
