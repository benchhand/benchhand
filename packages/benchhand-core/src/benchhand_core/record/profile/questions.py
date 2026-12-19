# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project-start questions and the one function that decides which apply (spec 005, FR-001, FR-004, FR-010 and
FR-087; research R12).

`QUESTIONS` holds the prototype's questions in its order and wording, less the approval question, which now belongs
to the gate policy (FR-001). Two keep a changed wording:

- the fifth loses its offer to wait for a test print, since a test print is no way to pass a gate (IR-171, FR-010);
- the storage question asks spec 003's three-value choice, `storage.sealed_binaries`, in place of the yes or no that
  filled `flow.profile.storage_results_in_git` (FR-087).

Each question names the record fields its answer fills, as JSON pointers from the product record's root. A field's
default and its choices come from the product contract's schema, never from a copy here (research R12). The printer
question fills no product field: its answer goes to the capability profile.

`applicable(product, parts)` is the one applicability function, which recording and the check both call (FR-004). It
takes the product and part documents as parsed, and reads a value of the wrong shape as absent."""

from __future__ import annotations

import copy
import dataclasses
import functools
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from urllib.parse import urljoin

from benchhand_contracts import schema_at

PRODUCT_SCHEMA_ID = "https://benchhand.github.io/benchhand/contracts/record/product.schema.json"
FDM = "fdm"


class Applies(StrEnum):
    """When a question or a field applies."""

    ALWAYS = "always"
    FDM = "fdm"
    """Only when the product plans an FDM process."""
    PRINT_IN_PLACE = "print_in_place"
    """Only while the product plans FDM and its profile offers print-in-place."""


@dataclass(frozen=True)
class Field:
    """A record field a question's answer fills: its JSON pointer from the product record's root, and when it
    applies."""

    pointer: str
    applies: Applies = Applies.ALWAYS

    @property
    def asked_key(self) -> str:
        """The key of the field in `flow.profile.asked`: its pointer below `flow.profile`, and for a field outside
        it (the storage answer), its pointer from the root without the leading slash."""
        return self.pointer.removeprefix("/flow/profile/").removeprefix("/")

    @property
    def default(self) -> Any:
        """The default the product schema gives the field."""
        return schema_default(self.pointer)

    @property
    def choices(self) -> tuple[Any, ...] | None:
        """The values the product schema's `enum` lists for the field, or None when it lists none."""
        values = _field_schema(self.pointer)[1].get("enum")
        return tuple(values) if isinstance(values, list) else None


@dataclass(frozen=True)
class Question:
    """One project-start question: its number, its wording, the fields its answer fills and when it applies."""

    number: int
    text: str
    fields: tuple[Field, ...]
    applies: Applies = Applies.ALWAYS


def _fdm(name: str, applies: Applies = Applies.FDM) -> Field:
    return Field(f"/flow/profile/processes/fdm/{name}", applies)


QUESTIONS: tuple[Question, ...] = (
    Question(
        1,
        "Must any part carry a load where breaking or bending would matter? Should I simulate it?",
        (Field("/flow/profile/fea"),),
    ),
    Question(
        2,
        "Which fits must not jam or rattle with real, imperfect parts: only the critical ones, all of them, or none?",
        (Field("/flow/profile/stack_up"),),
    ),
    Question(
        3,
        "How much review before release: full, a quick re-check of retainers, mounts and walls, or none?",
        (Field("/flow/profile/critique"),),
    ),
    Question(4, "Which printer, nozzle and filament? What is the bed size?", (), Applies.FDM),
    Question(
        5,
        "Are supports allowed, or must parts print support-free? Do you know your overhang, bridge, thinnest-wall "
        "and smallest-feature limits?",
        tuple(
            _fdm(name)
            for name in ("supports", "overhang_deg", "bridge_mm", "min_wall_mm", "min_feature_mm", "warp")
        ),
        Applies.FDM,
    ),
    Question(
        6,
        "Will you pick the print orientation, or should I propose options? Which faces must stay clean?",
        (_fdm("orientation"), _fdm("cosmetic_faces")),
        Applies.FDM,
    ),
    Question(
        7,
        "Would you like hinges or joints printed already assembled where that fits?",
        (
            _fdm("print_in_place"),
            _fdm("pip_clearance_mm/xy", Applies.PRINT_IN_PLACE),
            _fdm("pip_clearance_mm/z", Applies.PRINT_IN_PLACE),
        ),
        Applies.FDM,
    ),
    Question(
        8,
        "How should sealed generated binaries (STEP, GLB, renders) be tracked: out of git, in Git LFS, or in plain git?",
        (Field("/storage/sealed_binaries"),),
    ),
)


def applicable(product: Any, parts: Any) -> tuple[Question, ...]:
    """The questions that apply to `product` with its part documents `parts` (PN to document, or a list), each with
    only the fields that apply. The FDM questions apply only when the product plans an FDM process, and the
    print-in-place clearances only while its profile offers print-in-place (FR-004)."""
    held = {Applies.ALWAYS}
    if fdm_planned(product, parts):
        held.add(Applies.FDM)
        if print_in_place_offered(product):
            held.add(Applies.PRINT_IN_PLACE)
    return tuple(
        dataclasses.replace(
            question, fields=tuple(field for field in question.fields if field.applies in held)
        )
        for question in QUESTIONS
        if question.applies in held
    )


def fdm_planned(product: Any, parts: Any) -> bool:
    """Whether the product plans FDM: at intent in `manufacturing.processes`, as a part's process, or as the kind of
    an operation on a part's route."""
    if FDM in _list(_at(product, "manufacturing", "processes")):
        return True
    documents = (
        parts.values() if isinstance(parts, Mapping) else parts if isinstance(parts, list | tuple) else ()
    )
    return any(_part_plans_fdm(part) for part in documents)


def print_in_place_offered(product: Any) -> bool:
    """Whether the product's profile offers print-in-place: only an explicit `true` does."""
    return _at(product, "flow", "profile", "processes", FDM, "print_in_place") is True


def schema_default(pointer: str) -> Any:
    """The default the product schema gives the field at `pointer`: its `default`, or, for an object without one,
    the defaults of its properties (the FEA setting's `enabled` and `mode`). A field without either raises
    `LookupError`, so a missing default is never guessed."""
    declared, found = _field_schema(pointer)
    if "default" in declared:
        return copy.deepcopy(declared["default"])
    if "default" in found:
        return copy.deepcopy(found["default"])
    defaults = {
        name: copy.deepcopy(schema["default"])
        for name, schema in found.get("properties", {}).items()
        if isinstance(schema, dict) and "default" in schema
    }
    if not defaults:
        raise LookupError(f"the product schema gives {pointer} no default")
    return defaults


@functools.cache
def _field_schema(pointer: str) -> tuple[Any, Any]:
    """The product schema of the field at `pointer` as its parent declares it, and with its `$ref` followed. A
    `default` beside the `$ref` is the field's own."""
    base, node = PRODUCT_SCHEMA_ID, schema_at(PRODUCT_SCHEMA_ID)
    for key in pointer.split("/")[1:]:
        base, node = _followed(base, node)
        node = node["properties"][key]
    return node, _followed(base, node)[1]


def _followed(base: str, node: Any) -> tuple[str, Any]:
    while isinstance(node, dict) and "$ref" in node:
        target = urljoin(base, node["$ref"])
        base, node = target.partition("#")[0], schema_at(target)
    return base, node


def _part_plans_fdm(part: Any) -> bool:
    if _at(part, "process") == FDM:
        return True
    return any(_at(operation, "kind") == FDM for operation in _list(_at(part, "intent", "route")))


def _at(node: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(node, Mapping):
            return None
        node = node.get(key)
    return node


def _list(value: Any) -> Iterator[Any]:
    return iter(value) if isinstance(value, list) else iter(())
