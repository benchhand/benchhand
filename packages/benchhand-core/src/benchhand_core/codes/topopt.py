# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of a topology run (design-v8.7 §6 Topology optimisation; M3.21).

The provider's own refusals (``topopt.no_support``, ``topopt.cases_unsupported`` and the mesh hook's ``fea.*`` codes)
are the coverage reasons of the hooks, kept as the reason of a run's outcome: they aren't registered here."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "topopt.density_refused": "the density provider refused the run or finished it with no field, and the finding's message is its reason, which starts with its own code",
    "topopt.field_invalid": "a density result or field the core can't keep: figures that disagree with the mesh or the field, a field it can't read or one holding a density outside 0 to 1, or a record its contract refuses",
    "topopt.mesh_invalid": "a solver/mesh reply the core can't use: no unknown mesh with its output, artifacts that aren't one mesh and one group map, or a group map or counts that don't match the mesh or the request",
    "topopt.mesh_refused": "the mesh provider refused to mesh the design space, and the finding's message is its reason, which starts with its own code",
    "topopt.write_failed": "the field or its record couldn't be written to the run's destination, so neither is kept",
}
