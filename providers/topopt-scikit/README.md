# topopt-scikit

The topology provider. It serves one hook, `solver/density`, and optimises a design space's density field with [scikit-topt](https://pypi.org/project/scikit-topt/), pinned to exactly 0.3.15 (Apache-2.0; design-v8.7 §6 Topology optimisation, O25). A field is a suggestion. It is never a solid, a check result or a pass: the agent models a part from it, and FEA checks that part.

- **Input:** `SolverDensityInput`. It names the core's own copy of the mesh and its group map, and the material. It gives the load cases by the map's groups, the groups to keep solid, and the targets. It says where the field goes, beneath `outDir`.
- **Output:** `SolverDensityOutput`. It holds whether the run converged, the iterations, the compliance at each one, the achieved volume fraction, the element count and the scikit-topt version.
- **Artifact:** the field, a VTU with role `density-field`. It holds one `density` from 0 to 1 per volume element, in the mesh's element order, with the mesh's element ids beside it as `element`.

| Run | Output | Coverage | Field |
| --- | --- | --- | --- |
| converged | no code | `unknown`: a field judges nothing | yes |
| reached `maxIterations` | `topopt.not_converged` | `unknown` | yes |
| the cases hold different groups | `topopt.cases_unsupported`, no figures | `fail` | none |
| a case holds no group, a part of the mesh has no held node or held nodes on one line only, or a solve isn't in equilibrium | `topopt.no_support`, no figures | `fail` | none |

The run has converged when the field keeps no more of the volume than `volumeFraction` allows, its largest change from the previous iteration is under 0.01 and the compliance changed by under 0.1 %. The run is SIMP with a penalty of 3 and a Gaussian density filter of `filterRadiusMm`. It uses a Heaviside projection of sharpness 1 and an optimality-criteria update with a move limit of 0.2. scikit-topt does the finite elements, the filter matrix, the projection, the sensitivities and the volume bisection. The provider's own loop drives them, because scikit-topt's optimiser class writes plots and checkpoints and stops on criteria of its own (`src/benchhand_topopt_scikit/run.py`). The volume target holds for the whole design space. The elements on held and loaded nodes and the kept elements stay at density 1, and the rest share what volume is left. Several cases run as one problem over one set of supports, with their compliance averaged, so every case must hold the same groups.

`volumeFraction` is the most the field may keep. The first design is the inverse Heaviside projection of the design elements' share, so the first field keeps exactly the target, and each update's bisection holds the projected volume to it. A field that keeps more than `volumeFraction` + 0.001 is never declared converged, and never returned: the provider answers `internal-error` instead. Every compliance comes from a solve in equilibrium: the stiffness times the displacements gives back the forces to a residual of 10⁻⁶ of their norm, or the run is `topopt.no_support`.

The provider checks the mesh, the group map and every group the request names before it judges the supports. It refuses a request with `invalid-params` before any run in these cases:

- The input breaks `SolverDensityInput`, read as a receiver reads it (protocol section 9).
- `field` isn't a plain path beneath `outDir`.
- The mesh isn't a regular file, isn't a gmsh MSH 4.1 ASCII file of linear tetrahedra, or is over 64 MiB, 100,000 nodes or 100,000 volume elements, or has a line over 64 KiB (`mesh.py`). A tetrahedron's line isn't one tag and four nodes, or its nodes repeat or lie in one plane. Its digest isn't `meshSha256`.
- The group map isn't a regular file of at most 16 MiB, isn't JSON, names one key twice in an object, breaks `SolverGroupMap`, or names another mesh's digest, or a node or element id the mesh lacks (C-25).
- A group the request names isn't in the map, or has another role there. A loaded group holds no node or shares one with a held group of its case, so the support would take part of its force.
- The solid elements leave nothing to design at the volume target.
- The density filter would hold more than 10,000,000 neighbour pairs: `filterRadiusMm` is too large for the mesh. The pairs are counted before the filter's matrix is built.
- The run needs more than the process's memory limit of 4 GiB.

The mesh reader is the provider's own (`mesh.py`), because meshio drops the element tags that the group map names. It reads one line at a time and checks every count a header gives against its cap before it allocates a table, so its memory stays near the mesh's own size. A mesh path that is a FIFO or a device is opened without blocking and refused by its type.

Each run is single-threaded and deterministic. The process sets every thread pool to one thread before numpy loads (`__main__.py`), and nothing in the run is random, so two runs give the same output and the same field bytes. It is bounded by `maxIterations`, at most 200, the mesh caps, the filter's pair limit and a hard memory limit: on Linux the process caps its data segment (`RLIMIT_DATA`) at 4 GiB (`memory.py`), so an allocation past it is a `MemoryError` that the hook answers with `invalid-params`, where the machine would otherwise run out of memory before the host's deadline ends the run. A block of 100,000 tetrahedra peaks at 2.7 GB in its direct solve, and takes about 50 s an iteration. macOS doesn't enforce the limit. Each iteration checks for a cancel and reports its progress. The provider takes one request at a time and requires the `artifacts` feature. scikit-topt imports matplotlib but never draws in a run, so the provider stands a stub in for it (`run.py`): matplotlib's font cache would be a write outside `outDir`.

## Why its own package

scikit-topt brings numba, scipy, matplotlib and scikit-fem. This folder is its own uv project with its own `uv.lock`, outside the root workspace, so none of them enters another environment. Its Python is 3.13 only: scikit-topt 0.3.15 needs a Python below 3.14, and on 3.12 it pulls in pyvista and VTK. No package in the lock is GPL.

## Layout

- `benchhand-provider.toml`: the manifest. Its command is `python -m benchhand_topopt_scikit`, and its environment is `uv` with a hashed lock.
- `src/benchhand_topopt_scikit/provider.py`: the hook. `mesh.py` reads the mesh, `groups.py` checks the group map, resolves the request and checks the supports, `run.py` runs the optimisation and `memory.py` sets the memory limit.
- `locks/requirements.txt`: the lock that the manifest names, written by `lock.py` from `uv.lock`. Every entry is an exact pin with its sha256, so the host installs it from any folder. The provider and the two workspace packages it needs, `benchhand-provider` and `benchhand-contracts`, aren't published: the lock pins each at its version with the empty file's sha256, which no wheel has. From a source checkout the host builds each from the workspace and pins it by its real sha256 (`benchhand_core.providers.environments.workspace`), as for the FreeCAD provider's lock.
- `tests/fixtures/`: `topopt-cantilever`, a 120 × 40 × 10 mm block meshed at 5 mm, with its group map: held at the end face at x = 0, 100 N down on a 10 mm strip at the lower edge of the other end, and a pad on the top face to keep. `cantilever.py` writes both files, the same bytes every time.
- `tests/`: the provider process run through the conformance kit, with real runs on the fixture. `oracle.py` is an independent linear-elastic solve that the runs' loads, supports and compliance are checked against.
- `host_tests/`: the shipped manifest and lock started through the real host, in the root workspace.

## Tests

```sh
task provider-topopt-scikit
```

The task runs `uv run --project providers/topopt-scikit --locked pytest`, then `host_tests/` in the root workspace: the host builds the environment from the shipped lock, which fetches scikit-topt, numba and scipy from the index, and starts the provider. A converged run takes 5 to 10 s, so CI runs the suite in the heavy tier only (`provider-conformance` in `ci.yml`): nightly, in release candidates and on a pull request labelled `ci:heavy`.

## Bumping scikit-topt

1. Read scikit-topt's changelog between the pinned release and the new one. Look for changes to `FEM_SimpLinearElasticity`, `FEMDomain.from_nodes`, `bisection_with_physical_volume`, `build_filter_matrix`, the Heaviside projection and `dC_drho_simp`, which `run.py` calls.
2. In `pyproject.toml`, change `scikit-topt==0.3.15` to the new exact version. `git grep -n '0\.3\.15' providers/topopt-scikit` lists the other places that name it.
3. Run `uv lock --project providers/topopt-scikit`, and check that the lock holds no GPL package.
4. Run `uv run --project providers/topopt-scikit python providers/topopt-scikit/lock.py`. It rewrites `locks/requirements.txt` and the manifest's `sha256`. Run it again after a version change of the provider or of a workspace package it needs.
5. Bump `version` in `pyproject.toml`, in `benchhand-provider.toml` and in `provider.py` (`VERSION`).
6. Run `task provider-topopt-scikit`.

## Not built yet

- The mesh from `solver-calculix` end to end, the record beside the field, and the MCP tool `analysis.topopt` (M3.21, M3.22). The fixture stands in for the mesh that `solver/mesh` writes.
- A release's lock: a release stamps the workspace packages' versions and wheel sha256s into it, as for the FreeCAD provider's lock, and the exact-version licence evidence of every distribution in it, bundled native libraries included.
