# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a record value may hold to be written or built, though the record reads a longer one (beads ``bhn-lryp0``,
``bhn-dgnlw``, ``bhn-t79h8``, ``bhn-6xr6s``, ``bhn-vj7aq``; ``docs/phases/limits-audit.md``).

A build output holds some record values to a fixed length: a subassembly, occurrence or joint id is a tree key and a
FreeCAD entity id of 64 characters, a subassembly title a STEP label of 200, a material id a plate's material of 128,
a machine id the front of a plate name of 64, and a part's parameters and inputs the kernel request's 128-character
names, 1,000 parameters, 1,000 numbers of a vector and 64 inputs. The contracts don't hold a record to them: a
contract bound is enforced where the record loads, and a project with a value past it then can't be opened, so
``record.edit`` can't fix it. The record is read as it is, and these bounds are judged where a value is written or
used:

- the ``schema`` save check, which gives one failing finding for each value;
- ``record.edit``, which refuses an edit that adds a value past a bound or makes one worse, and lets through an edit
  that leaves a value already past it or shortens it (a rename to an id past the bound is a new value);
- the build's planning, which refuses before anything is dispatched.

A save check or an edit gives ``record.over_limit``. A build stops with ``build.request_invalid`` instead, the code its
refusals of a part's request already carry. Each finding names the field, the limit and the size of the value."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from itertools import islice
from typing import Any, Final

from benchhand_core.project.assembly import is_assembly_file
from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.load import MATERIALS_FILE, part_file
from benchhand_core.record.finding import Finding, error, pointer

__all__ = [
    "ENTITY_ID_MAX",
    "INPUTS_MAX",
    "MOST_PER_FILE",
    "MACHINE_ID_MAX",
    "MATERIAL_ID_MAX",
    "OVER_LIMIT",
    "PARAMETERS_MAX",
    "PARAMETER_NAME_MAX",
    "SUBASSEMBLY_TITLE_MAX",
    "VECTOR_MAX",
    "Overrun",
    "file_overruns",
    "record_overruns",
    "request_overruns",
    "worsened",
]

OVER_LIMIT: Final = "record.over_limit"
CONFIG_FILE: Final = "benchhand.toml"

ENTITY_ID_MAX: Final = 64
"""The most characters of a subassembly, occurrence or joint id: ``CadAppEntityId`` and the export tree's node key
(``KernelSlug``)."""
SUBASSEMBLY_TITLE_MAX: Final = 200
"""The most characters of a subassembly title: the export tree's node label (``KernelLabel``)."""
MATERIAL_ID_MAX: Final = 128
"""The most characters of a material id: a plate's material (``KernelExportPlate``)."""
MACHINE_ID_MAX: Final = 64
"""The most characters of a machine id: the front of a plate's name, ``<machine id>-<n>`` (``KernelPlateName``)."""
PARAMETER_NAME_MAX: Final = 128
"""The most characters of a parameter name, and of the model parameter an input binds: ``KernelParameterName``."""
PARAMETERS_MAX: Final = 1000
"""The most parameters of a part's request."""
VECTOR_MAX: Final = 1000
"""The most numbers of one vector parameter."""
INPUTS_MAX: Final = 64
"""The most input bindings of a part's request."""

MOST_PER_FILE: Final = 20
"""The most overruns of one file a check or a build reports, so a file with thousands of long names gives a bounded
list: the first ones, and the file's refusal stands."""

_POINTER_KEY_MAX: Final = 256
"""The most characters of a key that a finding's pointer holds; a longer key is named by the table that holds it."""
_SHOWN: Final = 40
"""The most characters of a value a message quotes."""


@dataclass(frozen=True)
class Overrun:
    """One value past what a build output holds: ``field`` is what it is, ``at`` its JSON pointer in the file (for a
    key past ``_POINTER_KEY_MAX`` characters, the table's, so a pointer stays short) and ``key`` the exact key of a
    value that is a table's key or lies under one: the identity an edit compares by, where ``at`` can be shared."""

    path: str
    at: str
    field: str
    limit: int
    size: int
    unit: str = "characters"
    value: str | None = None
    key: str | None = None

    @property
    def message(self) -> str:
        named = f" {_shown(self.value)!r}" if self.value is not None else ""
        return (
            f"{self.path} {self.at}: the {self.field}{named} has {self.size} {self.unit}, and at most "
            f"{self.limit} can be written or built (a longer one is read, but no build output holds it)"
        )

    def as_finding(self, subject: str | None = None) -> Finding:
        """``record.over_limit``, for a check or an edit."""
        return error(OVER_LIMIT, self.path, self.message, pointer=self.at, subject=subject)

    def as_refusal(self, subject: str | None = None, rest: str = "") -> Finding:
        """``build.request_invalid``, for a build that stops at it before it asks a part."""
        return error(
            "build.request_invalid", self.path, self.message + rest, pointer=self.at, subject=subject
        )


def _shown(value: str) -> str:
    return value if len(value) <= _SHOWN else value[:_SHOWN] + "…"


def file_overruns(path: str, document: Any, *, requests: bool = True) -> Iterator[Overrun]:
    """Each value of the parsed project file ``path`` that is past a bound. A file with no bound gives none. A part's
    request fields (parameters and inputs) are left out with ``requests`` false: the build refuses those part by part."""
    if not isinstance(document, Mapping):
        return
    if is_assembly_file(path):
        yield from _assembly(path, document)
    elif path == MATERIALS_FILE:
        yield from _keys(path, (), document, "material id", MATERIAL_ID_MAX)
    elif path == CONFIG_FILE:
        yield from _machines(path, document)
    elif path.startswith("parts/") and path.endswith("/part.toml"):
        yield from _part(path, document, requests)


def request_overruns(pn: str, document: Any) -> Iterator[Overrun]:
    """Each value of part ``pn``'s ``part.toml`` that its kernel request can't hold: the build refuses the part
    with them before it sends anything."""
    if isinstance(document, Mapping):
        yield from _request(part_file(pn), document)


def record_overruns(project: LoadedProject, *, requests: bool = True) -> Iterator[tuple[Overrun, str | None]]:
    """Each overrun of the loaded ``project``, at most ``MOST_PER_FILE`` of a file, with the part number a part's
    is about (``None`` for another file). The record was read with them, so the project opens."""
    assembly = project.assembly
    files: list[tuple[str, Any, str | None]] = [
        (path, document, None)
        for path, document in (assembly.documents or {assembly.path: assembly.document or {}}).items()
    ]
    files.extend((part_file(pn), part.document, pn) for pn, part in project.parts.items())
    files.append((project.materials.path, project.materials.document, None))
    files.append((project.settings.path, project.settings.document, None))
    for path, document, subject in files:
        for each in islice(file_overruns(path, document, requests=requests), MOST_PER_FILE):
            yield each, subject


def worsened(now: list[Overrun], before: list[Overrun]) -> list[Overrun]:
    """The overruns of ``now`` that an edit adds: one at a place that was within its bound, or one that is longer
    than it was. A value already past its bound that the edit leaves or shortens isn't the edit's. An id is its own
    place, so a rename to another id past the bound is an overrun the edit adds."""
    held = {(each.at, each.field, each.key): each.size for each in before}
    return [each for each in now if each.size > held.get((each.at, each.field, each.key), 0)]


def _assembly(path: str, document: Mapping[str, Any]) -> Iterator[Overrun]:
    for table, what in (
        ("subassembly", "subassembly id"),
        ("occurrence", "occurrence id"),
        ("joint", "joint id"),
    ):
        yield from _keys(path, (table,), document.get(table), what, ENTITY_ID_MAX)
    subassemblies = document.get("subassembly")
    for key, each in subassemblies.items() if isinstance(subassemblies, Mapping) else ():
        title = each.get("title") if isinstance(each, Mapping) else None
        if isinstance(title, str) and len(title) > SUBASSEMBLY_TITLE_MAX:
            at = _at(("subassembly",), str(key), "title")
            yield Overrun(path, at, "subassembly title", SUBASSEMBLY_TITLE_MAX, len(title), key=str(key))


def _part(path: str, document: Mapping[str, Any], requests: bool) -> Iterator[Overrun]:
    if requests:
        yield from _request(path, document)
    material = document.get("material")
    if isinstance(material, str) and len(material) > MATERIAL_ID_MAX:
        yield Overrun(
            path, pointer("material"), "material id", MATERIAL_ID_MAX, len(material), value=material
        )


def _request(path: str, document: Mapping[str, Any]) -> Iterator[Overrun]:
    parameters = document.get("parameters")
    if isinstance(parameters, Mapping):
        if len(parameters) > PARAMETERS_MAX:
            yield Overrun(
                path, pointer("parameters"), "count of parameters", PARAMETERS_MAX, len(parameters), "entries"
            )
        yield from _keys(path, ("parameters",), parameters, "parameter name", PARAMETER_NAME_MAX)
        for name, value in parameters.items():
            if isinstance(value, list) and len(value) > VECTOR_MAX:
                at = _at(("parameters",), str(name))
                yield Overrun(path, at, "vector parameter", VECTOR_MAX, len(value), "numbers", key=str(name))
    inputs = document.get("inputs")
    if isinstance(inputs, Mapping):
        if len(inputs) > INPUTS_MAX:
            yield Overrun(path, pointer("inputs"), "count of inputs", INPUTS_MAX, len(inputs), "entries")
        yield from _keys(path, ("inputs",), inputs, "input's model parameter", PARAMETER_NAME_MAX)


def _machines(path: str, document: Mapping[str, Any]) -> Iterator[Overrun]:
    machines = document.get("machines")
    for process, machine in machines.items() if isinstance(machines, Mapping) else ():
        if isinstance(machine, str) and len(machine) > MACHINE_ID_MAX:
            at = pointer("machines", str(process))
            yield Overrun(path, at, "machine id", MACHINE_ID_MAX, len(machine), value=machine)


def _keys(path: str, under: tuple[str, ...], table: Any, what: str, limit: int) -> Iterator[Overrun]:
    """Each key of ``table`` past ``limit`` characters."""
    for key in table if isinstance(table, Mapping) else ():
        if isinstance(key, str) and len(key) > limit:
            yield Overrun(path, _at(under, key), what, limit, len(key), value=key, key=key)


def _at(under: tuple[str, ...], key: str, *rest: str) -> str:
    """The pointer of ``key`` below ``under``, then ``rest``. A key of a megabyte isn't echoed in a pointer: a finding
    names the table that holds it, and the overrun's ``key`` tells one from another."""
    return pointer(*under, key, *rest) if len(key) <= _POINTER_KEY_MAX else pointer(*under)
