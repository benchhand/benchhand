# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of a topology run (design-v8.7 §6 Topology optimisation; M3.21).

The provider's own refusals (``topopt.no_support``, ``topopt.cases_unsupported`` and the mesh hook's ``fea.*`` codes)
are the coverage reasons of the hooks, kept as the reason of a run's outcome: they aren't registered here."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "topopt.cancelled": "the topology job accepted a cancel after the density run and before the field was published, so no field or record was published",
    "topopt.density_refused": "the density provider refused the run or finished it with no field, and the finding's message is its reason, which starts with its own code",
    "topopt.field_invalid": "a density result or field the core can't keep: figures that contradict each other, the request or the convergence criterion, figures that disagree with the mesh or the field, a field it can't read, one holding a density outside 0 to 1 or element ids that aren't each listed once or aren't exactly the mesh's volume elements, a kept element missing or below 1, a field whose share of the mesh's volume is over the volume fraction asked or isn't the one the provider says, or a record its contract refuses",
    "topopt.job_unavailable": "analysis.topopt runs only as a job, and the surface it was called on runs no jobs, so nothing ran",
    "topopt.material_missing": "the saved part names no material, or its material in the version commit's materials.toml states no e_mpa and nu under [<id>.mechanical] that a density run accepts, so nothing is meshed",
    "topopt.mesh_invalid": "a solver/mesh reply the core can't use: no unknown mesh with its output, artifacts that aren't one mesh and one group map, a group map or counts that don't match the mesh or the request, a mesh the core can't read as linear tetrahedra, or a group, a kept one above all, with no node or no volume element of the mesh",
    "topopt.mesh_refused": "the mesh provider refused to mesh the design space, and the finding's message is its reason, which starts with its own code",
    "topopt.source_invalid": "the features document of the built part a run names isn't a store/features document holding that part's entry alone, or a load case the run is asked for isn't the saved part's, field for field, at the build's version commit, or is one of two or more cases of one id there, so nothing is meshed",
    "topopt.superseded": "an analysis.topopt or model.build of the project's newest mainline version cancelled a topology run this server ran of an older mainline version, or found it past its commit point, so only the newer version's run counts",
    "topopt.write_failed": "the field and its record couldn't be published as a new folder of the topology cache: a folder on the way is a link, the run's folder is there already, the file system has no atomic no-replace rename or a write failed, or the project folder at the run's path is a link or another folder than the one the run started in, so neither is kept",
}
