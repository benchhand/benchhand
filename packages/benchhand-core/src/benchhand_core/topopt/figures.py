# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the core holds a density run's figures and field to before it records them (design-v8.7 §6 Topology
optimisation, Run; M3.21).

The figures are the provider's account of its run, and the record copies them, so a reply that contradicts itself or
the request is refused, never recorded:

- the compliance history has one value for each iteration, and the run took at most the iterations it was allowed;
- the share of the volume the provider says the field keeps is at most the volume fraction asked, up to the
  provider's ``VOLUME_TOLERANCE``;
- a run that says it converged took two iterations or more, since the criteria compare two, and its last compliance
  changed by under ``COMPLIANCE_TOLERANCE`` of its value, the criterion the provider stops on
  (``benchhand_topopt_scikit.run.converged``): the density change it also stops on isn't in the figures;
- a run that didn't converge says ``topopt.not_converged`` and stopped at its iteration limit, since a run stops
  early only when it converges.

The field the core read is held to the mesh it kept: one value for each of the mesh's volume elements, as the figures
say too, under exactly the mesh's element ids, and every element of a kept group at a density of exactly 1, as the
provider leaves it. The core weighs the field by the volume of each element, as the provider does
(``benchhand_topopt_scikit.run``), and never takes the provider's word for it: that share of the volume must be at
most the volume fraction asked, up to ``VOLUME_TOLERANCE``, and the provider's figure must be that share, up to
``AGREEMENT``, the rounding of two sums of one field."""

from __future__ import annotations

import math

from benchhand_contracts.models.provider.protocol_schema import SolverDensityOutput

from benchhand_core.topopt.errors import Stopped
from benchhand_core.topopt.field import Field
from benchhand_core.topopt.mesh import CoreMesh
from benchhand_core.topopt.plan import GroupPlan

__all__ = [
    "AGREEMENT",
    "COMPLIANCE_TOLERANCE",
    "VOLUME_TOLERANCE",
    "achieved_fraction",
    "check_field",
    "check_figures",
]

COMPLIANCE_TOLERANCE = 0.001
"""The relative change of the compliance between the last two iterations under which a run has converged: 0.1 %."""
VOLUME_TOLERANCE = 1e-3
"""How far the field's share of the volume may pass the volume fraction asked."""
AGREEMENT = 1e-6
"""How far the provider's achieved volume fraction may be from the one the core weighs from the field and the mesh."""
NOT_CONVERGED = "topopt.not_converged"


def check_figures(output: SolverDensityOutput, volume_fraction: float, max_iterations: int) -> None:
    """Raise :class:`~benchhand_core.topopt.errors.Stopped` unless ``output``, the figures of a run asked for
    ``volume_fraction`` within ``max_iterations``, keeps the rules above."""
    iterations, compliance, achieved = output.iterations, output.compliance, output.achieved_volume_fraction
    if iterations is None or compliance is None or achieved is None:
        raise Stopped.field_invalid("the solver/density output of a field has no run figures")
    if not 1 <= iterations <= max_iterations or len(compliance) != iterations:
        raise Stopped.field_invalid(
            f"the solver/density output says {iterations} iterations of a limit of {max_iterations}, with "
            f"{len(compliance)} compliance values"
        )
    if not achieved <= volume_fraction + VOLUME_TOLERANCE:
        raise Stopped.field_invalid(
            f"the field keeps {achieved} of the volume, over the volume fraction of {volume_fraction} asked"
        )
    code = None if output.code is None else output.code.value
    if output.converged:
        _check_converged(compliance)
    elif code != NOT_CONVERGED or iterations != max_iterations:
        raise Stopped.field_invalid(
            f"the solver/density output stops short of convergence after {iterations} of {max_iterations} "
            f"iterations with the code {code}, but a run that doesn't converge runs to its limit with "
            f"{NOT_CONVERGED}"
        )


def _check_converged(compliance: list[float]) -> None:
    last = compliance[-1]
    change = abs(last - compliance[-2]) if len(compliance) >= 2 else None
    if change is None or not change < COMPLIANCE_TOLERANCE * last:
        raise Stopped.field_invalid(
            f"the solver/density output says the run converged, but its last compliance change, {change}, isn't "
            f"under {COMPLIANCE_TOLERANCE} of its last compliance, {last}"
        )


def check_field(
    field: Field, output: SolverDensityOutput, mesh: CoreMesh, asked: tuple[GroupPlan, float]
) -> None:
    """Raise :class:`~benchhand_core.topopt.errors.Stopped` unless ``field`` holds one value for each volume element
    of ``mesh``, under its ids, as ``output`` says, each element of the plan's kept groups at a density of exactly 1,
    and the share of the volume it keeps is at most the volume fraction asked and the one ``output`` says."""
    plan, volume_fraction = asked
    count = len(field.density)
    if not count == output.elements == mesh.output.elements:
        raise Stopped.field_invalid(
            f"the field holds {count} values, the output says {output.elements} and the mesh has "
            f"{mesh.output.elements} volume elements"
        )
    density = dict(zip(field.elements, field.density, strict=True))
    foreign = sorted(density.keys() ^ mesh.cells.volume.keys())
    if foreign:
        raise Stopped.field_invalid(
            f"the field's element ids aren't the mesh's volume elements: {len(foreign)} are in one and not the "
            f"other, such as {foreign[0]}"
        )
    kept = {
        element.root for group in mesh.groups.groups if group.id in plan.keep for element in group.elements
    }
    soft = sorted(element for element in kept if density.get(element) != 1.0)
    if soft:
        shown = ", ".join(str(element) for element in soft[:5])
        raise Stopped.field_invalid(
            f"the field leaves {len(soft)} elements of a kept group missing or below a density of 1, such as {shown}"
        )
    _check_volume(achieved_fraction(density, mesh.cells.volume), output, volume_fraction)


def achieved_fraction(density: dict[int, float], volume: dict[int, float]) -> float:
    """The share of the mesh's volume the field ``density`` keeps: each element's density weighed by its volume."""
    return math.fsum(density[element] * each for element, each in volume.items()) / math.fsum(volume.values())


def _check_volume(achieved: float, output: SolverDensityOutput, volume_fraction: float) -> None:
    said = output.achieved_volume_fraction
    if not achieved <= volume_fraction + VOLUME_TOLERANCE:
        raise Stopped.field_invalid(
            f"the field keeps {achieved:.6f} of the mesh's volume, over the volume fraction of {volume_fraction} "
            f"asked by more than {VOLUME_TOLERANCE}"
        )
    if said is None or not abs(said - achieved) <= AGREEMENT:
        raise Stopped.field_invalid(
            f"the solver/density output says the field keeps {said} of the volume, but the field keeps "
            f"{achieved:.6f} of the mesh's volume"
        )
