# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The entity documents: one canonical JSON document per entity, ``{"schema": "benchhand.<kind>/1", "key": …,
…fields}``, at ``entities/<kind>/<key>.json`` (design-v8.7 §§2, 3; design-v4 §3, Entity JSON; contract
``store/entities``; bead bhn-gp6tx.5).

The fields are the entity's table as its project file holds it, valid or not. A value the fields can't carry, one
that isn't a table or a table holding a name the document reserves, is whole under ``raw``, so a representable but
wrong value keeps its envelope and loses nothing. A process's data has a schema id of its own: a part's
``[hints.<process>]`` is the entity ``PN/<process>``, ``benchhand.hints.<process>/1``, and a material's
``[<id>.<process>]`` nests in the material as ``{"schema": "benchhand.material.<process>/1", …}``.

A key with ``/`` becomes a path. A key that can't name a file, or whose path a folder of another entity's path
already is, can't be one document per key: it is ``save.invalid``, as a repeated id is."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

from benchhand_contracts import Finding
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.store.entities_schema import EntityKindSchema
from pydantic import TypeAdapter, ValidationError

from benchhand_core.config.lines import KeyPath
from benchhand_core.project.toml import SAVE_INVALID
from benchhand_core.record.finding import error

KIND_SCHEMAS = {
    schema.value.removeprefix("benchhand.").removesuffix("/1"): schema.value for schema in EntityKindSchema
}
"""Each entity kind but hints, with its schema id, as the contract lists them."""
HINTS = "hints"
KINDS = (*KIND_SCHEMAS, HINTS)
"""Every entity kind, each the folder of its documents below ``entities/``."""

_RESERVED = frozenset({"schema", "key", "raw"})
"""The names every entity document holds besides its fields."""
_NESTED_RESERVED = frozenset({"schema", "raw"})
_PROCESS_ID = TypeAdapter(Annotated[str, *PartFile.model_fields["process"].metadata])
"""A process id, as a part's process names one (contract project/part, ProjectProcessId)."""


@dataclass(frozen=True)
class Entity:
    """One entity: its kind, its key and its document, which ``path`` names below ``entities/``."""

    kind: str
    key: str
    document: dict[str, Any]

    @property
    def path(self) -> str:
        return f"{self.kind}/{self.key}.json"


def envelope(kind: str, key: str, value: Any, **beside: Any) -> dict[str, Any]:
    """The document of the ``kind`` entity ``key`` whose table is ``value``: its fields when ``value`` is a table
    that holds no reserved name, else ``value`` whole as ``raw``. ``beside`` are the kind's own names, ``order`` for
    a stage and ``body`` for a decision, which the document holds either way."""
    head = {"schema": KIND_SCHEMAS[kind], "key": key, **beside}
    if isinstance(value, dict) and (_RESERVED | beside.keys()).isdisjoint(value):
        return value | head
    return head | {"raw": value}


def hints(key: str, process: str, value: Any) -> dict[str, Any]:
    """The hints entity ``PN/<process>``, typed by its process's schema id."""
    head = {"schema": f"benchhand.hints.{process}/1", "key": key}
    if isinstance(value, dict) and _RESERVED.isdisjoint(value):
        return value | head
    return head | {"raw": value}


def parameter(key: str, value: Any) -> dict[str, Any]:
    """A parameter: the long form's table as its fields, a short form as ``value``. ``r = 80`` and ``r = {value =
    80}`` are one entity, a value with no range."""
    if isinstance(value, dict):
        return envelope("parameter", key, value)
    return {"schema": KIND_SCHEMAS["parameter"], "key": key, "value": value}


def input_binding(key: str, value: Any) -> dict[str, Any]:
    """An input binding, ``input`` holding the ``[build.inputs]`` name the parameter binds, as the file holds it."""
    return {"schema": KIND_SCHEMAS["input"], "key": key, "input": value}


def material(key: str, value: Any) -> dict[str, Any]:
    """A material, each table it holds under a process id nested with that process's schema id."""
    if isinstance(value, dict) and _RESERVED.isdisjoint(value):
        value = {name: _process_table(name, entry) for name, entry in value.items()}
    return envelope("material", key, value)


def is_process_id(name: str) -> bool:
    """Whether ``name`` is a process id, which a process schema id holds."""
    try:
        _PROCESS_ID.validate_python(name)
    except ValidationError:
        return False
    return True


def _process_table(name: str, value: Any) -> Any:
    if not (isinstance(value, dict) and is_process_id(name)):
        return value
    schema = {"schema": f"benchhand.material.{name}/1"}
    return value | schema if _NESTED_RESERVED.isdisjoint(value) else schema | {"raw": value}


def key_refusal(key: str) -> str | None:
    """Why ``key`` can't name a document's path, or ``None``: a segment that is empty, ``.``, ``..`` or ``.git`` in
    any case, or a NUL, which no git tree entry can hold."""
    for segment in key.split("/"):
        if segment in ("", ".", "..") or segment.casefold() == ".git":
            return f"has the path segment {segment!r}, which can't name a file"
        if "\0" in segment:
            return "holds a NUL, which can't name a file"
    return None


Locate = Callable[[str, KeyPath], int | None]
"""The line of a project file that names a key path, or ``None``."""


class Collector:
    """The entities by path, and a ``save.invalid`` finding at each place that repeats a kind's key or gives a key
    that can't be a path."""

    def __init__(self, locate: Locate) -> None:
        self.locate = locate
        self.entities: dict[str, Entity] = {}
        self.refusals: list[Finding] = []
        self._origins: dict[str, str] = {}

    def add(self, entity: Entity, path: str, keys: KeyPath) -> None:
        """Keep ``entity``, which the project file ``path`` defines at ``keys``."""
        refusal = key_refusal(entity.key)
        if refusal is not None:
            message = f"{path} gives the {entity.kind} key {entity.key!r}, which {refusal}, so it can't be a document"
            self.refuse(path, keys, message, subject=entity.key)
            return
        first = self._origins.setdefault(entity.path, path)
        if entity.path in self.entities:
            message = (
                f"{path} defines {entity.kind} entity {entity.key} again (first in {first}), "
                "so it can't be one document"
            )
            self.refuse(path, keys, message, subject=entity.key)
            return
        self.entities[entity.path] = entity

    def refuse(self, path: str, keys: KeyPath, message: str, *, subject: str | None = None) -> None:
        self.refusals.append(
            error(SAVE_INVALID, path, message, line=self.locate(path, keys), subject=subject)
        )

    def check_folders(self) -> None:
        """Refuse each entity whose document's path is a folder of another's: ``a.json/b`` beside ``a``."""
        for path, entity in sorted(self.entities.items()):
            parts = path.split("/")
            for end in range(2, len(parts)):
                folder = "/".join(parts[:end])
                if folder in self.entities:
                    message = (
                        f"the {entity.kind} key {entity.key!r} needs the folder {folder}, which is the document "
                        f"of {self.entities[folder].key!r}, so it can't be a document"
                    )
                    self.refusals.append(
                        error(SAVE_INVALID, self._origins[path], message, subject=entity.key)
                    )
                    break


__all__ = [
    "HINTS",
    "KINDS",
    "KIND_SCHEMAS",
    "Collector",
    "Entity",
    "envelope",
    "hints",
    "input_binding",
    "is_process_id",
    "key_refusal",
    "material",
    "parameter",
]
