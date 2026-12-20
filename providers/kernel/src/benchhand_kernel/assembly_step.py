# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The product and scene STEP file of an exported model (spec 016, FR-021, FR-022, FR-029, FR-058; spec 006
FR-034 to FR-045, FR-052; research R5, R17).

``write_tree`` places the parts of a tree in an AP242 assembly through OCCT's STEP writer, with the header of
``benchhand_kernel.step``:

- a group node is an assembly product named by its label, empty or not, and each leaf is a component named by
  its identity (``PN@occurrence``, or ``PN`` for an implicit occurrence) with the leaf's placement; the node's key
  and the part number stay in the GLB, which the tree also gives;
- a part is one definition placed many times, named as its own STEP file names it (FR-040, FR-022). Two
  occurrences can't share a definition at one placement, because OCCT names a component by its shape and place,
  so the second gets a copy of the definition. A part under a hidden node, or hidden itself, gets a definition
  of its own as well, because OCCT writes the hiding on the definition's geometry: the kit's M3 screw hidden would
  hide every M3 screw otherwise. The copies keep the name, so a reader sees one name for them;
- a part under a node with ``hidden`` is invisible (AP242 ``INVISIBILITY``), as spec 006 FR-045 asks.

OCCT writes the presentation of several styled items in an order that depends on where the objects sit in memory,
so two runs of one request wrote different bytes. ``canonical`` puts those entities in the order of their text,
which depends on nothing else (FR-019).

``read_tree`` reads a written file back as a plain tree: the root's name, and for each group its name and
``hidden``, and for each leaf its name, its definition's name, its placement and ``hidden``. The provider checks
each file it wrote against its tree with it, and the compatibility fixture is written and read with it."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from benchhand_kernel import step
from benchhand_kernel.placement import PlacementError, identity, rigid

PRESENTATION = re.compile(
    rb"^(#\d+) = (MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION\(.*?\));[ \t]*\r?\n",
    re.DOTALL | re.MULTILINE,
)
EPSILON = 1e-6


class AssemblyError(Exception):
    """A tree that OCCT can't write, or a written file that doesn't read back as the tree."""


def canonical(data: bytes) -> bytes:
    """``data`` with the bodies of its presentation entities in the order of their text, under the same ids."""
    found = list(PRESENTATION.finditer(data))
    if len(found) < 2:
        return data
    bodies = sorted(match.group(2) for match in found)
    out, last = [], 0
    for match, body in zip(found, bodies, strict=True):
        out.append(data[last : match.start()])
        out.append(match.group(1) + b" = " + body + b";\n")
        last = match.end()
    out.append(data[last:])
    return b"".join(out)


def _name(label: Any, text: str) -> None:
    from OCP.TCollection import TCollection_ExtendedString  # noqa: PLC0415
    from OCP.TDataStd import TDataStd_Name  # noqa: PLC0415

    TDataStd_Name.Set_s(label, TCollection_ExtendedString(text, True))


def _location(rotation: Any, translation: Any) -> Any:
    from OCP.gp import gp_Trsf  # noqa: PLC0415
    from OCP.TopLoc import TopLoc_Location  # noqa: PLC0415

    trsf = gp_Trsf()
    trsf.SetValues(*rotation[0], translation[0], *rotation[1], translation[1], *rotation[2], translation[2])
    return TopLoc_Location(trsf)


class _Builder:
    """The XCAF document of one tree, and the definitions it has placed."""

    def __init__(self, parts: Mapping[str, Path]) -> None:
        from OCP.XCAFDoc import XCAFDoc_DocumentTool  # noqa: PLC0415

        self.document, self.tool = step._document()  # noqa: SLF001 - the writer's own document
        self.colors = XCAFDoc_DocumentTool.ColorTool_s(self.document.Main())
        self.parts = parts
        self.shapes: dict[str, tuple[str, Any]] = {}
        self.definitions: dict[tuple[str, bool, int], Any] = {}
        self.placed: set[tuple[Any, tuple[float, ...]]] = set()

    def _shape(self, pn: str) -> tuple[str, Any]:
        if pn not in self.shapes:
            self.shapes[pn] = step.read_shape(self.parts[pn])
        return self.shapes[pn]

    def _definition(self, pn: str, hidden: bool, copy: int) -> Any:
        key = (pn, hidden, copy)
        if key not in self.definitions:
            from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy  # noqa: PLC0415

            name, shape = self._shape(pn)
            label = self.tool.AddShape(
                BRepBuilderAPI_Copy(shape).Shape() if (hidden or copy) else shape, False
            )
            _name(label, name)
            if hidden:
                self.colors.SetVisibility(label, False)
            self.definitions[key] = label
        return self.definitions[key]

    def _place(self, pn: str, hidden: bool, flat: tuple[float, ...]) -> Any:
        copy = 0
        while True:
            label = self._definition(pn, hidden, copy)
            if (label.Tag(), flat) not in self.placed:
                self.placed.add((label.Tag(), flat))
                return label
            copy += 1

    def leaf(self, parent: Any, leaf: Mapping[str, Any], hidden: bool) -> None:
        who = identity(leaf)
        rotation, translation = rigid(leaf["placement"], who)
        flat = tuple(round(value, 6) + 0.0 for row in rotation for value in row) + tuple(
            round(value, 6) + 0.0 for value in translation
        )
        label = self._place(leaf["pn"], hidden, flat)
        _name(self.tool.AddComponent(parent, label, _location(rotation, translation)), who)

    def group(self, node: Mapping[str, Any], hidden: bool) -> Any:
        hidden = hidden or bool(node["hidden"])
        label = self.tool.NewShape()
        _name(label, node["label"])
        for child in node["children"]:
            if "children" in child:
                component = self.tool.AddComponent(label, self.group(child, hidden), _identity_location())
                _name(component, child["label"])
            else:
                self.leaf(label, child, hidden)
        return label


def _identity_location() -> Any:
    from OCP.TopLoc import TopLoc_Location  # noqa: PLC0415

    return TopLoc_Location()


def write_tree(root: Mapping[str, Any], parts: Mapping[str, Path], path: Path) -> dict[str, str]:
    """Write the tree ``root`` of the message as one AP242 file at ``path``, from the STEP files in ``parts`` (part
    number to path), and give the definition name of each part it placed. ``AssemblyError`` when OCCT refuses;
    ``PlacementError`` for a placement that isn't rigid."""
    from OCP.IFSelect import IFSelect_RetDone  # noqa: PLC0415
    from OCP.Interface import Interface_Static  # noqa: PLC0415
    from OCP.STEPCAFControl import STEPCAFControl_Writer  # noqa: PLC0415
    from OCP.STEPControl import STEPControl_AsIs  # noqa: PLC0415

    builder = _Builder(parts)
    builder.group(root, False)
    builder.tool.UpdateAssemblies()
    writer = STEPCAFControl_Writer()
    if not Interface_Static.SetCVal_s("write.step.schema", step.SCHEMA):
        raise AssemblyError(f"OCCT doesn't take {step.SCHEMA} as the STEP schema")
    if not writer.Transfer(builder.document, STEPControl_AsIs):
        raise AssemblyError(f"OCCT couldn't transfer {root['label']} to STEP")
    step._set_header(writer.Writer().Model(), path.name)  # noqa: SLF001
    if writer.Write(str(path)) != IFSelect_RetDone:
        raise AssemblyError(f"OCCT couldn't write {path.name}")
    path.write_bytes(canonical(path.read_bytes()))
    return {pn: name for pn, (name, _) in builder.shapes.items()}


def _text(label: Any) -> str:
    from OCP.TDataStd import TDataStd_Name  # noqa: PLC0415

    attribute = TDataStd_Name()
    return attribute.Get().ToExtString() if label.FindAttribute(TDataStd_Name.GetID_s(), attribute) else ""


def _is_group(tool: Any, label: Any) -> bool:
    from OCP.TopoDS import TopoDS_Iterator  # noqa: PLC0415

    return bool(tool.IsAssembly_s(label)) or not TopoDS_Iterator(tool.GetShape_s(label)).More()


def _matrix(location: Any) -> list[float]:
    trsf = location.Transformation()
    rows = [[trsf.Value(row, col) for col in (1, 2, 3, 4)] for row in (1, 2, 3)]
    flat = [value for row in rows for value in row] + [0.0, 0.0, 0.0, 1.0]
    return [round(value, 6) + 0.0 for value in flat]


def _mark(children: list[dict[str, Any]]) -> None:
    """Set ``hidden`` on each group below ``children``: a group is hidden when it has a leaf below it and every leaf
    below it is hidden, so an empty group, which has nothing to hide, doesn't keep its siblings visible."""
    for child in children:
        if "children" in child:
            _mark(child["children"])
            seen = _leaf_flags(child["children"])
            child["hidden"] = bool(seen) and all(seen)


def _leaf_flags(children: list[dict[str, Any]]) -> list[bool]:
    found: list[bool] = []
    for child in children:
        found += _leaf_flags(child["children"]) if "children" in child else [child["hidden"]]
    return found


def _read_children(tool: Any, colors: Any, label: Any) -> list[dict[str, Any]]:
    from OCP.TDF import TDF_Label  # noqa: PLC0415

    components = step._label_sequence()  # noqa: SLF001
    tool.GetComponents_s(label, components)
    found: list[dict[str, Any]] = []
    for number in range(1, components.Length() + 1):
        component = components.Value(number)
        reference = TDF_Label()
        tool.GetReferredShape_s(component, reference)
        if _is_group(tool, reference):
            found.append(
                {
                    "name": _text(component),
                    "hidden": False,
                    "children": _read_children(tool, colors, reference),
                }
            )
        else:
            found.append(
                {
                    "name": _text(component),
                    "definition": _text(reference),
                    "placement": _matrix(tool.GetLocation_s(component)),
                    "hidden": not colors.IsVisible_s(reference),
                }
            )
    return found


def _tree(name: str, children: list[dict[str, Any]]) -> dict[str, Any]:
    """The tree node ``name`` over ``children``, with the ``hidden`` of every group below it set."""
    _mark(children)
    flags = _leaf_flags(children)
    return {"name": name, "hidden": bool(flags) and all(flags), "children": children}


def read_tree(path: Path) -> dict[str, Any]:
    """The tree of the STEP file at ``path``: ``{name, hidden, children}`` for the root and each group, and
    ``{name, definition, placement, hidden}`` for each leaf, in the file's order. ``AssemblyError`` when the file
    doesn't read or doesn't hold one root assembly."""
    from OCP.IFSelect import IFSelect_RetDone  # noqa: PLC0415
    from OCP.STEPCAFControl import STEPCAFControl_Reader  # noqa: PLC0415
    from OCP.XCAFDoc import XCAFDoc_DocumentTool  # noqa: PLC0415

    document, tool = step._document()  # noqa: SLF001
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.Transfer(document):
        raise AssemblyError(f"OCCT couldn't read {path.name} back")
    free = step._label_sequence()  # noqa: SLF001
    tool.GetFreeShapes(free)
    if free.Length() != 1:
        raise AssemblyError(f"{path.name} holds {free.Length()} top-level shapes, not one")
    colors = XCAFDoc_DocumentTool.ColorTool_s(document.Main())
    root = free.Value(1)
    return _tree(_text(root), _read_children(tool, colors, root))


def _expected_children(
    node: Mapping[str, Any], names: Mapping[str, str], hidden: bool
) -> list[dict[str, Any]]:
    children: list[dict[str, Any]] = []
    for child in node["children"]:
        if "children" in child:
            below = hidden or bool(child["hidden"])
            children.append(
                {"name": child["label"], "hidden": False, "children": _expected_children(child, names, below)}
            )
            continue
        rotation, translation = rigid(child["placement"], identity(child))
        flat = [value for row in rotation for value in row]
        matrix = [
            *flat[0:3],
            translation[0],
            *flat[3:6],
            translation[1],
            *flat[6:9],
            translation[2],
            0,
            0,
            0,
            1,
        ]
        children.append(
            {
                "name": identity(child),
                "definition": names[child["pn"]],
                "placement": [round(float(value), 6) + 0.0 for value in matrix],
                "hidden": hidden,
            }
        )
    return children


def expected_tree(root: Mapping[str, Any], names: Mapping[str, str]) -> dict[str, Any]:
    """What ``read_tree`` gives for the tree ``root`` written from parts whose definitions are named ``names`` (part
    number to product name): a leaf is hidden when it or a node above it is."""
    return _tree(root["label"], _expected_children(root, names, bool(root["hidden"])))


__all__ = ["AssemblyError", "PlacementError", "canonical", "expected_tree", "read_tree", "write_tree"]
