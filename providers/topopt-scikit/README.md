# topopt-scikit

The topology provider. It serves one hook, `solver/density`, and optimises a design space's density field with [scikit-topt](https://pypi.org/project/scikit-topt/), pinned to exactly 0.3.15 (Apache-2.0; design-v8.7 §6 Topology optimisation, O25). A field is a suggestion. It is never a solid, a check result or a pass: the agent models a part from it, and FEA checks that part.

- **Input:** `SolverDensityInput`. It names the core's own copy of the mesh and its group map, and the material. It gives the load cases by the map's groups, the groups to keep solid, and the targets. It says where the field goes, beneath `outDir`.
- **Output:** `SolverDensityOutput`. It holds whether the run converged, the iterations, the compliance at each one, the achieved volume fraction, the element count and the scikit-topt version.
- **Artifact:** the field, a VTU with role `density-field`. It holds one `density` from 0 to 1 per volume element, in the mesh's element order, with the mesh's element ids beside it as `element`.

| Run | Output | Coverage | Field |
| --- | --- | --- | --- |
| converged | no code | `unknown`: a field judges nothing | yes |
| reached `maxIterations` | `topopt.not_converged` | `unknown` | yes |
| a case holds no group | `topopt.no_support`, no figures | `fail` | none |
| the cases hold different groups | `topopt.cases_unsupported`, no figures | `fail` | none |

The run has converged when the field's largest change from the previous iteration is under 0.01 and the compliance changed by under 0.1 %. The run is SIMP with a penalty of 3 and a Gaussian density filter of `filterRadiusMm`. It uses a Heaviside projection of sharpness 1 and an optimality-criteria update with a move limit of 0.2. scikit-topt does the finite elements, the filter matrix, the projection, the sensitivities and the volume bisection. The provider's own loop drives them, because scikit-topt's optimiser class writes plots and checkpoints and stops on criteria of its own (`src/benchhand_topopt_scikit/run.py`). The volume target holds for the whole design space. The elements on held and loaded nodes and the kept elements stay at density 1, and the rest share what volume is left. Several cases run as one problem over one set of supports, with their compliance averaged, so every case must hold the same groups.

The provider refuses a request with `invalid-params` before any run in these cases:

- The input breaks `SolverDensityInput`, read as a receiver reads it (protocol section 9).
- `field` isn't a plain path beneath `outDir`.
- The mesh isn't a regular file, isn't a gmsh MSH 4.1 ASCII file of linear tetrahedra, or is over 256 MiB or 200,000 volume elements (`mesh.py`). Its digest isn't `meshSha256`.
- The group map isn't a regular file of at most 64 MiB, breaks `SolverGroupMap`, or names another mesh's digest, or a node or element id the mesh lacks (C-25).
- A group the request names isn't in the map, or has another role there. A loaded group holds no node or shares one with a held group, so the support would take part of its force.
- The solid elements leave nothing to design at the volume target.

The mesh reader is the provider's own (`mesh.py`), because meshio drops the element tags that the group map names.

Each run is single-threaded and deterministic. The process sets every thread pool to one thread before numpy loads (`__main__.py`), and nothing in the run is random, so two runs give the same output and the same field bytes. It is bounded by `maxIterations`, at most 200, and the mesh caps. Each iteration checks for a cancel and reports its progress. The provider takes one request at a time and requires the `artifacts` feature. scikit-topt imports matplotlib but never draws in a run, so the provider stands a stub in for it (`run.py`): matplotlib's font cache would be a write outside `outDir`.

## Why its own package

scikit-topt brings numba, scipy, matplotlib and scikit-fem. This folder is its own uv project with its own `uv.lock`, outside the root workspace, so none of them enters another environment. Its Python is 3.13 only: scikit-topt 0.3.15 needs a Python below 3.14, and on 3.12 it pulls in pyvista and VTK. No package in the lock is GPL.

## Layout

- `benchhand-provider.toml`: the manifest. Its command is `python -m benchhand_topopt_scikit`, and its environment is `uv` with a hashed lock.
- `src/benchhand_topopt_scikit/provider.py`: the hook. `mesh.py` reads the mesh, `groups.py` checks the group map and resolves the request, and `run.py` runs the optimisation.
- `locks/requirements.txt`: the lock that the manifest names, written by `lock.py` from `uv.lock`.
- `tests/fixtures/`: `topopt-cantilever`, a 120 × 40 × 10 mm block meshed at 5 mm, with its group map: held at the end face at x = 0, 100 N down on a 10 mm strip at the lower edge of the other end, and a pad on the top face to keep. `cantilever.py` writes both files, the same bytes every time.
- `tests/`: the provider process run through the conformance kit, with real runs on the fixture.

## Tests

```sh
task provider-topopt-scikit
```

The task runs `uv run --project providers/topopt-scikit --locked pytest`. A converged run takes 5 to 10 s, so CI runs the suite in the heavy tier only (`provider-conformance` in `ci.yml`): nightly, in release candidates and on a pull request labelled `ci:heavy`.

## Bumping scikit-topt

1. Read scikit-topt's changelog between the pinned release and the new one. Look for changes to `FEM_SimpLinearElasticity`, `FEMDomain.from_nodes`, `bisection_with_physical_volume`, `build_filter_matrix`, the Heaviside projection and `dC_drho_simp`, which `run.py` calls.
2. In `pyproject.toml`, change `scikit-topt==0.3.15` to the new exact version. `git grep -n '0\.3\.15' providers/topopt-scikit` lists the other places that name it.
3. Run `uv lock --project providers/topopt-scikit`, and check that the lock holds no GPL package.
4. Run `uv run --project providers/topopt-scikit python providers/topopt-scikit/lock.py`. It rewrites `locks/requirements.txt` and the manifest's `sha256`.
5. Bump `version` in `pyproject.toml`, in `benchhand-provider.toml` and in `provider.py` (`VERSION`).
6. Run `task provider-topopt-scikit`.

## Not built yet

- The mesh from `solver-calculix` end to end, the record beside the field, and the MCP tool `analysis.topopt` (M3.21, M3.22). The fixture stands in for the mesh that `solver/mesh` writes.
- The conformance kit's `call`, `coverage`, cancellation and timeout cases, for the reason `tests/test_conformance.py` gives.
