# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""STEP AP242 for the kernel providers (spec 016, FR-019, FR-022, FR-029; research R5).

A part is written through OCCT's STEP writer, which both kernels carry as ``OCP``, so one writer serves
CadQuery and build123d. The write is the same bytes from run to run:

- the schema is set on the process-wide ``write.step.schema`` after the writer exists, because OCCT defines the
  parameter when the first writer is made: set before, the first file of a process would be AP214 (the test of one
  worker against four finds it);
- the shape is written without a top location, which is applied to its geometry first (``_unlocated``);
- the product name is the label's name, given to OCCT as data, so a ``'`` or a ``;`` in a part's name is
  escaped by the STEP writer and reads back as it went in (FR-029);
- the header is set before the write: the ``FILE_NAME`` time stamp is ``1980-01-01T00:00:00``, the author,
  the organisation and the authorisation are empty, the preprocessor and the originating system are
  ``benchhand <version>``, and the file name is the output's own name. No time, host or user reaches it, and
  OCCT's process-wide product counter never does, because every product has a name (FR-019).

``data_section_sha256`` hashes the lines between ``DATA;`` and the first ``ENDSEC;`` after it, which is what
the part record's ``step_data_sha256`` holds and what the diff's fast path compares, so a header change never
reads as a geometry change. It needs no kernel. Every function that touches OCCT imports it when called, so
this module imports in an environment without one.

``read_step`` reads a written file back through the reader and gives the product's name and the shape's
measurements, which the part record keeps (FR-022)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HEADER_TIME = "1980-01-01T00:00:00"
"""The fixed ``FILE_NAME`` time stamp (research R5): the date the 3MF writer's zip entries carry too."""
SCHEMA = "AP242DIS"
"""OCCT's name for the AP242 schema ``write.step.schema`` takes."""
_DATA = re.compile(rb"^DATA;[ \t]*\r?\n(.*?)^ENDSEC;", re.DOTALL | re.MULTILINE)


class StepError(Exception):
    """OCCT refused to transfer or write the shape, or to read a file back."""


def data_section(data: bytes) -> bytes:
    """The bytes of a STEP file from the line after ``DATA;`` to the first ``ENDSEC;`` after it. ``ValueError``
    for a file with no data section."""
    found = _DATA.search(data)
    if found is None:
        raise ValueError("the file has no DATA; section ended by ENDSEC;")
    return found.group(1)


def data_section_sha256(data: bytes) -> str:
    """The sha256 of ``data_section(data)``, in lower-case hex."""
    return hashlib.sha256(data_section(data)).hexdigest()


@dataclass(frozen=True)
class ReadBack:
    """What a STEP file holds, as the reader gives it back: its one product's name, and the shape's validity and
    measurements in the file's millimetres."""

    name: str
    valid: bool
    solids: int
    faces: int
    volume_mm3: float
    bounds_mm: tuple[tuple[float, float, float], tuple[float, float, float]]
    shape: Any = field(default=None, compare=False, repr=False)
    """The shape the file reads back as, an OCCT ``TopoDS_Shape``: what the part's GLB is made from and checked
    against."""


def _shape_map() -> Any:
    """A new indexed map of shapes: OCP 7.9 names it in ``TopTools``, OCP 8 in ``collections``."""
    try:
        from OCP.TopTools import TopTools_IndexedMapOfShape  # type: ignore[attr-defined]  # noqa: PLC0415

        return TopTools_IndexedMapOfShape()
    except ImportError:
        from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher  # type: ignore[attr-defined]  # noqa: PLC0415

        return IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher()


def _label_sequence() -> Any:
    """A new sequence of labels, named as ``_shape_map`` names its map."""
    try:
        from OCP.TDF import TDF_LabelSequence  # type: ignore[attr-defined]  # noqa: PLC0415

        return TDF_LabelSequence()
    except ImportError:
        from OCP.collections import Sequence_TDF_Label  # type: ignore[attr-defined]  # noqa: PLC0415

        return Sequence_TDF_Label()


def _document() -> tuple[Any, Any]:
    """A new XCAF document and its shape tool."""
    from OCP.TCollection import TCollection_ExtendedString  # noqa: PLC0415
    from OCP.TDocStd import TDocStd_Document  # noqa: PLC0415
    from OCP.XCAFApp import XCAFApp_Application  # noqa: PLC0415
    from OCP.XCAFDoc import XCAFDoc_DocumentTool  # noqa: PLC0415

    document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    XCAFApp_Application.GetApplication_s().InitDocument(document)
    return document, XCAFDoc_DocumentTool.ShapeTool_s(document.Main())


def _set_header(model: Any, file_name: str) -> None:
    from OCP.APIHeaderSection import APIHeaderSection_MakeHeader  # noqa: PLC0415
    from OCP.TCollection import TCollection_HAsciiString  # noqa: PLC0415

    from benchhand_kernel import __version__  # noqa: PLC0415

    def text(value: str) -> Any:
        return TCollection_HAsciiString(value)

    system = f"benchhand {__version__}"
    header = APIHeaderSection_MakeHeader(model)
    header.SetName(text(file_name))
    header.SetTimeStamp(text(HEADER_TIME))
    header.SetAuthorValue(1, text(""))
    header.SetOrganizationValue(1, text(""))
    header.SetAuthorisation(text(""))
    header.SetPreprocessorVersion(text(system))
    header.SetOriginatingSystem(text(system))
    header.Apply(model)


def _unlocated(shape: Any) -> Any:
    """``shape`` with its top location applied to its geometry. A located shape, such as CadQuery's centred box,
    is written as an assembly of the product and a ``SOLID`` component, with an occurrence counter that depends on
    how many files this process wrote before, so it would not be the same bytes in a worker that took another part
    first (FR-019)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform  # noqa: PLC0415
    from OCP.TopLoc import TopLoc_Location  # noqa: PLC0415

    location = shape.Location()
    if location.IsIdentity():
        return shape
    return BRepBuilderAPI_Transform(shape.Located(TopLoc_Location()), location.Transformation(), True).Shape()


def write_step(shape: Any, name: str, path: Path) -> None:
    """Write ``shape`` as one AP242 product called ``name`` to ``path``. ``shape`` is a kernel shape or an OCCT
    ``TopoDS_Shape``. ``StepError`` when OCCT refuses."""
    from OCP.IFSelect import IFSelect_RetDone  # noqa: PLC0415
    from OCP.Interface import Interface_Static  # noqa: PLC0415
    from OCP.STEPCAFControl import STEPCAFControl_Writer  # noqa: PLC0415
    from OCP.STEPControl import STEPControl_AsIs  # noqa: PLC0415
    from OCP.TCollection import TCollection_ExtendedString  # noqa: PLC0415
    from OCP.TDataStd import TDataStd_Name  # noqa: PLC0415

    document, tool = _document()
    label = tool.AddShape(_unlocated(getattr(shape, "wrapped", shape)), False)
    TDataStd_Name.Set_s(label, TCollection_ExtendedString(name, True))
    writer = STEPCAFControl_Writer()  # the first one in a process defines the parameters below
    if not Interface_Static.SetCVal_s("write.step.schema", SCHEMA):
        raise StepError(f"OCCT doesn't take {SCHEMA} as the STEP schema")
    if not writer.Transfer(document, STEPControl_AsIs):
        raise StepError(f"OCCT couldn't transfer the shape of {name} to STEP")
    _set_header(writer.Writer().Model(), path.name)
    if writer.Write(str(path)) != IFSelect_RetDone:
        raise StepError(f"OCCT couldn't write {path.name}")


def is_valid(shape: Any) -> bool:
    """Whether ``shape``, a kernel shape or an OCCT ``TopoDS_Shape``, passes OCCT's ``BRepCheck_Analyzer``."""
    from OCP.BRepCheck import BRepCheck_Analyzer  # noqa: PLC0415

    return bool(BRepCheck_Analyzer(getattr(shape, "wrapped", shape)).IsValid())


def _measure(shape: Any) -> tuple[bool, int, int, float, tuple[Any, Any]]:
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415
    from OCP.BRepBndLib import BRepBndLib  # noqa: PLC0415
    from OCP.BRepGProp import BRepGProp  # noqa: PLC0415
    from OCP.GProp import GProp_GProps  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID  # noqa: PLC0415
    from OCP.TopExp import TopExp  # noqa: PLC0415

    counts = []
    for kind in (TopAbs_SOLID, TopAbs_FACE):
        found = _shape_map()
        TopExp.MapShapes_s(shape, kind, found)
        counts.append(found.Extent())
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, True, False)
    low, high = box.CornerMin(), box.CornerMax()
    bounds = ((low.X(), low.Y(), low.Z()), (high.X(), high.Y(), high.Z()))
    return is_valid(shape), counts[0], counts[1], float(properties.Mass()), bounds


def read_shape(path: Path) -> tuple[Any, str]:
    """Read the STEP file at ``path`` and give its one free shape, as an OCCT ``TopoDS_Shape``, and its product's
    name. ``StepError`` when the file doesn't read, or holds other than one top-level shape."""
    from OCP.IFSelect import IFSelect_RetDone  # noqa: PLC0415
    from OCP.STEPCAFControl import STEPCAFControl_Reader  # noqa: PLC0415
    from OCP.TDataStd import TDataStd_Name  # noqa: PLC0415

    document, tool = _document()
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.Transfer(document):
        raise StepError(f"OCCT couldn't read {path.name} back")
    free = _label_sequence()
    tool.GetFreeShapes(free)
    if free.Length() != 1:
        raise StepError(f"{path.name} holds {free.Length()} top-level shapes, not one")
    label = free.Value(1)
    attribute = TDataStd_Name()
    name = attribute.Get().ToExtString() if label.FindAttribute(TDataStd_Name.GetID_s(), attribute) else ""
    return tool.GetShape_s(label), name


def read_step(path: Path) -> ReadBack:
    """Read the STEP file at ``path`` back: the name of its one free shape and that shape's measurements.
    ``StepError`` when the file doesn't read, or holds other than one top-level shape."""
    shape, name = read_shape(path)
    valid, solids, faces, volume, bounds = _measure(shape)
    return ReadBack(name, valid, solids, faces, volume, bounds, shape)
