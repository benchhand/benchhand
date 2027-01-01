# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Pydantic v2 models in benchhand_contracts, generated from the published schemas."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .sources import GENERATED_NOTICE, Contract

# Fixed options keep the output identical on every machine; datamodel-code-generator is pinned in
# pyproject.toml, and the preset name pins its defaults. The preset and the ruff target are Python 3.11, the
# floor of benchhand-contracts: a provider imports the models under its own interpreter, such as FreeCAD 1.1.4's.
DATAMODEL_CODEGEN_OPTIONS = (
    "--input-file-type",
    "jsonschema",
    "--preset",
    "standard-py311-20261123",
    "--formatters",
    "ruff-format",
    "--disable-timestamp",
    "--use-schema-description",
    "--use-field-description",
    # A schema object without additionalProperties is open; pydantic's default (ignore) would drop its
    # extra keys, so every model extends a base that keeps them. Closed objects still forbid them.
    "--base-class",
    "benchhand_contracts.base.ContractModel",
)
SOURCE_MARKER = "@@contracts-gen-source@@"
RUFF_CONFIG = 'line-length = 110\ntarget-version = "py311"\n'
KEEP_FILE_ROOTS = Path(__file__).with_name("keep_file_roots.py")


class PythonGenerationError(Exception):
    """datamodel-code-generator failed."""


def write_python(
    contracts: list[Contract], schemas_dir: Path, out_dir: Path, root_names: Mapping[str, str] | None = None
) -> None:
    """Write models for every contract into ``out_dir`` (the ``benchhand_contracts.models`` package).

    The classes take their names from the schemas in ``schemas_dir``, where each root that ``root_names`` names
    is titled with that name (``sources.write_class_named``). Each root model's JSON Schema keeps the published
    title of its contract in ``contracts``, whatever its class is called: a ``RootModel``'s root field and every
    field that copies it carry the title, and an object root's ``model_config``. A root whose class doesn't take
    its name from ``root_names``, as when the generator numbers it against a class of another file, is refused."""
    out_dir.mkdir(parents=True, exist_ok=True)
    _run_datamodel_codegen(contracts, schemas_dir, out_dir, root_names or {})
    _stamp_sources(contracts, out_dir)
    (out_dir / "__init__.py").write_text(
        f'"""Models generated from contracts/. {GENERATED_NOTICE}"""\n', encoding="utf-8"
    )


ID_PREFIX_MODULE = "_id_prefix.py"
"""The module of ``models`` that holds the ``$id`` prefix of the tree compiled."""


def write_id_prefix(id_prefix: str, out_dir: Path) -> None:
    """Write ``_id_prefix.py`` into ``out_dir``: the ``$id`` prefix of the published schemas as a constant, so
    that a runtime consumer builds the ``$id`` of a schema from the packaged contracts and never spells the prefix
    itself (``benchhand_contracts.schema_ids``)."""
    text = (
        f'"""The ``$id`` prefix of every published schema. {GENERATED_NOTICE}"""\n\n'
        f"ID_PREFIX = {json.dumps(id_prefix)}\n"
    )
    (out_dir / ID_PREFIX_MODULE).write_text(text, encoding="utf-8")


def _run_datamodel_codegen(
    contracts: list[Contract], schemas_dir: Path, out_dir: Path, root_names: Mapping[str, str]
) -> None:
    with tempfile.TemporaryDirectory(prefix="contracts-gen-") as scratch:
        # Only the schema files go in, so no other file there ever becomes a model.
        inputs = Path(scratch, "inputs")
        for contract in contracts:
            target = inputs / contract.rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(schemas_dir / contract.rel_path, target)
        # Ruff takes its settings from the config nearest the output file, so the output goes to a
        # directory with its own config: the result can't depend on where it is written.
        staged = Path(scratch, "out")
        staged.mkdir()
        Path(scratch, "ruff.toml").write_text(RUFF_CONFIG, encoding="utf-8")
        titles, metadata = Path(scratch, "titles.json"), Path(scratch, "metadata.json")
        titles.write_text(json.dumps(_root_configs(contracts)), encoding="utf-8")
        header = f"# {GENERATED_NOTICE}\n# Source: {SOURCE_MARKER}"
        # The runner keeps each contract file's own root model when another contract references the file. -P
        # leaves the runner's folder off sys.path, so contracts_gen's modules can't shadow the generator's.
        command = [sys.executable, "-P", str(KEEP_FILE_ROOTS), "--input", str(inputs), "--output"]
        command += [str(staged), *DATAMODEL_CODEGEN_OPTIONS, "--custom-file-header", header]
        command += ["--extra-template-data", str(titles), "--emit-model-metadata", str(metadata)]
        result = subprocess.run(command, cwd=scratch, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise PythonGenerationError(f"datamodel-codegen failed:\n{result.stderr}")
        _check_root_classes(contracts, root_names, json.loads(metadata.read_text(encoding="utf-8")))
        _restore_titles(staged, _renamed_titles(contracts, root_names), Path(scratch))
        shutil.copytree(staged, out_dir, dirs_exist_ok=True)


def _root_configs(contracts: list[Contract]) -> dict[str, dict[str, Any]]:
    """The ``--extra-template-data`` that puts each root's published title in an object root's ``model_config``.
    The generator writes no ``model_config`` title on a ``RootModel``, whose root field carries it instead."""
    return {
        f"{contract.rel_path}#": {"config": {"title": contract.schema["title"]}}
        for contract in contracts
        if isinstance(contract.schema.get("title"), str)
    }


def _renamed_titles(contracts: list[Contract], root_names: Mapping[str, str]) -> dict[str, str]:
    """The published title of each root that the generator read titled with its TypeSpec name, by that name."""
    renamed = {}
    for contract in contracts:
        name, title = root_names.get(contract.rel_path), contract.schema.get("title")
        if name is not None and isinstance(title, str) and title != name:
            renamed[name] = title
    return renamed


def _restore_titles(staged: Path, titles: Mapping[str, str], scratch: Path) -> None:
    """Put back each published title where the generator wrote the TypeSpec name it read as the title: a
    ``RootModel``'s root field and the fields that copy it. No ``$defs`` entry has a title of its own, and a root
    name never names a ``$defs`` class (``sources.write_class_named``), so ``title="<name>"`` is always one."""
    if not titles:
        return
    pattern = re.compile(r'\btitle="(' + "|".join(re.escape(name) for name in sorted(titles)) + r')"')
    changed = False
    for path in sorted(staged.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        restored = pattern.sub(
            lambda match: f"title={json.dumps(titles[match[1]], ensure_ascii=False)}", text
        )
        if restored != text:
            path.write_text(restored, encoding="utf-8")
            changed = True
    if changed:
        # A longer title can push a line past the limit, so the files are formatted again, as the generator did.
        command = [sys.executable, "-m", "ruff", "format", "--quiet", str(staged)]
        result = subprocess.run(command, cwd=scratch, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise PythonGenerationError(f"ruff format failed:\n{result.stderr}")


def _check_root_classes(
    contracts: list[Contract], root_names: Mapping[str, str], metadata: dict[str, Any]
) -> None:
    """Refuse a root whose generated class isn't named by ``root_names``. A local ``$defs`` name that would take
    the root's name is refused before generation; this also catches a class of another file, such as a
    referenced ``$defs`` entry, that takes the name, and the generator numbering the root (``Decision4``)."""
    classes = {model["source_ref"]: model["class_name"] for model in metadata["models"]}
    for contract in contracts:
        name = root_names.get(contract.rel_path)
        found = classes.get(f"{contract.rel_path}#")
        if name is not None and found != name:
            raise PythonGenerationError(
                f"{contract.source}: the root's Python class is {found}, not its TypeSpec name {name}; another "
                "class takes the name, so rename the root declaration"
            )


def _module_sources(contracts: list[Contract]) -> dict[str, str]:
    """Generated module path -> source path, following datamodel-codegen's file naming."""
    sources = {}
    for contract in contracts:
        sources[_module_name(contract.rel_path.removesuffix(".json")) + ".py"] = contract.source
        package = Path(contract.rel_path).parent
        while package != Path("."):
            module = _module_name(package.as_posix())
            sources.setdefault(f"{module}/__init__.py", f"contracts/{package.as_posix()}/")
            package = package.parent
    return sources


def _module_name(rel_path: str) -> str:
    """``record/bom-row.schema`` -> ``record/bom_row_schema``, as datamodel-codegen names modules."""
    return rel_path.replace(".", "_").replace("-", "_")


def _stamp_sources(contracts: list[Contract], out_dir: Path) -> None:
    sources = _module_sources(contracts)
    for path in sorted(out_dir.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if SOURCE_MARKER in text:
            source = sources.get(path.relative_to(out_dir).as_posix(), "contracts/")
            path.write_text(text.replace(SOURCE_MARKER, source), encoding="utf-8")
