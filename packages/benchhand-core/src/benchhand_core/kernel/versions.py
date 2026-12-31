# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The version a kernel tool reads, resolved once per call (spec 016, FR-035, FR-037, FR-065): the types
``kernel.built_version`` fills from a v8 project's saved version and its build. ``Preflight`` is a tool's own
decision on a version before its bundle is verified. The old layout's staged builds and sealed versions went with
that layout (M5.7 slices (e) and (f2))."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.provider.protocol_schema import ExportTree

__all__ = [
    "EXPORT_REFUSED",
    "GEOMETRY_MISSING",
    "Declaration",
    "PartFiles",
    "Preflight",
    "ResolvedVersion",
    "SceneTree",
]

GEOMETRY_MISSING = "kernel.geometry_missing"
EXPORT_REFUSED = "kernel.export_refused"


@dataclass(frozen=True)
class PartFiles:
    """One built part's verified geometry: its STEP and GLB, each an absolute path with the manifest's sha256."""

    pn: str
    step: Path
    step_sha256: str
    glb: Path
    glb_sha256: str


@dataclass(frozen=True)
class Declaration:
    """What a tool reads of a part's record: its print colour as ``#RRGGBB``, its material text, its material's
    density in g/cm3 and its primary process, each None where the record holds none."""

    colour: str | None = None
    material: str | None = None
    density_g_cm3: float | None = None
    process: str | None = None


@dataclass(frozen=True)
class SceneTree:
    """What a v8 version's occurrences are placed from: the scene tree of its saved assembly, which holds every
    occurrence (design-v8.7 §2), as the build assembled it from the version commit's source."""

    tree: ExportTree


@dataclass(frozen=True)
class ResolvedVersion:
    """A version as one call reads it. ``key`` names the version, and ``exports`` its
    folder under ``.benchhand/exports/``. ``placements`` is what its occurrences are placed from, or the finding that
    says why they can't be known. ``hashed_bytes`` is the size on disk of the files its resolution hashes."""

    key: str
    exports: Path
    geometry: Mapping[str, PartFiles]
    declarations: Mapping[str, Declaration]
    placements: SceneTree | Finding
    reads: Mapping[str, str] = field(default_factory=dict)
    findings: tuple[Finding, ...] = ()
    hashed_bytes: int = 0


Preflight = Callable[[ResolvedVersion], Finding | None]
"""A tool's decision on a version before its bundle is verified: the finding that refuses the call, or None."""
