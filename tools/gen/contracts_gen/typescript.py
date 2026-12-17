# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""TypeScript types and Ajv standalone validators, written by ui/shared/scripts/gen-contracts.mjs."""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

from .sources import REPO_ROOT, Contract

NODE_SCRIPT = "ui/shared/scripts/gen-contracts.mjs"
NODE_PACKAGES = ("ajv", "json-schema-to-typescript")


class TypeScriptGenerationError(Exception):
    """Node is missing, the ui/ packages aren't installed, or the Node generator failed."""


def write_typescript(
    contracts: list[Contract],
    schemas_dir: Path,
    out_dir: Path,
    types_dir: Path | None = None,
    root_names: Mapping[str, str] | None = None,
) -> None:
    """Write the types and validators of ``contracts`` into ``out_dir``. The validators are compiled from the
    published schemas in ``schemas_dir``; the types from the copies in ``types_dir``, where each root is titled
    with the name its type takes (``sources.write_class_named``), or from ``schemas_dir`` when it is ``None``.
    A contract whose file exports no type of its root's name in ``root_names`` is refused."""
    node = shutil.which("node")
    if node is None:
        raise TypeScriptGenerationError("node is not on PATH; the TypeScript contracts need Node (see ui/)")
    modules = REPO_ROOT / "ui" / "shared" / "node_modules"
    missing = [name for name in NODE_PACKAGES if not (modules / name).is_dir()]
    if missing:
        raise TypeScriptGenerationError(f"{', '.join(missing)} not installed: run `pnpm install` in ui/")
    out_dir.mkdir(parents=True, exist_ok=True)
    command = [
        node,
        str(REPO_ROOT / NODE_SCRIPT),
        str(schemas_dir),
        str(types_dir or schemas_dir),
        str(out_dir),
    ]
    command += [contract.rel_path for contract in contracts]
    result = subprocess.run(command, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise TypeScriptGenerationError(f"{NODE_SCRIPT} failed:\n{result.stderr}")
    _check_root_types(contracts, out_dir, root_names or {})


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
