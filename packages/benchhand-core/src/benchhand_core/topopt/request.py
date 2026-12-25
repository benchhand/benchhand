# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a topology run is asked (design-v8.7 §6 Topology optimisation; M3.21)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

__all__ = ["BuildSource", "TopoptRequest"]


@dataclass(frozen=True)
class BuildSource:
    """The build a run's design space comes from: the build job ``job_id`` of the saved version whose commit is
    ``version_commit``, and its built ``part``, whose STEP and features document that build's receipt lists."""

    job_id: str
    version_commit: str
    part: str


@dataclass(frozen=True)
class TopoptRequest:
    """One run: the built part ``source``, whose solid is the design space, the ids of the load ``cases`` of its
    saved part file (every case when empty) and the features ``keep`` leaves solid. The cases and the material come
    from the saved version, never from the caller. The mesh is asked at ``size_mm``, the field at
    ``volume_fraction`` with a density filter of ``filter_radius_mm``, and the run stops at ``max_iterations``. The
    field and its record are published together in the new folder ``run`` of the project's topology cache,
    ``.benchhand/cache/topopt/<run>/``; a new ULID when ``run`` is None."""

    source: BuildSource
    cases: Sequence[str]
    keep: Sequence[str]
    size_mm: float
    volume_fraction: float
    filter_radius_mm: float
    max_iterations: int
    run: str | None = None
