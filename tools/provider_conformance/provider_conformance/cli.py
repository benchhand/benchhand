# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Run the conformance kit against every built-in provider and the reference provider.

A built-in provider is a ``benchhand-provider.toml`` anywhere under ``benchhand_core.providers.builtin``. Its
kit inputs are the ``conformance-inputs.json`` beside the manifest; a provider without them isn't started, and
the run exits 2, never a pass. The reference provider is ``packages/benchhand-provider/examples/echo``.

A manifest ``command`` of ``python`` runs as the current interpreter, and its script, the first argument that
isn't an option, is made absolute when it names a file beside the manifest, because the kit runs each provider in
a scratch project root. Every other argument, ``-m`` and ``-c`` operands included, is passed as written, as is
any other command. A
built-in provider that needs its own environment is a Phase 4 concern; until then this run starts a provider's
command in the environment it is run in.

With ``--manifest`` it runs the kit against that one manifest instead, with the ``conformance-inputs.json`` beside
it, or the file ``--inputs`` names, and with each ``--case`` only the cases named: ``task kernel-conformance`` runs it so inside a kernel provider's
environment, whose interpreter then starts the provider.

Exit 0 when every provider passes, 1 when a case fails, 2 when a case is incomplete or a provider can't be run.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from benchhand_provider.conformance import (
    EXIT_INCOMPLETE,
    SuiteError,
    Timers,
    load_inputs,
    load_manifest,
    run_conformance,
)

BUILTIN_PACKAGE = "benchhand_core.providers.builtin"
MANIFEST_NAME = "benchhand-provider.toml"
INPUTS_NAME = "conformance-inputs.json"
LONG_OPERAND_OPTIONS = frozenset({"--check-hash-based-pycs"})
"""The long options of ``python`` whose operand is the next argument."""
SKIPPED = -1
"""The status of a provider the run didn't start; it counts as no failure and no pass."""
REFERENCE = Path(__file__).resolve().parents[3] / "packages" / "benchhand-provider" / "examples" / "echo"


def builtin_root() -> Path:
    """The folder of the built-in providers' package data. Raises :class:`SuiteError` when the package is
    missing: an empty list of built-ins would pass without running any."""
    spec = importlib.util.find_spec(BUILTIN_PACKAGE)
    locations = list(spec.submodule_search_locations or ()) if spec else []
    if len(locations) != 1:
        raise SuiteError(
            f"{BUILTIN_PACKAGE} isn't one installed folder, so no built-in provider can be listed"
        )
    return Path(locations[0])


def builtin_manifests(root: Path) -> list[Path]:
    """Every built-in manifest under ``root``, in path order."""
    return sorted(root.rglob(MANIFEST_NAME))


def _option(argument: str) -> str:
    """What an option of ``python`` means for the script: ``"none"`` when ``-c`` or ``-m`` runs in its place,
    ``"operand"`` when the next argument is the option's operand, otherwise ``"flag"``. Short options combine,
    as in ``-Im pkg`` or ``-Werror``."""
    if argument in LONG_OPERAND_OPTIONS:
        return "operand"
    if argument.startswith("--"):
        return "flag"
    for position, letter in enumerate(argument[1:], start=2):
        if letter in "cm":
            return "none"
        if letter in "WX":
            return "operand" if position == len(argument) else "flag"
    return "flag"


def _script_index(arguments: list[str]) -> int | None:
    """Where the script is in the arguments of ``python``: the first that isn't an option or an option's
    operand. ``None`` when there is none, or when ``-``, ``-c`` or ``-m`` says what runs instead."""
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == "-":
            return None
        if not argument.startswith("-"):
            return index
        meaning = _option(argument)
        if meaning == "none":
            return None
        index += 2 if meaning == "operand" else 1
    return None


def provider_command(command: list[str], folder: Path) -> list[str]:
    """The manifest's ``command`` as the kit starts it."""
    if command[0] != "python":
        return list(command)
    arguments = list(command[1:])
    index = _script_index(arguments)
    if index is not None and (folder / arguments[index]).is_file():
        arguments[index] = str(folder / arguments[index])
    return [sys.executable, *arguments]


def run_provider(
    manifest_path: Path, timers: Timers | None, only: list[str] | None, inputs_path: Path | None = None
) -> tuple[str, int, str]:
    """The kit against one manifest: its name, exit status and report. A kit that can't run gives status 2. The
    inputs are ``inputs_path``, else the ``conformance-inputs.json`` beside the manifest."""
    folder = manifest_path.parent
    try:
        manifest = load_manifest(manifest_path)
        inputs = inputs_path or folder / INPUTS_NAME
        if not inputs.is_file():
            where = str(inputs) if inputs_path else f"beside {manifest_path}"
            raise SuiteError(f"no {INPUTS_NAME} {where}, so the provider isn't started")
        report = run_conformance(
            provider_command(manifest["command"], folder),
            manifest=manifest,
            inputs=load_inputs(inputs),
            timers=timers,
            only=only,
        )
    except (SuiteError, OSError, ValueError) as exc:
        return manifest_path.parent.name, EXIT_INCOMPLETE, f"conformance incomplete: {exc}"
    return manifest["name"], report.exit_code, report.to_text()


OWN_PROJECT = {
    "sheet-flatmat": "task provider-sheet-flatmat",
    "solver-calculix": "task provider-solver-calculix",
    "topopt-scikit": "task provider-topopt-scikit",
    "dynamics-mujoco": "task provider-dynamics-mujoco",
}
"""The built-in providers that run in a uv project of their own, which this run's environment lacks, and the task that
runs the kit against each one there."""


def _skipped_for_environment(manifest_path: Path) -> tuple[str, str] | None:
    """The name of a built-in provider this run can't start, and why: one of environment kind ``freecad`` needs
    FreeCAD's Python (spec 015's tests run the kit against it with a stand-in ``freecadcmd``), and one in
    ``OWN_PROJECT`` needs its own uv project. A manifest that can't be read isn't skipped, so ``run_provider``
    reports it."""
    try:
        manifest = load_manifest(manifest_path)
    except (SuiteError, OSError, ValueError):
        return None
    environment = manifest.get("environment")
    if isinstance(environment, dict) and environment.get("kind") == "freecad":
        return str(manifest["name"]), "it runs under FreeCAD's Python, which this run lacks"
    if manifest.get("name") in OWN_PROJECT:
        return str(manifest["name"]), f"it runs in its own uv project: `{OWN_PROJECT[manifest['name']]}`"
    return None


def _exit_line(name: str, status: int) -> str:
    return f"{name}: skipped" if status == SKIPPED else f"{name}: exit {status}"


def run_all(
    builtin: Path,
    reference: Path = REFERENCE,
    *,
    timers: Timers | None = None,
    only: list[str] | None = None,
    out: Callable[[str], object] = print,
) -> int:
    """Run every manifest under ``builtin`` and the reference provider; the worst exit status."""
    manifests = [*builtin_manifests(builtin), reference / MANIFEST_NAME]
    out(f"{len(manifests) - 1} built-in providers, and the reference provider")
    statuses: list[tuple[str, int]] = []
    for manifest in manifests:
        label = "reference provider" if manifest.parent == reference else "built-in provider"
        if (skipped := _skipped_for_environment(manifest)) is not None:
            name, why = skipped
            out(f"\n== {name} ({label}, {manifest})\nskipped: {why}")
            statuses.append((name, SKIPPED))
            continue
        name, status, text = run_provider(manifest, timers, only)
        out(f"\n== {name} ({label}, {manifest})\n{text}")
        statuses.append((name, status))
    out("\n" + "\n".join(_exit_line(name, status) for name, status in statuses))
    return max(status for _, status in statuses)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="provider_conformance", description="Run the conformance kit against providers."
    )
    parser.add_argument("--manifest", type=Path, help="run the kit against this manifest only")
    parser.add_argument("--case", action="append", help="with --manifest: run only this case; repeatable")
    parser.add_argument("--inputs", type=Path, help="with --manifest: the inputs file, not the one beside it")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    if arguments.manifest is not None:
        inputs = arguments.inputs.resolve() if arguments.inputs else None
        name, status, text = run_provider(arguments.manifest.resolve(), None, arguments.case, inputs)
        print(f"== {name} ({arguments.manifest})\n{text}\n{name}: exit {status}")
        return status
    if arguments.case or arguments.inputs:
        print("conformance incomplete: --case and --inputs need --manifest", file=sys.stderr)
        return EXIT_INCOMPLETE
    try:
        return run_all(builtin_root())
    except SuiteError as exc:
        print(f"conformance incomplete: {exc}", file=sys.stderr)
        return EXIT_INCOMPLETE
