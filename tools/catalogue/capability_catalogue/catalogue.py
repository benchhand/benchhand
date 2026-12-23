# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Loading the catalogue: its YAML files, validated against capabilities.schema.json."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema
import yaml
from referencing import Registry, Resource

SCHEMA_FILE = Path(__file__).with_name("capabilities.schema.json")
SCHEMAS_DIR = "packages/benchhand-contracts/src/benchhand_contracts/schemas"
"""The published contract schemas, relative to the repository root."""
_REPO_ROOT = Path(__file__).resolve().parents[3]
LIST_KEYS = ("doc_corrections", "open_questions", "capabilities", "tools", "cli", "prototype_commands")
"""The top-level lists of the catalogue; each area file holds some of them."""
ORDER_FILE = "_order.yaml"
ORDER_FIELDS = {"capabilities": "id", "cli": "name", "prototype_commands": "command"}
"""The lists whose order shows on the page and are not sorted there, and the field that names an entry."""
PHASE_OPEN = "no phase"
"""How a null phase is shown."""


class CatalogueError(Exception):
    """The catalogue has problems; the message lists them all."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Catalogue:
    """The catalogue's lists, as the schema shapes them, with the indexes the checks and the page use."""

    data: dict[str, Any]

    @property
    def capabilities(self) -> list[dict[str, Any]]:
        return self.data["capabilities"]

    @property
    def tools(self) -> list[dict[str, Any]]:
        return self.data["tools"]

    @property
    def cli(self) -> list[dict[str, Any]]:
        return self.data["cli"]

    @property
    def prototype_commands(self) -> list[dict[str, Any]]:
        return self.data["prototype_commands"]

    @property
    def open_questions(self) -> list[dict[str, Any]]:
        return self.data["open_questions"]

    @property
    def doc_corrections(self) -> list[dict[str, Any]]:
        return self.data["doc_corrections"]

    def capability(self, capability_id: str) -> dict[str, Any]:
        return next(item for item in self.capabilities if item["id"] == capability_id)

    def tools_of(self, capability_id: str) -> list[dict[str, Any]]:
        return [tool for tool in self.tools if tool["capability"] == capability_id]

    def cli_of(self, capability_id: str) -> list[dict[str, Any]]:
        return [command for command in self.cli if command["capability"] == capability_id]


def read_catalogue(path: Path) -> tuple[dict[str, Any], dict[str, list[tuple[Path, int]]]]:
    """The catalogue at ``path``, a folder of area files (see ``_read_folder``) or one YAML file, read and merged but
    not checked against the schema, with the lists ``_order.yaml`` names in its order."""
    data, order, origins = _read(path)
    return _ordered(data, order), origins


def _read(path: Path) -> tuple[dict[str, Any], dict[str, list[str]], dict[str, list[tuple[Path, int]]]]:
    """The merged data in the order read, the order file's lists, and, per list, the file and index in it of each
    entry, for the error messages."""
    origins: dict[str, list[tuple[Path, int]]] = {}
    if path.is_dir():
        data, order, problems = _read_folder(path, origins)
    else:
        data, order, problems = _read_file(path), {}, []
    if problems or not isinstance(data, dict):
        raise CatalogueError(problems or [f"{path}: the top level is not a mapping"])
    return data, order, origins


def load_catalogue(path: Path) -> Catalogue:
    """Read the catalogue at ``path`` (see ``read_catalogue``) and validate it against the schema; every schema
    violation is reported at once."""
    data, order, origins = _read(path)
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(
        schema, registry=_contract_registry(), format_checker=jsonschema.FormatChecker()
    )
    problems = [
        _problem(path, list(error.absolute_path), error.message, origins)
        for error in sorted(validator.iter_errors(data), key=lambda error: list(error.absolute_path))
    ]
    if problems:
        raise CatalogueError(problems)
    return Catalogue(_ordered(data, order))


def _problem(path: Path, pointer: list[Any], message: str, origins: dict[str, list[tuple[Path, int]]]) -> str:
    """One schema violation: in a folder, the area file and the entry's index in that file, not in the merged list."""
    if len(pointer) > 1 and pointer[0] in origins and pointer[1] < len(origins[pointer[0]]):
        path, pointer = (
            origins[pointer[0]][pointer[1]][0],
            [pointer[0], origins[pointer[0]][pointer[1]][1], *pointer[2:]],
        )
    return f"{path}: /{'/'.join(str(part) for part in pointer)}: {message}"


def _read_file(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise CatalogueError([f"{path}: not valid YAML: {error}"]) from error


def _read_folder(
    folder: Path, origins: dict[str, list[tuple[Path, int]]]
) -> tuple[dict[str, Any], dict[str, list[str]], list[str]]:
    """The merge of the area files of ``folder``, in file-name order, and the order file's lists.

    Each ``*.yaml`` file holds some of the catalogue's top-level lists (``capabilities``, ``tools``, ...), which are
    concatenated, and ``contract_base`` where one file names it (two files that disagree are a problem). The file
    ``_order.yaml`` is no area: it holds the legacy order of the page, see ``_ordered``. ``origins`` receives, per
    list, the file and index of each merged entry."""
    merged: dict[str, Any] = {}
    problems: list[str] = []
    order: dict[str, list[str]] = {}
    for file in sorted(folder.glob("*.yaml")):
        part = _read_file(file)
        if file.name == ORDER_FILE:
            order = part or {}
        elif part is not None and not isinstance(part, dict):
            problems.append(f"{file}: the top level is not a mapping")
        else:
            problems += _merge_area(file, part or {}, merged, origins)
    return merged, order, problems


def _merge_area(
    file: Path, part: dict[str, Any], merged: dict[str, Any], origins: dict[str, list[tuple[Path, int]]]
) -> list[str]:
    problems: list[str] = []
    for key, value in part.items():
        if key in LIST_KEYS and isinstance(value, list):
            merged.setdefault(key, []).extend(value)
            origins.setdefault(key, []).extend((file, index) for index in range(len(value)))
        elif key == "contract_base" and merged.setdefault(key, value) == value:
            continue
        else:
            problems.append(
                f"{file}: /{key}: not a catalogue list, or named in two files with different values"
            )
    return problems


def _ordered(data: dict[str, Any], order: dict[str, list[str]]) -> dict[str, Any]:
    """``data`` with each list ``_order.yaml`` names sorted by it: the listed entries first, in its order, then the
    rest in the order read. A name it lists that no entry has is ignored."""
    ordered = dict(data)
    for key, field in ORDER_FIELDS.items():
        rank = {name: index for index, name in enumerate(order.get(key, []))}
        if rank and isinstance(data.get(key), list):
            ordered[key] = sorted(data[key], key=lambda item: rank.get(_name(item, field), len(rank)))
    return ordered


def _name(item: Any, field: str) -> Any:
    """The entry's name, or nothing for an entry the schema will refuse."""
    return item.get(field) if isinstance(item, dict) else None


def _contract_registry() -> Registry:
    """The published contract schemas by ``$id``: the catalogue schema takes the tool/descriptor vocabularies
    (access, stage-gate class, execution mode) by ``$ref`` (spec 011, research R12)."""
    resources = []
    for path in sorted((_REPO_ROOT / SCHEMAS_DIR).rglob("*.schema.json")):
        contents = json.loads(path.read_text(encoding="utf-8"))
        resources.append((contents["$id"], Resource.from_contents(contents)))
    return Registry().with_resources(resources)


def phase_label(phase: int | None) -> str:
    return PHASE_OPEN if phase is None else f"P{phase}"
