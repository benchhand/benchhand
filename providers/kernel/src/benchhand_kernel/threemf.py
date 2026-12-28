# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The 3MF writer and reader of the kernel providers (spec 016, FR-029, FR-031 to FR-033; research R6; CAD D-42).

Kernel-free, on the standard library only (``zipfile``, ``xml``): it takes triangles, not shapes. ``dumps`` writes
one part as a 3MF package:

- three entries in a fixed order, ``[Content_Types].xml``, ``_rels/.rels`` and ``3D/3dmodel.model``, stored, dated
  1 January 1980 and written with fixed attributes, so two writes of one mesh are byte-identical (SC-005);
- the 3MF core specification in millimetres, with one object and one build item, placed by a transform when one is
  given, and no extension;
- every float with six decimals and no negative zero, which the schema's ``ST_Number`` takes, and no triangle that
  those six decimals flatten: a triangle whose written corners coincide or lie on one line is refused, so the mesh the
  export check reads back is the mesh that was checked;
- the part's name and material as data: escaped as XML, a carriage return as a character reference so it reads back
  as itself, and refused when they hold a character XML 1.0 can't carry;
- a colour as a ``basematerials`` group the object points at (``pid``, ``pindex``), as ``#RRGGBBAA``, and a material
  as the model's ``benchhand:material`` metadata.

``dumps_plate`` writes a print plate the same way (M6.6a): one object per item, each named for its part, and one
build item each, placed by its transform, with no colour.

``read`` is the other half of the export check (FR-033): it opens a package, refuses one that breaks the structure
above, and gives the mesh back, so the check can hold the 3MF's triangles against the STL's. It refuses a document
type declaration and an extra entry, and it reads the package once, within ``MAX_PACKAGE_BYTES`` unpacked."""

from __future__ import annotations

import io
import math
import re
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from xml.etree import ElementTree
from xml.sax.saxutils import escape, quoteattr

CORE_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
BENCHHAND_NS = "https://github.com/benchhand/benchhand/ns/3mf/2026"
METADATA_MATERIAL = "benchhand:material"
CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
RELATIONSHIPS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
MODEL_CONTENT_TYPE = "application/vnd.ms-package.3dmanufacturing-3dmodel+xml"
RELATIONSHIP_TYPE = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"
CONTENT_TYPES_PART = "[Content_Types].xml"
RELATIONSHIPS_PART = "_rels/.rels"
MODEL_PART = "3D/3dmodel.model"
ENTRIES = (CONTENT_TYPES_PART, RELATIONSHIPS_PART, MODEL_PART)
"""The package's entries, in the order they are written."""
MAX_PACKAGE_BYTES = 1 << 30
"""The most a package may unpack to when ``read`` opens it: 1 GiB, the bound on any one file a provider handles."""
MAX_RESOURCE_ID = 2147483647
"""The largest resource id the schema's ``ST_ResourceID`` allows."""
TRANSFORM_NUMBERS = 12
"""The numbers of a build item's ``transform``: a 3 by 3 matrix, row by row, then the translation."""
_DATE = (1980, 1, 1, 0, 0, 0)
_UNIX_FILE_MODE = 0o644 << 16
_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}\Z")
_DISPLAY_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?\Z")
"""Matched from the start; ``\\Z`` and not ``$``, which also matches before a final newline."""
_TEXT_ENTITIES = {"\r": "&#13;"}
"""XML reads a raw carriage return back as a newline, so text writes it as a character reference."""
_XML_FORBIDDEN = re.compile("[^\t\n\r -\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
"""What XML 1.0 can't carry in text: a control character, a lone surrogate, U+FFFE and U+FFFF."""
_PREAMBLE = '<?xml version="1.0" encoding="UTF-8"?>\n'

Vertex = tuple[float, float, float]
Triangle = tuple[int, int, int]


class ThreeMFError(ValueError):
    """A mesh or text the writer won't write, or a package the reader won't accept."""


@dataclass(frozen=True)
class MeshObject:
    """An object of a package: its resource id, name, mesh and the colour its ``basematerials`` entry gives, as
    ``#RRGGBBAA``, or None."""

    id: int
    name: str | None
    vertices: list[Vertex]
    triangles: list[Triangle]
    color: str | None


@dataclass(frozen=True)
class BuildItem:
    """A build item: the object it places and its transform as written, or None for the identity."""

    objectid: int
    transform: str | None


@dataclass(frozen=True)
class Model:
    """What ``read`` finds in a package."""

    unit: str
    metadata: dict[str, str]
    objects: list[MeshObject] = field(default_factory=list)
    build: list[BuildItem] = field(default_factory=list)


def _text(value: str, what: str) -> str:
    if not value:
        raise ThreeMFError(f"the {what} is empty")
    if _XML_FORBIDDEN.search(value):
        raise ThreeMFError(f"the {what} holds a character that XML 1.0 can't carry")
    return value


def _number(value: float) -> str:
    if not math.isfinite(value):
        raise ThreeMFError(f"a coordinate is {value}, not a finite number")
    text = f"{value:.6f}"
    return text[1:] if text.startswith("-") and float(text) == 0.0 else text


def _display_colour(color: str) -> str:
    if not _COLOUR.match(color):
        raise ThreeMFError(f"the colour {color!r} isn't #RRGGBB")
    return f"{color.upper()}FF"


def _flat(points: Sequence[tuple[int, int, int]], triangle: Sequence[int]) -> bool:
    """Whether the triangle's corners, in units of the last written decimal, coincide or lie on one line: exactly,
    as integers."""
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = (points[index] for index in triangle)
    ux, uy, uz, vx, vy, vz = bx - ax, by - ay, bz - az, cx - ax, cy - ay, cz - az
    return (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx) == (0, 0, 0)


def _written(
    vertices: Sequence[Sequence[float]], triangles: Sequence[Sequence[int]]
) -> list[tuple[str, ...]]:
    """Each vertex's coordinates as they are written, after refusing a triangle the writing flattens."""
    written = [tuple(_number(value) for value in vertex) for vertex in vertices]
    points = [tuple(int(text.replace(".", "")) for text in vertex) for vertex in written]
    for triangle in triangles:
        if _flat(points, triangle):  # type: ignore[arg-type]
            raise ThreeMFError(
                f"the triangle {tuple(triangle)} has no area once its corners are written with six decimals"
            )
    return written


def _checked_mesh(vertices: Sequence[Sequence[float]], triangles: Sequence[Sequence[int]]) -> None:
    if len(vertices) < 3 or not triangles:
        raise ThreeMFError("a mesh needs at least 3 vertices and 1 triangle")
    if any(len(vertex) != 3 for vertex in vertices):
        raise ThreeMFError("a vertex has three coordinates")
    for triangle in triangles:
        if len(triangle) != 3 or len(set(triangle)) != 3:
            raise ThreeMFError(f"the triangle {tuple(triangle)} doesn't have three different vertices")
        if any(not 0 <= index < len(vertices) for index in triangle):
            raise ThreeMFError(
                f"the triangle {tuple(triangle)} names a vertex past the {len(vertices)} given"
            )


@dataclass(frozen=True)
class _Item:
    """What ``dumps`` writes beside the mesh: the object's name, its material and colour, and the build item's
    transform as written, or None."""

    name: str
    material: str | None
    color: str | None
    transform: str | None


def _model_xml(vertices: Sequence[Sequence[str]], triangles: Sequence[Sequence[int]], item: _Item) -> str:
    name, material, color = item.name, item.material, item.color
    object_id = 2 if color is not None else 1
    namespaces = f'xmlns="{CORE_NS}"' + (f' xmlns:benchhand="{BENCHHAND_NS}"' if material is not None else "")
    parts = [f'{_PREAMBLE}<model unit="millimeter" xml:lang="en-US" {namespaces}>']
    if material is not None:
        text = escape(_text(material, "material"), _TEXT_ENTITIES)
        parts.append(f'<metadata name="{METADATA_MATERIAL}">{text}</metadata>')
    parts.append("<resources>")
    pid = ""
    if color is not None:
        base = quoteattr(_text(material or name, "material or name"))
        parts.append(
            f'<basematerials id="1"><base name={base} displaycolor="{_display_colour(color)}"/></basematerials>'
        )
        pid = ' pid="1" pindex="0"'
    parts.append(f'<object id="{object_id}" name={quoteattr(name)} type="model"{pid}><mesh><vertices>')
    parts.extend(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in vertices)
    parts.append("</vertices><triangles>")
    parts.extend(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in triangles)
    placed = f" transform={quoteattr(item.transform)}" if item.transform is not None else ""
    parts.append(
        f'</triangles></mesh></object></resources><build><item objectid="{object_id}"{placed}/></build></model>'
    )
    return "".join(parts)


def _content_types() -> str:
    return (
        f'{_PREAMBLE}<Types xmlns="{CONTENT_TYPES_NS}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        f'<Default Extension="model" ContentType="{MODEL_CONTENT_TYPE}"/></Types>'
    )


def _relationships() -> str:
    return (
        f'{_PREAMBLE}<Relationships xmlns="{RELATIONSHIPS_NS}">'
        f'<Relationship Target="/{MODEL_PART}" Id="rel0" Type="{RELATIONSHIP_TYPE}"/></Relationships>'
    )


def dumps(  # noqa: PLR0913 - keyword-only labels beside the mesh
    vertices: Sequence[Sequence[float]],
    triangles: Sequence[Sequence[int]],
    *,
    name: str,
    material: str | None = None,
    color: str | None = None,
    transform: Sequence[float] | None = None,
) -> bytes:
    """The 3MF package of one part's mesh. ``name`` names its object, ``material`` goes into the model's metadata
    when given, and ``color`` (``#RRGGBB``) makes the object point at a ``basematerials`` entry named for the
    material, or for the part when there is none. ``transform``, twelve numbers in the order the 3MF core writes an
    ``ST_Matrix3D`` (row vectors, the translation last), places the build item; None writes none, the identity. A
    mesh or text it can't write is a ``ThreeMFError``, and so is a triangle that six decimals flatten: its written
    corners coincide or lie on one line."""
    _checked_mesh(vertices, triangles)
    if transform is not None and len(transform) != TRANSFORM_NUMBERS:
        raise ThreeMFError(f"a transform has {len(transform)} numbers, not {TRANSFORM_NUMBERS}")
    placed = " ".join(map(_number, transform)) if transform is not None else None
    model = _model_xml(
        _written(vertices, triangles), triangles, _Item(_text(name, "name"), material, color, placed)
    )
    return _package(model)


@dataclass(frozen=True)
class PlateObject:
    """One item of a print plate: its object's ``name``, its mesh as modelled and its build item's ``transform``,
    twelve numbers in the order the 3MF core writes an ``ST_Matrix3D``."""

    name: str
    vertices: Sequence[Sequence[float]]
    triangles: Sequence[Sequence[int]]
    transform: Sequence[float]


def _plate_object(number: int, each: PlateObject) -> str:
    vertices = _written(each.vertices, each.triangles)
    parts = [
        f'<object id="{number}" name={quoteattr(_text(each.name, "name"))} type="model"><mesh><vertices>'
    ]
    parts.extend(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in vertices)
    parts.append("</vertices><triangles>")
    parts.extend(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in each.triangles)
    parts.append("</triangles></mesh></object>")
    return "".join(parts)


def dumps_plate(objects: Sequence[PlateObject], *, material: str | None = None) -> bytes:
    """The 3MF package of a print plate: one object per item, numbered from 1 in the order given and named for it,
    and one build item each, in that order, placed by its ``transform``; ``material`` goes into the model's metadata
    when given. Written as :func:`dumps` writes a part, so one plate gives the same bytes every time. A mesh, text or
    transform it can't write is a ``ThreeMFError``."""
    if not objects:
        raise ThreeMFError("a plate needs at least one item")
    for each in objects:
        _checked_mesh(each.vertices, each.triangles)
        if len(each.transform) != TRANSFORM_NUMBERS:
            raise ThreeMFError(f"a transform has {len(each.transform)} numbers, not {TRANSFORM_NUMBERS}")
    namespaces = f'xmlns="{CORE_NS}"' + (f' xmlns:benchhand="{BENCHHAND_NS}"' if material is not None else "")
    parts = [f'{_PREAMBLE}<model unit="millimeter" xml:lang="en-US" {namespaces}>']
    if material is not None:
        text = escape(_text(material, "material"), _TEXT_ENTITIES)
        parts.append(f'<metadata name="{METADATA_MATERIAL}">{text}</metadata>')
    parts.append("<resources>")
    parts.extend(_plate_object(number, each) for number, each in enumerate(objects, start=1))
    parts.append("</resources><build>")
    parts.extend(
        f'<item objectid="{number}" transform={quoteattr(" ".join(map(_number, each.transform)))}/>'
        for number, each in enumerate(objects, start=1)
    )
    parts.append("</build></model>")
    return _package("".join(parts))


def _package(model: str) -> bytes:
    """The package of the model document ``model``: the three entries in their order, stored and fixed-dated."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for entry, text in zip(ENTRIES, (_content_types(), _relationships(), model), strict=True):
            info = zipfile.ZipInfo(entry, date_time=_DATE)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3
            info.external_attr = _UNIX_FILE_MODE
            archive.writestr(info, text.encode("utf-8"))
    return out.getvalue()


def _entries(data: bytes) -> dict[str, bytes]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            if sorted(names) != sorted(ENTRIES):
                raise ThreeMFError(f"the package holds {names}, and a part's holds exactly {list(ENTRIES)}")
            if sum(info.file_size for info in archive.infolist()) > MAX_PACKAGE_BYTES:
                raise ThreeMFError("the package unpacks to more than 1 GiB")
            return {name: archive.read(name) for name in ENTRIES}
    except zipfile.BadZipFile as error:
        raise ThreeMFError(f"the package isn't a zip archive: {error}") from None


def _xml(data: bytes, entry: str) -> ElementTree.Element:
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ThreeMFError(f"{entry} holds a document type declaration")
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError as error:
        raise ThreeMFError(f"{entry} isn't XML: {error}") from None


def _check_package(entries: dict[str, bytes]) -> None:
    types = _xml(entries[CONTENT_TYPES_PART], CONTENT_TYPES_PART)
    declared = [
        each
        for each in types
        if each.tag in (f"{{{CONTENT_TYPES_NS}}}Default", f"{{{CONTENT_TYPES_NS}}}Override")
        and each.get("ContentType") == MODEL_CONTENT_TYPE
        and each.get("Extension", "") + each.get("PartName", "") in ("model", f"/{MODEL_PART}")
    ]
    if types.tag != f"{{{CONTENT_TYPES_NS}}}Types" or not declared:
        raise ThreeMFError(f"{CONTENT_TYPES_PART} doesn't give the model its content type")
    relationships = _xml(entries[RELATIONSHIPS_PART], RELATIONSHIPS_PART)
    related = [
        each
        for each in relationships
        if each.get("Type") == RELATIONSHIP_TYPE and each.get("Target") == f"/{MODEL_PART}"
    ]
    if relationships.tag != f"{{{RELATIONSHIPS_NS}}}Relationships" or not related:
        raise ThreeMFError(f"{RELATIONSHIPS_PART} doesn't relate the package to the model")


def _core(tag: str) -> str:
    return f"{{{CORE_NS}}}{tag}"


def _resource_id(value: str | None, what: str) -> int:
    try:
        found = int(value or "")
    except ValueError:
        raise ThreeMFError(f"{what} isn't an integer") from None
    if not 1 <= found <= MAX_RESOURCE_ID:
        raise ThreeMFError(f"{what} is {found}, outside 1 to {MAX_RESOURCE_ID}")
    return found


def _index(value: str | None, what: str) -> int:
    try:
        found = int(value or "")
    except ValueError:
        raise ThreeMFError(f"{what} isn't an integer") from None
    if not 0 <= found <= MAX_RESOURCE_ID:
        raise ThreeMFError(f"{what} is {found}, outside 0 to {MAX_RESOURCE_ID}")
    return found


def _colour_of(group: ElementTree.Element, index: int) -> str:
    bases = group.findall(_core("base"))
    if index >= len(bases):
        raise ThreeMFError(f"pindex {index} names no entry of the basematerials group {group.get('id')}")
    shown = bases[index].get("displaycolor", "")
    if not _DISPLAY_COLOUR.match(shown):
        raise ThreeMFError(f"the displaycolor {shown!r} isn't #RRGGBB or #RRGGBBAA")
    return shown.upper() if len(shown) == 9 else f"{shown.upper()}FF"


def _mesh_of(element: ElementTree.Element) -> tuple[list[Vertex], list[Triangle]]:
    mesh = element.find(_core("mesh"))
    if mesh is None:
        raise ThreeMFError(f"object {element.get('id')} has no mesh")
    try:
        vertices = [
            (float(each.get("x", "")), float(each.get("y", "")), float(each.get("z", "")))
            for each in mesh.iterfind(f"{_core('vertices')}/{_core('vertex')}")
        ]
    except ValueError:
        raise ThreeMFError(
            f"object {element.get('id')} has a vertex with a coordinate that isn't a number"
        ) from None
    triangles = [
        (_index(each.get("v1"), "v1"), _index(each.get("v2"), "v2"), _index(each.get("v3"), "v3"))
        for each in mesh.iterfind(f"{_core('triangles')}/{_core('triangle')}")
    ]
    if any(index >= len(vertices) for triangle in triangles for index in triangle):
        raise ThreeMFError(f"object {element.get('id')} has a triangle that names a vertex it doesn't have")
    return vertices, triangles


def _groups(resources: ElementTree.Element) -> dict[int, ElementTree.Element]:
    groups: dict[int, ElementTree.Element] = {}
    for group in resources.findall(_core("basematerials")):
        found = _resource_id(group.get("id"), "a basematerials id")
        if found in groups:
            raise ThreeMFError(f"two basematerials groups have the id {found}")
        groups[found] = group
    return groups


def _object(element: ElementTree.Element, groups: dict[int, ElementTree.Element]) -> MeshObject:
    found = _resource_id(element.get("id"), "an object id")
    vertices, triangles = _mesh_of(element)
    color = None
    if element.get("pid") is not None:
        pid = _resource_id(element.get("pid"), "pid")
        if pid not in groups:
            raise ThreeMFError(f"pid {pid} names no basematerials group")
        color = _colour_of(groups[pid], _index(element.get("pindex", "0"), "pindex"))
    return MeshObject(found, element.get("name"), vertices, triangles, color)


def _model(entries: dict[str, bytes]) -> Model:
    root = _xml(entries[MODEL_PART], MODEL_PART)
    if root.tag != _core("model"):
        raise ThreeMFError(f"{MODEL_PART} isn't a core 3MF model")
    if root.get("requiredextensions"):
        raise ThreeMFError(f"the model requires extensions {root.get('requiredextensions')!r}")
    unit = root.get("unit", "millimeter")
    if unit != "millimeter":
        raise ThreeMFError(f"the model's unit is {unit}, not millimeter")
    resources = root.find(_core("resources"))
    build = root.find(_core("build"))
    if resources is None or build is None:
        raise ThreeMFError("the model has no resources or no build")
    groups = _groups(resources)
    objects = [_object(each, groups) for each in resources.findall(_core("object"))]
    ids = [each.id for each in objects]
    if len(set(ids)) != len(ids) or set(ids) & set(groups):
        raise ThreeMFError("a resource id is used twice")
    items = [BuildItem(_resource_id(each.get("objectid"), "an item's objectid"), each.get("transform"))
             for each in build.findall(_core("item"))]  # fmt: skip
    if any(item.objectid not in ids for item in items):
        raise ThreeMFError("a build item names an object the model doesn't have")
    metadata = {each.get("name", ""): each.text or "" for each in root.findall(_core("metadata"))}
    return Model(unit, metadata, objects, items)


def read(data: bytes) -> Model:
    """The model in a 3MF package, or a ``ThreeMFError`` when the package breaks the structure ``dumps`` writes."""
    entries = _entries(data)
    _check_package(entries)
    return _model(entries)
