# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's FDM print settings, per operation, for the mass and derating of spec 9 and the print sheet of spec 36
(spec 005, FR-076).

`print_settings(part)` returns one entry per `fdm` operation of the part's route, in route order. Each holds the
operation's settings as the record states them, its modifier regions and whether the settings are the recommendation
or the user's override. An `fdm` operation that states no print settings still has its entry, with `settings` None,
so a consumer can report NOT_ASSESSED for it instead of mistaking it for a part that isn't printed. A part with no
`fdm` operation, or no route, gives an empty list. The settings are never written into a 3MF (FR-076).
"""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.record import part_schema

from benchhand_core.record.model import Part

__all__ = ["OperationPrintSettings", "print_settings"]

FDM = "fdm"


@dataclass(frozen=True, slots=True)
class OperationPrintSettings:
    """One `fdm` operation's print settings: the operation's id, its settings as stated (None when it states none),
    its modifier regions in record order, and the basis, `recommended` or `override` (None when it states no
    settings)."""

    operation: str
    settings: part_schema.PrintSettings | None
    modifiers: tuple[ContractModel, ...]
    basis: str | None


def print_settings(part: Part) -> list[OperationPrintSettings]:
    """The print settings of each `fdm` operation of `part`, in route order."""
    route = part.intent.route if part.intent is not None else None
    if not isinstance(route, part_schema.Route):
        return []
    return [_entry(operation) for operation in route.root if operation.kind.root == FDM]


def _entry(operation: part_schema.Operation) -> OperationPrintSettings:
    settings = operation.print_settings
    if settings is None:
        return OperationPrintSettings(operation.id, None, (), None)
    return OperationPrintSettings(
        operation.id, settings, tuple(settings.modifiers or ()), settings.basis.value
    )
