<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.21: the topology run in the core

Bead bhn-ni4ib.22. Design-v8.7 §6 (Topology optimisation) and §14 (M3.21). The `topopt-scikit` provider (`solver/density`) was on main with bead bhn-ni4ib.31; the mesh producer (`solver/mesh` of `solver-calculix`) landed with M3.15. This change adds the core's run that joins them, and the record beside the field.

## What landed

- **The run** (`benchhand_core.topopt.run_topopt`). It plans one group for each feature and role (`plan.py`), sends `solver/mesh` to `solver-calculix`, checks the reply and keeps the core's own copy of the mesh and the group map (`mesh.py`), sends `solver/density` to `topopt-scikit` with that copy and never the files the mesh provider wrote, reads the field it gets back (`field.py`), and writes the VTU and its record to the destination, the field first and the record last, each by an atomic rename. The scratch folder of a run, meshes included, is removed when it ends.
- **The record** (`contracts/solver/topopt.tsp`, `record.py`). It names the mesh's digest and the group map's, the gmsh and scikit-topt versions, the part, the units, the load cases in terms of the groups, the keep set, the run's targets and figures, and the density bounds the core read from the field's own bytes. Two runs of one request write the same bytes.
- **Refusals.** A `fail` of either provider, a mesh reply that doesn't match the request (digest, groups, order, counts), a field the core can't read or that holds a density outside 0 to 1, and a destination that can't be written are findings (`codes/topopt.py`). None of them writes a field or a record. The provider's own code, such as `topopt.no_support`, is the outcome's `reason`.

## Verification

- `packages/benchhand-core/tests/topopt/` runs the core's part through the real provider host with fixture providers (`fixtures/fake_solver_provider.py`): the record's content, the copy the density provider is sent, the refusals and the checks of each reply.
- `providers/topopt-scikit/host_tests/test_topopt_run.py` runs the whole flow on `topopt-cantilever` with the real providers, each in the environment its shipped lock builds, and gmsh meshing a STEP it writes. At a volume fraction of 0.4 and a 5 mm mesh the run converged in 44 iterations on 2,290 elements.
- `packages/benchhand-core/tests/api/test_build_tools.py` builds lamp-fdm with both shipped providers discoverable and a builder whose `uv` doesn't exist: no environment is made.

## Known gaps

- Nothing calls `run_topopt` yet. The MCP tool `analysis.topopt` and the remodel loop are M3.22.
- The end-to-end test needs a gmsh and the network. `freecad-qualification.yml` runs it with the bundle's gmsh. A host with neither skips it.
- The lamp-fdm test holds the rule in process, with the shipped manifests. The installed-wheel run of the same rule isn't added.
