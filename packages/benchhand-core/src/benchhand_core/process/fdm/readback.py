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
- ``unknown`` with ``readback.oracle_missing`` on a host without lib3mf, whatever status the row claims short of a
  failure found, with ``readback.not_compared`` when the kernel couldn't hold the files' bodies to the STEP within
  its bounded comparison, with ``readback.missing`` when the part has no readback (a part exported in one format has none), and
  with ``readback.inconsistent`` for a readback that contradicts itself, such as a pass with a reason, or a part read
  back twice.

A failure is never softened and an absence is never a pass (constitution V). M3.20 adds the check to the plugin's
expected checks, once a build produces the print files."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.provider.protocol_schema import KernelPrintReadback, KernelReadbackStatus

from benchhand_core.process.fdm.outcome import Step, finish, unknown

__all__ = [
    "PRINT_READBACK",
    "READBACK_INCONSISTENT",
    "READBACK_MISSING",
    "READBACK_NOT_COMPARED",
    "READBACK_ORACLE_MISSING",
    "export_rotation",
    "print_readback",
]

PRINT_READBACK = "fdm.print_readback"
READBACK_INCONSISTENT = "readback.inconsistent"
READBACK_MISSING = "readback.missing"
READBACK_NOT_COMPARED = "readback.not_compared"
READBACK_ORACLE_MISSING = "readback.oracle_missing"


def export_rotation(orientation: str | Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The ``rotation`` of a ``kernel/export`` part for the orientation an output request carries: the rotation,
    or None for ``as-modelled``, which exports the part as modelled."""
    if isinstance(orientation, Mapping):
        return {"axis": list(orientation["axis"]), "deg": orientation["deg"]}
    return None


def _failed(found: KernelPrintReadback) -> Step:
    named = "; ".join(f"{each.field.value}: {each.message}" for each in found.failures)
    return Step(CheckResultStatus.fail, f"the print files read back wrong: {named}")


def _step(found: KernelPrintReadback) -> Step:
    if found.status is KernelReadbackStatus.fail and found.failures:
        return _failed(found)  # a failure found is never softened, whatever the row also says
    if found.reason == READBACK_ORACLE_MISSING:
        return unknown(
            "the kernel host has no lib3mf or trimesh to read the print files back",
            READBACK_ORACLE_MISSING,
        )
    if found.reason == READBACK_NOT_COMPARED and found.status is not KernelReadbackStatus.pass_:
        return unknown(
            "the kernel couldn't hold the print files' bodies to the STEP within its bounded comparison",
            READBACK_NOT_COMPARED,
        )
    if found.status is KernelReadbackStatus.unknown:
        return unknown(f"the readback is unknown with {found.reason}", READBACK_MISSING)
    if found.status is KernelReadbackStatus.pass_ and not found.failures and found.reason is None:
        return Step(CheckResultStatus.pass_, "lib3mf and trimesh read the print files back as asked for")
    return unknown(
        f"the readback is {found.status.value} with {len(found.failures)} failures and reason {found.reason}",
        READBACK_INCONSISTENT,
    )


def print_readback(pn: str, readback: Sequence[KernelPrintReadback] | None) -> CheckResult:
    """The ``fdm.print_readback`` result of part ``pn`` from an export's ``output.readback``."""
    own = [each for each in readback or () if each.pn == pn]
    if not own:
        step = unknown("no print-file readback came back for the part", READBACK_MISSING)
    elif len(own) > 1:
        step = unknown(f"the part was read back {len(own)} times", READBACK_INCONSISTENT)
    else:
        step = _step(own[0])
    fields = [each.field.value for found in own for each in found.failures]
    return finish(pn, PRINT_READBACK, [step], {"fields": fields} if fields else None)
