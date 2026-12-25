# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The second FreeCAD job of ``cad-app/document-export``: read the saved document back (design-v8.7 §22, O26).

``freecadcmd`` runs this script under the job runner, in a process of its own, after the first job saved the
document. It opens the staged file the hook named and reports its Label, its ``Meta`` stamp, and each object's Label,
``TypeId``, the Label of the object it sits in (``None`` at the root) and ``Visibility``, sorted by Label, as
``CadAppDocumentExportOutput``. An App::Link also reports the Label of its ``LinkedObject`` and its ``Placement`` as a
4×4 row-major matrix, an Assembly, an App::Part, a Part::Feature and a construction frame (``App::Placement``,
M4.20) their own ``Placement`` (a solid's in its App::Part's frame, so a solid moved inside its part reads as moved), a Part::Feature the ``ShapeType`` of the shape it
holds (``Null`` for none) and, for a shape that has an extent, its ``BoundBox`` (of the geometry alone, see
``geometry_box``), and a solid with a material its name and density. A joint reports its ``JointType``, the Labels
its two references name, its two frames in world coordinates, as FreeCAD's Assembly composes each of its
``Placement`` and its reference, whether it is suppressed and each frame detached, and its eight limit properties; a grounded joint the Label of its
``ObjectToGround`` (M4.19). Every document object has ``Visibility``;
one without it ends the job with no result, so the hook is ``unknown``. It reads what the document holds, solids
included, and doesn't compare it with the STEP files or the scene: the core compares it with its expected tree. The
origin FreeCAD makes with every App::Part, and the axes and planes in it, are FreeCAD's own and left out. A file
FreeCAD can't open makes the result ``unknown``.

The tree is bound to the bytes the export job saved: the job reads the staged file once, with no link followed and
at most ``DOCUMENT_MAX_BYTES``, and refuses bytes whose sha256 isn't the one the export job reported, which the hook
passes in ``SAVED_KEY``: a file changed or replaced between the two jobs, as with a bore added that leaves the tree as
it was, is ``unknown`` and nothing is read from it. It writes the bytes to a private copy in a new folder of its own
beside it, opens the copy, and reports their sha256 as the output's ``sha256``. A file that is replaced while FreeCAD
reads changes nothing that the tree describes, and the hook lists the document only when the file it publishes has
that sha256.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.freecad_job_schema import JobSpec
from benchhand_contracts.models.provider.protocol_schema import Coverage, HookResultBase, Status

from benchhand_cad_app_freecad.hooks.document import (
    ASSEMBLY_TYPE,
    DENSITY_UNIT,
    DOCUMENT_MAX_BYTES,
    FRAME_TYPE,
    MATERIAL_DENSITY_PROPERTY,
    MATERIAL_NAME_PROPERTY,
    META_COMMIT,
    META_STATUS,
    META_VERSION,
    ORIGIN_TYPE,
    READ_FLAGS,
    SAVED_KEY,
    staged_path,
    unknown,
)
from benchhand_cad_app_freecad.hooks.document_joints import ENABLE_FLAGS, LIMIT_UNITS
from benchhand_cad_app_freecad.job_main import main

PLACED = frozenset({"App::Link", "App::Part", "Part::Feature", ASSEMBLY_TYPE, FRAME_TYPE})
"""The kinds whose ``Placement`` the readback reports: where a link, an Assembly, an App::Part, a solid or a
construction frame sits in its parent."""


class NotOpenedError(Exception):
    """FreeCAD couldn't open the document: the hook's answer is ``unknown``."""


class NotSavedError(Exception):
    """The staged file doesn't hold the bytes the export job saved: the hook's answer is ``unknown``."""


def readback(spec: JobSpec) -> HookResultBase:
    try:
        output = read_saved(staged_path(spec.params.input), spec.params.input.get(SAVED_KEY))
    except NotOpenedError as error:
        return unknown(f"FreeCAD couldn't open the saved document: {error}")
    except NotSavedError as error:
        return unknown(str(error))
    return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=[], output=output)


def read_saved(path: Path, saved: Any) -> dict[str, Any]:
    """The tree of the bytes saved at ``path``, read once, and their sha256 as ``sha256``, when that is ``saved``,
    the sha256 the export job reported: FreeCAD opens a private copy of them, so the tree describes exactly the bytes
    the export job saved. Raises ``NotSavedError``, before FreeCAD opens anything, for other bytes, and
    ``NotOpenedError`` for a file that isn't a regular file within the bound, or that FreeCAD can't open."""
    data = saved_bytes(path)
    digest = hashlib.sha256(data).hexdigest()
    if digest != saved:
        raise NotSavedError(
            f"the staged document isn't the file the export job saved: its sha256 is {digest}, not {saved}"
        )
    folder = Path(tempfile.mkdtemp(prefix=".readback.", dir=path.parent))
    try:
        copy = folder / path.name
        copy.write_bytes(data)
        output = read_document(copy)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return {**output, "sha256": digest}


def saved_bytes(path: Path) -> bytes:
    """The bytes of the regular file ``path``, opened with no link followed, at most ``DOCUMENT_MAX_BYTES``."""
    try:
        fd = os.open(path, READ_FLAGS)
    except OSError as error:
        raise NotOpenedError(f"the saved document can't be opened: {error.strerror}") from error
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > DOCUMENT_MAX_BYTES:
            raise NotOpenedError(
                f"the saved document isn't a regular file of at most {DOCUMENT_MAX_BYTES} bytes"
            )
        data = file.read(DOCUMENT_MAX_BYTES + 1)
    if len(data) > DOCUMENT_MAX_BYTES:
        raise NotOpenedError(f"the saved document is past {DOCUMENT_MAX_BYTES} bytes")
    return data


def read_document(path: Path) -> dict[str, Any]:
    """The document saved at ``path`` as ``CadAppDocumentExportOutput``; raises ``NotOpenedError`` for a file FreeCAD
    can't open. The one reader of a saved document: the job calls it, and so does a test that changes a copy first."""
    import FreeCAD  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    try:
        document = FreeCAD.openDocument(str(path))
    except Exception as error:  # noqa: BLE001 - FreeCAD raises its own error types for a file it can't open
        raise NotOpenedError(str(error)) from error
    try:
        objects = [entry(each) for each in document.Objects if not is_origin(each)]
        label = document.Label
        meta = stamp(document)
    finally:
        FreeCAD.closeDocument(document.Name)
    return {"label": label, "meta": meta, "objects": sorted(objects, key=lambda each: each["label"])}


def is_origin(found: Any) -> bool:
    """Whether ``found`` is an App::Part's origin or one of its features."""
    return found.TypeId == ORIGIN_TYPE or any(each.TypeId == ORIGIN_TYPE for each in found.InList)


def stamp(document: Any) -> dict[str, str]:
    """``document``'s provenance as ``CadAppDocumentMeta``; a key that the document lacks reads as empty."""
    held = dict(document.Meta)
    return {
        "version": held.get(META_VERSION, ""),
        "versionCommit": held.get(META_COMMIT, ""),
        "status": held.get(META_STATUS, ""),
        "createdBy": document.CreatedBy,
        "comment": document.Comment,
    }


def entry(found: Any) -> dict[str, Any]:
    """``found`` as a ``CadAppDocumentObject``."""
    parent = holder(found)
    return {
        "label": found.Label,
        "typeId": found.TypeId,
        "parent": None if parent is None else parent.Label,
        "properties": {"Visibility": bool(found.Visibility), **kind_properties(found)},
    }


def holder(found: Any) -> Any:
    """The object ``found`` sits in, or None at the root: the innermost of the objects whose ``Group`` holds it. An
    Assembly lists in its own ``Group`` what a plain group in it holds, such as the joints of its ``Joints``, so the
    one that holds another of them is passed over."""
    holders = [each for each in found.InList if found in getattr(each, "Group", ())]
    return next(
        (
            each
            for each in holders
            if not any(other != each and other in getattr(each, "Group", ()) for other in holders)
        ),
        None,
    )


def geometry_box(shape: Any) -> list[float] | None:
    """The box of the shape's geometry alone, ``[xmin, ymin, zmin, xmax, ymax, zmax]`` in mm, or none for a shape that
    has no extent (an empty compound). ``optimalBoundingBox(False, False)`` is OCC's box without the shape's
    triangulation and without its tolerance. ``Shape.BoundBox`` is not that: on FreeCAD 1.1.4 it takes the nodes of a
    triangulation when the shape has one (a tessellated sphere of radius 5 reads 3e-3 mm smaller), and the tolerance
    of the shape's faces, edges and vertices enlarges an OCC box by that much on each side. So the box here is the
    same for a shape that was tessellated or whose tolerance was coarsened, and the core's tolerance for two boxes
    (``BOUND_BOX_TOLERANCE_MM``) is for what is left."""
    try:
        box = shape.optimalBoundingBox(False, False)
    except RuntimeError:  # OCC's "Bnd_Box is void": the shape has nothing to measure
        return None
    if not box.isValid():
        return None
    return [float(each) for each in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)]


def shape_properties(shape: Any) -> dict[str, Any]:
    """A solid's ``ShapeType`` and, when its shape has an extent, its ``BoundBox``: the shape's own, in its App::Part's
    frame, so a move that is baked into the geometry shows although the ``Placement`` is the identity and the volume
    the same."""
    if shape.isNull():
        return {"ShapeType": "Null"}
    box = geometry_box(shape)
    found: dict[str, Any] = {"ShapeType": shape.ShapeType}
    if box is not None:
        found["BoundBox"] = box
    return found


def kind_properties(found: Any) -> dict[str, Any]:
    """The properties of ``found`` that only its kind has: a link's target, the placement of a link, an Assembly, an
    App::Part or a solid, a solid's shape type and, with a material, its material."""
    found_type = found.TypeId
    properties: dict[str, Any] = {}
    if found_type in PLACED:
        properties["Placement"] = [float(value) for value in found.Placement.toMatrix().A]
    if found_type == "App::Link":
        target = found.LinkedObject
        properties["LinkedObject"] = None if target is None else target.Label
    if found_type == "Part::Feature":
        properties.update(shape_properties(found.Shape))
    if "JointType" in found.PropertiesList:
        properties.update(joint_properties(found))
    if "ObjectToGround" in found.PropertiesList and found.ObjectToGround is not None:
        properties["ObjectToGround"] = found.ObjectToGround.Label
    if MATERIAL_NAME_PROPERTY in found.PropertiesList:
        density = getattr(found, MATERIAL_DENSITY_PROPERTY).getValueAs(DENSITY_UNIT)
        properties["Material"] = {
            "name": getattr(found, MATERIAL_NAME_PROPERTY),
            "density_g_cm3": float(density.Value),
        }
    return properties


def joint_properties(found: Any) -> dict[str, Any]:
    """A joint's type, what its references name, its frames in world coordinates, whether it is suppressed and each
    frame detached, and its limits. A suppressed joint constrains nothing, and FreeCAD recomputes a frame that isn't
    detached from the reference's geometry, so each keeps its other values and still differs. A reference
    whose names can't be read, or whose object FreeCAD's Assembly doesn't resolve, is left out, and so is its frame:
    the core's expected tree has both, so the joint then reads as a mismatch."""
    import UtilsAssembly  # pyright: ignore[reportMissingImports]  # noqa: PLC0415 - only in the job

    properties: dict[str, Any] = {"JointType": found.JointType}
    for number in (1, 2):
        reference = getattr(found, f"Reference{number}")
        if (labels := reference_labels(found.Document, reference)) is not None:
            properties[f"Reference{number}"] = labels
        if reference is not None and UtilsAssembly.getObject(reference) is not None:
            frame = UtilsAssembly.getJcsGlobalPlc(getattr(found, f"Placement{number}"), reference)
            properties[f"Frame{number}"] = [float(value) for value in frame.toMatrix().A]
    for flag in ("Suppressed", "Detach1", "Detach2", *ENABLE_FLAGS):
        properties[flag] = bool(getattr(found, flag))
    for name, unit in LIMIT_UNITS.items():
        properties[name] = float(getattr(found, name).getValueAs(unit).Value)
    return properties


def reference_labels(document: Any, reference: Any) -> list[str] | None:
    """The Labels a joint's reference names: its object's, then those of the objects its subname names, or None
    for no reference, one whose subnames differ or name an element, or one that names an object the document
    lacks."""
    if reference is None:
        return None
    held, subnames = reference
    if not subnames or len(set(subnames)) != 1:
        return None
    *names, element = subnames[0].split(".")
    if element:
        return None
    labels = [held.Label]
    for name in names:
        if (named := document.getObject(name)) is None:
            return None
        labels.append(named.Label)
    return labels


if __name__ in {"__main__", "document_readback_job"}:  # freecadcmd runs a script under its file's stem
    sys.exit(main(readback))
