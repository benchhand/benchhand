# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``fdm.print_readback``: whether a part's print files read back as what was asked for (design-v8.7 §6 FDM, C-12;
M3.20a).

The kernel provider writes ``print/<PN>.3mf`` and ``print/<PN>.stl`` in the part's hinted orientation and reads both
back with lib3mf and trimesh, libraries other than their writer; ``kernel/export``'s ``output.readback`` holds what
they found (``providers/kernel``, ``benchhand_kernel.print_readback``). :func:`export_rotation` turns the
orientation the plugin asks for (:func:`~benchhand_core.process.fdm.hints.orientation_of`) into the ``rotation`` of
the export request, and :func:`print_readback` turns the part's readback into the check's result:

- ``pass`` only for one readback of the part that passed with no failure and no reason;
- ``fail`` for one that failed, naming each field found wrong;
- ``unknown`` with ``readback.oracle_missing`` on a kernel environment without lib3mf or trimesh, whatever status the row claims short of a
  failure found, with ``readback.not_compared`` when the kernel couldn't hold the files' bodies to the STEP within
  its bounded comparison, with ``readback.missing`` when the part has no readback (a part exported in one format has none), and
  with ``readback.inconsistent`` for a readback that contradicts itself, such as a pass with a reason, or a part read
  back twice.

A failure is never softened and an absence is never a pass (constitution V). The check is one of the plugin's expected
checks (M3.20): the plugin asks the core for the print pair as a measurement, :data:`PRINT_MEASURE`, which the build
answers with one ``kernel/export`` of both files (:mod:`benchhand_core.kernel.process_stage`) and the files' sha256,
and :func:`measured_readback` turns it into the result, the files it read in its report. :func:`held` keeps a pass
only while both of the part's print files are the bytes the build published: a pass for files the build doesn't
hold any more is ``unknown`` with ``readback.missing``."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.provider.protocol_schema import KernelPrintReadback, KernelReadbackStatus
from pydantic import ValidationError

from benchhand_core.process.outcome import Step, finish, unknown
from benchhand_core.process.plugin import MeasureRequest

__all__ = [
    "PRINT_FORMATS",
    "PRINT_MEASURE",
    "PRINT_READBACK",
    "READBACK_INCONSISTENT",
    "READBACK_MISSING",
    "READBACK_NOT_COMPARED",
    "READBACK_ORACLE_MISSING",
    "export_rotation",
    "held",
    "measured_readback",
    "print_request",
    "print_readback",
    "print_roles",
]

PRINT_READBACK = "fdm.print_readback"
READBACK_INCONSISTENT = "readback.inconsistent"
READBACK_MISSING = "readback.missing"
READBACK_NOT_COMPARED = "readback.not_compared"
READBACK_ORACLE_MISSING = "readback.oracle_missing"
PRINT_MEASURE = "print"
"""The key of the print pair's measurement: the part's readback and the sha256 of each file read."""
PRINT_FORMATS = ("3mf", "stl")
"""The formats of a part's print pair, in the order of its files."""


def print_roles(pn: str) -> tuple[str, ...]:
    """The roles of part ``pn``'s print files, in :data:`PRINT_FORMATS`' order."""
    return tuple(f"print/{pn}.{each}" for each in PRINT_FORMATS)


def print_request(orientation: str | Mapping[str, Any]) -> MeasureRequest:
    """The measurement that exports the part's print pair in ``orientation``, from its manufactured state, and reads
    both files back: one ``kernel/export`` of both formats, which the build also publishes the files from."""
    arguments = {"formats": list(PRINT_FORMATS), "orientation": orientation, "state": "manufactured"}
    return MeasureRequest(PRINT_MEASURE, "export", arguments)


def export_rotation(orientation: str | Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The ``rotation`` of a ``kernel/export`` part for the orientation an output request carries: the rotation,
    or None for ``as-modelled``, which exports the part as modelled."""
    if isinstance(orientation, Mapping):
        return {"axis": list(orientation["axis"]), "deg": orientation["deg"]}
    return None


def _failed(found: KernelPrintReadback) -> Step:
    named = "; ".join(f"{each.field.value}: {each.message}" for each in found.failures)
    return Step(CheckResultStatus.fail, f"the print files were read back and don't match the part: {named}")


def _step(found: KernelPrintReadback) -> Step:
    if found.status is KernelReadbackStatus.fail and found.failures:
        return _failed(found)  # a failure found is never softened, whatever the row also says
    if found.reason == READBACK_ORACLE_MISSING:
        return unknown(
            "the print files couldn't be read back to confirm them: the build123d kernel environment is missing "
            "lib3mf or trimesh, the libraries that read 3MF and STL files, or lib3mf doesn't load. Run `benchhand "
            "doctor` to see what is missing, then `benchhand setup` to install it",
            READBACK_ORACLE_MISSING,
        )
    if found.reason == READBACK_NOT_COMPARED and found.status is not KernelReadbackStatus.pass_:
        return unknown(
            "the print files were read back, but couldn't be compared with the part's STEP model: the meshes were "
            "too large to compare, or the model has a detail, such as a thin rounded rim, where a correct file "
            "can't be told from a wrong one. Check the 3MF and STL in a slicer before you print",
            READBACK_NOT_COMPARED,
        )
    if found.status is KernelReadbackStatus.unknown:
        return unknown(
            f"the print files weren't read back ({found.reason}), so they aren't confirmed", READBACK_MISSING
        )
    if found.status is KernelReadbackStatus.pass_ and not found.failures and found.reason is None:
        return Step(CheckResultStatus.pass_, "the 3MF and STL print files read back and match the part")
    return unknown(
        f"the readback of the print files contradicts itself ({found.status.value} with {len(found.failures)} "
        f"failures and reason {found.reason}), so the files aren't confirmed. Build again",
        READBACK_INCONSISTENT,
    )


def print_readback(
    pn: str, readback: Sequence[KernelPrintReadback] | None, files: Mapping[str, str] | None = None
) -> CheckResult:
    """The ``fdm.print_readback`` result of part ``pn`` from an export's ``output.readback``; ``files``, the sha256
    of each file read back by its format, join its report."""
    own = [each for each in readback or () if each.pn == pn]
    if not own:
        step = unknown(
            "the print files weren't read back, so they aren't confirmed. A part exported in one format only has "
            "none to read",
            READBACK_MISSING,
        )
    elif len(own) > 1:
        step = unknown(
            f"the print files were read back {len(own)} times, where one is expected, so they aren't confirmed. "
            "Build again",
            READBACK_INCONSISTENT,
        )
    else:
        step = _step(own[0])
    fields = [each.field.value for found in own for each in found.failures]
    report: dict[str, object] = {"fields": fields} if fields else {}
    if files:
        report["files"] = dict(files)
    return finish(pn, PRINT_READBACK, [step], report or None)


def _rows(found: object) -> list[KernelPrintReadback] | None:
    """The readback rows of a print measurement, None when it holds none that read as rows."""
    rows = found.get("readback") if isinstance(found, Mapping) else None
    if not isinstance(rows, list):
        return None
    try:
        return [KernelPrintReadback.model_validate(each) for each in rows]
    except ValidationError:
        return None


def measured_readback(pn: str, found: object) -> CheckResult:
    """The ``fdm.print_readback`` result of part ``pn`` from its :data:`PRINT_MEASURE` measurement: ``unknown``
    with ``readback.missing`` when the build gave none, as when either file wasn't kept."""
    files = found.get("files") if isinstance(found, Mapping) else None
    by_format = {str(key): str(value) for key, value in files.items()} if isinstance(files, Mapping) else None
    return print_readback(pn, _rows(found), by_format)


def held(found: CheckResult, roles: Collection[str]) -> CheckResult:
    """``found``, but a ``fdm.print_readback`` pass whose part's print files aren't both among ``roles``, the roles
    that hold the bytes the build published, is ``unknown`` with ``readback.missing``: it read files the build
    doesn't hold."""
    if found.check != PRINT_READBACK or found.status is not CheckResultStatus.pass_:
        return found
    if all(role in roles for role in print_roles(found.subject)):
        return found
    step = unknown(
        "the print files that were read back aren't the ones the build kept, so the kept files aren't confirmed. "
        "Build again",
        READBACK_MISSING,
    )
    return finish(found.subject, PRINT_READBACK, [step], found.report)
