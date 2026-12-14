# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Run the conformance kit against every built-in provider and the reference provider.

A built-in provider is a ``benchhand-provider.toml`` anywhere under ``benchhand_core.providers.builtin``. Its
kit inputs are the ``conformance-inputs.json`` beside the manifest; a provider without them gets the kit's own
``incomplete`` cases and the run exits 2, never a pass. The reference provider is
``packages/benchhand-provider/examples/echo``.

The manifest's ``command`` runs as the current interpreter (a leading ``python``), with every argument that names
a file beside the manifest made absolute, because the kit runs each provider in a scratch project root. A
built-in provider that needs its own environment is a Phase 4 concern; until then this run starts a provider's
command in the environment it is run in.

Exit 0 when every provider passes, 1 when a case fails, 2 when a case is incomplete or a provider can't be run.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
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


def provider_command(command: list[str], folder: Path) -> list[str]:
    """The manifest's ``command`` as the kit starts it."""
    resolved = [sys.executable if command[0] == "python" else command[0]]
    for argument in command[1:]:
        resolved.append(str(folder / argument) if (folder / argument).is_file() else argument)
    return resolved


def run_provider(manifest_path: Path, timers: Timers | None, only: list[str] | None) -> tuple[str, int, str]:
    """The kit against one manifest: its name, exit status and report. A kit that can't run gives status 2."""
    folder = manifest_path.parent
    try:
        manifest = load_manifest(manifest_path)
        inputs = folder / INPUTS_NAME
        report = run_conformance(
            provider_command(manifest["command"], folder),
            manifest=manifest,
            inputs=load_inputs(inputs) if inputs.is_file() else None,
            timers=timers,
            only=only,
        )
    except (SuiteError, OSError, ValueError) as exc:
        return manifest_path.parent.name, EXIT_INCOMPLETE, f"conformance incomplete: {exc}"
    return manifest["name"], report.exit_code, report.to_text()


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
        name, status, text = run_provider(manifest, timers, only)
        out(f"\n== {name} ({label}, {manifest})\n{text}")
        statuses.append((name, status))
    out("\n" + "\n".join(f"{name}: exit {status}" for name, status in statuses))
    return max(status for _, status in statuses)


def main() -> int:
    try:
        return run_all(builtin_root())
    except SuiteError as exc:
        print(f"conformance incomplete: {exc}", file=sys.stderr)
        return EXIT_INCOMPLETE
