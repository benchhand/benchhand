# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""TypeScript types and Ajv standalone validators, written by ui/shared/scripts/gen-contracts.mjs.

The types and the validators' declarations are committed (``write_typescript``); the validators themselves are
not, since every contract change rewrote many of them and two contract changes conflicted on them. The tests
generate them where they run (``write_validators``, through ``contracts_gen.validators``).
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .sources import REPO_ROOT, Contract

NODE_SCRIPT = "ui/shared/scripts/gen-contracts.mjs"
NODE_PACKAGES = ("ajv", "json-schema-to-typescript")
NODE_TIMEOUT_S = 600
"""The bound on one node run: every contract's types or validators take well under a minute."""


class TypeScriptGenerationError(Exception):
    """Node is missing, the ui/ packages aren't installed, or the Node generator failed."""


def write_typescript(
    contracts: list[Contract],
    schemas_dir: Path,
    out_dir: Path,
    types_dir: Path | None = None,
    root_names: Mapping[str, str] | None = None,
) -> None:
    """Write the types of ``contracts``, and the declarations of their validators, into ``out_dir``. The types
    come from the copies in ``types_dir``, where each root is titled with the name its type takes
    (``sources.write_class_named``), or from ``schemas_dir`` when it is ``None``. A contract whose file exports
    no type of its root's name in ``root_names`` is refused."""
    _run_node([["types", str(schemas_dir), str(types_dir or schemas_dir), str(out_dir)]], contracts, out_dir)
    _check_root_types(contracts, out_dir, root_names or {})


def write_validators(contracts: list[Contract], schemas_dir: Path, out_dir: Path, parts: int = 1) -> None:
    """Write the Ajv standalone validators of ``contracts`` into ``out_dir``, compiled from the published schemas
    in ``schemas_dir`` by ``parts`` node processes side by side. Each validator imports Ajv's runtime helpers,
    so it runs only from a folder below ui/shared/. The output does not depend on ``parts``: each file is
    compiled by an Ajv of its own."""
    runs = [["validators", str(schemas_dir), str(out_dir), str(part), str(parts)] for part in range(parts)]
    _run_node(runs, contracts, out_dir)


def _run_node(runs: list[list[str]], contracts: list[Contract], out_dir: Path) -> None:
    """Run the node generator once per argument list of ``runs``, side by side, and raise when any run fails."""
    node = shutil.which("node")
    if node is None:
        raise TypeScriptGenerationError("node is not on PATH; the TypeScript contracts need Node (see ui/)")
    modules = REPO_ROOT / "ui" / "shared" / "node_modules"
    missing = [name for name in NODE_PACKAGES if not (modules / name).is_dir()]
    if missing:
        raise TypeScriptGenerationError(f"{', '.join(missing)} not installed: run `pnpm install` in ui/")
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = [contract.rel_path for contract in contracts]
    with ThreadPoolExecutor(max_workers=len(runs)) as pool:
        results = list(pool.map(lambda arguments: _node(node, [*arguments, *paths]), runs))
    failed = [result.stderr for result in results if result.returncode != 0]
    if failed:
        raise TypeScriptGenerationError(f"{NODE_SCRIPT} failed:\n" + "\n".join(failed))


def _node(node: str, arguments: list[str]) -> subprocess.CompletedProcess[str]:
    command = [node, str(REPO_ROOT / NODE_SCRIPT), *arguments]
    try:
        return subprocess.run(
            command, cwd=REPO_ROOT, capture_output=True, text=True, check=False, timeout=NODE_TIMEOUT_S
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, 1, "", f"stopped after {NODE_TIMEOUT_S} s")


def _check_root_types(contracts: list[Contract], out_dir: Path, root_names: Mapping[str, str]) -> None:
    """Refuse a root whose type isn't exported under its TypeSpec name, as when the generator numbers it."""
    for contract in contracts:
        name = root_names.get(contract.rel_path)
        if name is None:
            continue
        types = (out_dir / f"{contract.stem}.ts").read_text(encoding="utf-8")
        if not re.search(rf"^export (?:type|interface|enum) {re.escape(name)}\b", types, re.M):
            raise TypeScriptGenerationError(
                f"{contract.source}: no TypeScript type is named after the root's TypeSpec name {name}; another "
                "type takes the name, so rename the root declaration"
            )
