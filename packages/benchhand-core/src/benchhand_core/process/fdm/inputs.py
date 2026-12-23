# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What every FDM check is given for one part."""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts.models.process.fdm_schema import FdmHints, FdmMachine, FdmMaterial

from benchhand_core.process.plugin import Part, PartMeasurements

__all__ = ["Inputs"]


@dataclass(frozen=True)
class Inputs:
    """The ``part``, its resolved ``material`` sub-table and the project's ``machine`` (None when it has none), and
    what the core ``measured``."""

    part: Part
    material: FdmMaterial | None
    machine: FdmMachine | None
    measured: PartMeasurements

    @property
    def hints(self) -> FdmHints | None:
        """The part's ``[hints.fdm]`` table, None when it has none."""
        hints = self.part.file.hints
        return getattr(hints, "fdm", None) if hints is not None else None
