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
    "topopt.field_invalid": "a density result or field the core can't keep: figures that contradict each other, the request or the convergence criterion, figures that disagree with the mesh or the field, a field it can't read, one holding a density outside 0 to 1 or element ids that aren't each listed once, a kept element missing or below 1, or a record its contract refuses",
    "topopt.mesh_invalid": "a solver/mesh reply the core can't use: no unknown mesh with its output, artifacts that aren't one mesh and one group map, or a group map or counts that don't match the mesh or the request",
    "topopt.mesh_refused": "the mesh provider refused to mesh the design space, and the finding's message is its reason, which starts with its own code",
    "topopt.source_invalid": "the features document of the built part a run names isn't a store/features document holding that part's entry alone, so nothing is meshed",
    "topopt.write_failed": "the field and its record couldn't be published as a new folder of the topology cache: a folder on the way is a link, the run's folder is there already or a write failed, so neither is kept",
}
