# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a topology run is asked (design-v8.7 §6 Topology optimisation; M3.21)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.project.part_schema import LoadCase
from benchhand_contracts.models.provider.protocol_schema import SolverElasticMaterial

__all__ = ["TopoptRequest"]


@dataclass(frozen=True)
class TopoptRequest:
    """One run: the ``part`` whose design space is its ``step`` (with the ``features`` file that resolves the feature
    ids to faces), its ``material``, the load ``cases`` of its part file and the features ``keep`` leaves solid. The
    mesh is asked at ``size_mm``, the field at ``volume_fraction`` with a density filter of ``filter_radius_mm``, and
    the run stops at ``max_iterations``. The field and its record are written in the folder ``destination``, as
    ``<name>.vtu`` and ``<name>.record.json``."""

    part: str
    step: Path
    features: Path
    material: SolverElasticMaterial
    cases: Sequence[LoadCase]
    keep: Sequence[str]
    size_mm: float
    volume_fraction: float
    filter_radius_mm: float
    max_iterations: int
    destination: Path
    name: str = "density"
