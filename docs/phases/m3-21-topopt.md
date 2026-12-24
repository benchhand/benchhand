<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.21: the topology run in the core

Bead bhn-ni4ib.22. Design-v8.7 §6 (Topology optimisation) and §14 (M3.21). The `topopt-scikit` provider (`solver/density`) was on main with bead bhn-ni4ib.31; the mesh producer (`solver/mesh` of `solver-calculix`) landed with M3.15. This change adds the core's run that joins them, and the record published with the field.

## What landed

- **The source** (`source.py`). A run names a built part by its build: the build job, the commit of the saved version, and the part. The core checks that build the way `jobs.result` does (`kernel/build_evidence.py`). The job directory must hold that job's receipt for that project and commit, its checks, and every output the receipt lists. The core then copies the part's STEP and features document into the run's own folder, and holds each copy to its receipt row. The features document must hold that part's entry and no other. Each load case the run is asked for must be the saved part's `[[load_case]]` of that id, field for field, in the `part.toml` the version commit holds in git. A build of another version, a features document of another part, or a case another version changed under the same id stops the run before `solver/mesh`. The build's receipt now lists each built part's features document (`store/receipt` 0.3.1).
- **The run** (`benchhand_core.topopt.run_topopt`). It plans one group for each feature and role (`plan.py`). It meshes the core's copy of the STEP with `solver/mesh` on `solver-calculix`, checks the reply and keeps the core's own copy of the mesh and the group map (`mesh.py`). The core reads the mesh's linear tetrahedra itself (`msh.py`): their count and nodes must be the reply's, and every group must hold a node and a volume element of the mesh, so a kept feature that no tetrahedron owns is refused before `solver/density`. It then sends `solver/density` to `topopt-scikit` with that copy, never the files the mesh provider wrote.
- **The checks of a density reply** (`field.py`, `figures.py`). The coverage must be `unknown`. The compliance history must hold one value per iteration, and the run must stay within its iteration limit and its volume fraction. A converged run must meet the provider's 0.1 % compliance criterion. A run that didn't converge must say `topopt.not_converged` and stop at its limit. The field's element ids must each appear once and be exactly the mesh's volume elements, and every kept element must have a density of 1. The core weighs the field by each element's volume: that share must be within the volume fraction asked, and the provider's reported fraction must agree with it. The host refuses a mesh, group map or field over its role's cap before it copies any of it (`providers/solver_reply.py`). The field reader refuses a header that states too many bytes before it inflates any block.
- **The publication** (`publish.py`). The field and its record go to a new folder of the project's topology cache, `.benchhand/cache/topopt/<run>/`. They are written into a staging folder beside it and published together by a no-replace rename. A run folder that exists already is never replaced. A link anywhere on the way is refused. A file system with no atomic no-replace rename is refused with `topopt.write_failed`: there is no fallback of two moves.
- **The record** (`contracts/solver/topopt.tsp`, `record.py`). It names the version commit and the digests of the STEP and features document it came from. It also holds the mesh's digest and the group map's, the gmsh and scikit-topt versions, the part, the units, the load cases in terms of the groups, the keep set, the run's targets and figures, and the density bounds the core read from the field's own bytes.
- **Refusals.** None of these publishes a field or a record:
  - a build that doesn't hold;
  - a `fail` of either provider;
  - a mesh reply that doesn't match the request (digest, groups, order, counts);
  - figures or a field the core can't keep;
  - a run folder that can't be published.

  Each is a finding (`codes/topopt.py`). The provider's own code, such as `topopt.no_support`, is the outcome's `reason`.

## Verification

- `packages/benchhand-core/tests/topopt/` runs the core's part through the real provider host with fixture providers (`fixtures/fake_solver_provider.py`), on a bracket saved and built through a job directory. It covers the record's content, the copies each provider is sent, the build checks, the refusals, each reply's checks, and the publication (a full disk on the record, an existing run folder, a link to an outside folder, no no-replace rename).
- `providers/topopt-scikit/host_tests/test_topopt_run.py` runs the whole flow on `topopt-cantilever` with the real providers, each in the environment its shipped lock builds, and gmsh meshing a STEP it writes into a build job directory. The run is held at a volume fraction of 0.4 and a 5 mm mesh. Its final compliance is compared with that of a uniform density of 0.4 on the same mesh, which comes from a solid run and SIMP's stiffness at 0.4. The early stop is one iteration, which can't converge. `freecad-qualification.yml` runs it with the bundle's gmsh, and its outcome and each case are part of the leg's evidence.
- `packages/benchhand-core/tests/api/test_build_tools.py` builds lamp-fdm with both shipped providers discoverable and a builder whose `uv` doesn't exist: no environment is made.

## Known gaps

- Nothing calls `run_topopt` yet. The MCP tool `analysis.topopt` and the remodel loop are M3.22.
- The end-to-end test needs a gmsh and the network. `freecad-qualification.yml` runs it with the bundle's gmsh. A host with neither skips it.
- The lamp-fdm test holds the rule in process, with the shipped manifests. The installed-wheel run of the same rule isn't added.
- A build made before `store/receipt` 0.3.1 lists no features document of a built part, so a run refuses it until the version is built again.
