# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Regenerate every output from contracts/, and compare a fresh generation with the tree (drift check).

``contracts/*.tsp`` compiles to the published schemas (``emit``); every other output is generated from them,
the descriptor set, manifest and cel-go env YAML of each rule scope from them and ``contracts/cel/scopes.yaml``,
and the compile tool's Go types (``go_types``) from them.
"""

from __future__ import annotations

import fcntl
import os
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from .cel_profile import write_declarations, write_profiles
from .cel_proto import write_cel_expr_descriptor, write_descriptor_sets
from .cel_scopes import SCOPE_FILE_NAME, load_scope_file
from .docs import write_docs
from .emit import write_published_schemas
from .examples import write_examples
from .go_types import write_go_scope_slots, write_go_types
from .history import HistoryEntry
from .indexes import index_drift, write_indexes
from .normalise import LiftedTool
from .python_models import write_id_prefix, write_python
from .sources import (
    CEL_OUT,
    CONTRACTS_DIR,
    DOCS_OUT,
    EXAMPLES_OUT,
    GO_OUT,
    INTERNAL_TOOLS_OUT,
    MODELS_OUT,
    OUTPUT_DIRS,
    REPO_ROOT,
    SCHEMAS_OUT,
    TOOLS_OUT,
    TYPESCRIPT_OUT,
    VALIDATORS_OUT,
    id_prefix_of,
    load_contracts,
    write_class_named,
)
from .tools import write_tool_registry
from .typescript import write_typescript, write_validators
from .validators import PARTS as VALIDATOR_PARTS
from .versions import write_versions


def generate(out_root: Path, contracts_dir: Path = REPO_ROOT / CONTRACTS_DIR) -> None:
    """Write every file generated from ``contracts_dir`` below ``out_root``.

    Everything is generated into a scratch tree first; the output directories under ``out_root`` are
    replaced as a whole only when every generator succeeded, so the outputs of a deleted schema disappear
    and a failed run leaves the previous outputs in place. The TypeSpec import indexes are written first, in
    ``contracts_dir`` itself, since the compile reads them (``indexes``).
    """
    write_indexes(contracts_dir)
    with tempfile.TemporaryDirectory(prefix="contracts-gen-") as scratch:
        fresh_root = Path(scratch)
        _generate_into(fresh_root, contracts_dir)
        publish(fresh_root, out_root)


def publish(fresh_root: Path, out_root: Path) -> None:
    """Replace each output directory under ``out_root`` with its fresh copy from ``fresh_root``.

    One exclusive ``flock`` on ``out_root`` serialises two regenerations of the same worktree. A directory that
    can't be deleted raises its ``OSError`` instead of being copied over."""
    out_root.mkdir(parents=True, exist_ok=True)
    folder = os.open(out_root, os.O_RDONLY)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX)
        for rel_dir in OUTPUT_DIRS:
            if (out_root / rel_dir).exists():
                shutil.rmtree(out_root / rel_dir)
            if (fresh_root / rel_dir).is_dir():
                shutil.copytree(fresh_root / rel_dir, out_root / rel_dir)
    finally:
        os.close(folder)


def _generate_into(out_root: Path, contracts_dir: Path, *, validators: bool = False) -> None:
    """Every output below ``out_root``, and with ``validators`` the Ajv validators too, which no output
    directory holds (``sources.VALIDATORS_OUT``)."""
    schemas_dir = out_root / SCHEMAS_OUT
    emitted = write_published_schemas(contracts_dir, schemas_dir)
    scope_file = load_scope_file(contracts_dir / SCOPE_FILE_NAME, load_contracts(schemas_dir))
    generate_from_schemas(schemas_dir, out_root, emitted.tools, emitted.root_names, emitted.history)
    if validators:
        write_validators(load_contracts(schemas_dir), schemas_dir, out_root / VALIDATORS_OUT, VALIDATOR_PARTS)
    write_go_types(load_contracts(schemas_dir), out_root / GO_OUT)
    write_go_scope_slots(scope_file.declarations, out_root / GO_OUT)
    write_descriptor_sets(scope_file.scopes, out_root / CEL_OUT)
    write_cel_expr_descriptor(out_root / CEL_OUT)
    write_profiles(scope_file.scopes, scope_file.profile, out_root / CEL_OUT)
    write_declarations(scope_file.declarations, out_root / CEL_OUT)


def generate_from_schemas(
    schemas_dir: Path,
    out_root: Path,
    tools: Sequence[LiftedTool] = (),
    root_names: Mapping[str, str] | None = None,
    history: Mapping[str, Sequence[HistoryEntry]] | None = None,
) -> None:
    """Write the models, the tool registry of ``tools``, and the fixtures, TypeScript and docs of the published
    schemas in ``schemas_dir``. Each root's Python and TypeScript class takes its name from ``root_names``, and
    else from its title. The registry follows the models, since the descriptor checks read the models
    generated in the same run. Each contract of ``history`` gets its history page (``versions``)."""
    contracts = load_contracts(schemas_dir)
    with tempfile.TemporaryDirectory(prefix="contracts-named-") as scratch:
        named_dir = Path(scratch)
        names = root_names or {}
        write_class_named(contracts, names, named_dir)
        write_python(contracts, named_dir, out_root / MODELS_OUT, names)
        write_id_prefix(id_prefix_of(contracts), out_root / MODELS_OUT)
        write_tool_registry(
            tools,
            contracts,
            out_root / MODELS_OUT,
            out_root / TOOLS_OUT,
            internal_dir=out_root / INTERNAL_TOOLS_OUT,
        )
        write_examples(contracts, out_root / EXAMPLES_OUT)
        write_typescript(contracts, schemas_dir, out_root / TYPESCRIPT_OUT, named_dir, names)
    write_docs(contracts, out_root / DOCS_OUT)
    write_versions(contracts, history or {}, out_root / DOCS_OUT)


def drift(tree_root: Path = REPO_ROOT, contracts_dir: Path = REPO_ROOT / CONTRACTS_DIR) -> list[str]:
    """Files under ``tree_root`` that differ from a fresh generation, as ``<status> <path>`` lines: the
    generated outputs, and the TypeSpec import indexes in ``contracts_dir``. The fresh run also compiles the
    Ajv validators, which aren't committed, so a contract Ajv can't compile fails here and not only in the
    tests (``TypeScriptGenerationError``)."""
    stale_indexes = index_drift(contracts_dir, _shown(contracts_dir, tree_root))
    with tempfile.TemporaryDirectory(prefix="contracts-check-") as scratch:
        fresh_root = Path(scratch)
        _generate_into(fresh_root, contracts_dir, validators=True)
        return stale_indexes + compare(tree_root, fresh_root)


def _shown(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else path.as_posix()


def compare(tree_root: Path, fresh_root: Path) -> list[str]:
    """Files under ``tree_root`` that differ from the generation in ``fresh_root``, as ``<status> <path>`` lines."""
    return [line for rel_dir in OUTPUT_DIRS for line in _compare(tree_root, fresh_root, rel_dir)]


def _compare(repo_root: Path, fresh_root: Path, rel_dir: str) -> list[str]:
    committed = _files(repo_root / rel_dir)
    fresh = _files(fresh_root / rel_dir)
    lines = [f"missing  {rel_dir}/{rel}" for rel in sorted(fresh - committed)]
    lines += [f"extra    {rel_dir}/{rel}" for rel in sorted(committed - fresh)]
    for rel in sorted(committed & fresh):
        # the bytes are read on every call: filecmp.cmp caches its verdict by path, size and mtime
        if (repo_root / rel_dir / rel).read_bytes() != (fresh_root / rel_dir / rel).read_bytes():
            lines.append(f"changed  {rel_dir}/{rel}")
    return lines


def _files(root: Path) -> set[str]:
    if not root.is_dir():
        return set()
    ignored = {"__pycache__"}
    return {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and not ignored.intersection(path.relative_to(root).parts)
    }
