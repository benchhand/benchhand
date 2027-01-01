# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record beside a topology field (``contracts/solver/topopt.tsp``; design-v8.7 §6 Topology optimisation; K-3,
C-42; M3.21).

It joins what the core holds when a run is done: the request, the build its design space came from, the mesh it kept,
the provider's output and the field's bytes. The version commit and the digests of the STEP and features document the
core copied from that build (:mod:`~benchhand_core.topopt.source`), the mesh digest, the scikit-topt version, the
part, the load cases in terms of the mesh's groups and the keep set are in it, with the density bounds the core read
from the field itself. The provider's own account of the field isn't taken for them, and its figures are held to the
request and the field first (:mod:`~benchhand_core.topopt.figures`). The record is JSON with sorted keys, so two runs
that agree write the same bytes."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from benchhand_contracts import violations
from benchhand_contracts.models.provider.protocol_schema import SolverDensityOutput
from benchhand_contracts.models.solver.topopt_schema import TopoptRecord
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.topopt.errors import Stopped
from benchhand_core.topopt.field import Field
from benchhand_core.topopt.mesh import CoreMesh
from benchhand_core.topopt.plan import GroupPlan
from benchhand_core.topopt.request import TopoptRequest
from benchhand_core.topopt.source import StagedSource

__all__ = ["LABEL", "SCHEMA", "FieldFile", "build_record", "record_bytes"]

SCHEMA = contract_id("solver/topopt.schema.json")
LABEL = "density field; a suggestion, not a solid or a check result"


@dataclass(frozen=True)
class FieldFile:
    """The field the core kept: its file ``name``, its ``data`` and the densities and element ids read from it."""

    name: str
    data: bytes
    field: Field


def build_record(
    request: TopoptRequest,
    staged: tuple[StagedSource, GroupPlan, CoreMesh],
    output: SolverDensityOutput,
    field: FieldFile,
) -> TopoptRecord:
    """The record of ``request``, on the source and mesh the core ``staged`` for its plan, whose run gave ``output``
    and ``field``, both checked already. Raises :class:`~benchhand_core.topopt.errors.Stopped` for a record its
    contract refuses."""
    source, plan, mesh = staged
    density = field.field.density
    features = {each["id"]: each["feature"] for each in plan.groups}
    body: dict[str, Any] = {
        "part": request.source.part,
        "source": {
            "versionCommit": source.source.version_commit,
            "stepSha256": source.built.step.sha256,
            "featuresSha256": source.built.features.sha256,
        },
        "label": LABEL,
        "units": {"length": "mm", "force": "N", "stress": "MPa"},
        "library": {"name": "scikit-topt", "version": output.library_version},
        "mesh": _mesh(mesh, request.size_mm),
        "material": source.material.model_dump(mode="json", by_alias=True),
        "cases": list(plan.cases),
        "keep": [{"group": identifier, "feature": features[identifier]} for identifier in plan.keep],
        "volumeFraction": request.volume_fraction,
        "filterRadiusMm": request.filter_radius_mm,
        "maxIterations": request.max_iterations,
        "converged": output.converged,
        "iterations": output.iterations,
        "compliance": output.compliance,
        "achievedVolumeFraction": output.achieved_volume_fraction,
        "density": {"min": min(density), "max": max(density)},
        "field": {
            "name": field.name,
            "sha256": hashlib.sha256(field.data).hexdigest(),
            "elements": len(density),
        },
    }
    if output.code is not None:
        body["code"] = output.code.value
    found = violations(SCHEMA, body)
    if found:
        raise Stopped.field_invalid(
            f"the topology record breaks its contract at {found[0].pointer or '/'}: {found[0].message}"
        )
    return TopoptRecord.model_validate(body)


def _mesh(mesh: CoreMesh, size_mm: float) -> dict[str, Any]:
    body: dict[str, Any] = {
        "sha256": mesh.mesh_sha256,
        "groupMapSha256": mesh.group_map_sha256,
        "gmshVersion": mesh.output.gmsh_version,
        "sizeMm": size_mm,
        "nodes": mesh.output.nodes,
        "elements": mesh.output.elements,
        "groups": [
            {
                "id": each.id,
                "role": each.role.value,
                "feature": each.feature,
                "nodes": len(each.nodes),
                "elements": len(each.elements),
            }
            for each in mesh.groups.groups
        ],
    }
    if mesh.output.quality is not None:
        body["quality"] = mesh.output.quality.model_dump(mode="json")
    return body


def record_bytes(record: TopoptRecord) -> bytes:
    """The record as the bytes written beside the field: JSON of the contract's own names, keys sorted."""
    document = record.model_dump(mode="json", by_alias=True, exclude_none=True)
    return (json.dumps(document, sort_keys=True, indent=2) + "\n").encode("utf-8")
