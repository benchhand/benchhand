# topopt-scikit

The topology provider. It serves one hook, `solver/density`, and optimises a design space's density field with [scikit-topt](https://pypi.org/project/scikit-topt/), pinned to exactly 0.3.15 (Apache-2.0; design-v8.7 §6 Topology optimisation, O25). A field is a suggestion. It is never a solid, a check result or a pass: the agent models a part from it, and FEA checks that part.

- **Input:** `SolverDensityInput`. It names the core's own copy of the mesh and its group map, and the material. It gives the load cases by the map's groups, the groups to keep solid, and the targets. It says where the field goes, beneath `outDir`.
- **Output:** `SolverDensityOutput`. It holds whether the run converged, the iterations, the compliance at each one, the achieved volume fraction, the element count and the scikit-topt version.
- **Artifact:** the field, a VTU with role `density-field`. It holds one `density` from 0 to 1 per volume element, in the mesh's element order, with the mesh's element ids beside it as `element`.

The host checks both bodies too (`benchhand_core.providers.density`), as it does for `cad-app/unfold`. Before it sends a request, it refuses an input that breaks `SolverDensityInput`, a `field` that isn't a plain path beneath `outDir`, and a `field` that is the `mesh` or the `groupMap` or lies inside one. As the result arrives, it refuses an output that breaks `SolverDensityOutput`, a result without an output, a `pass`, a run with figures that doesn't list its verified `density-field` at the input's `field`, and a refusal that lists one.

| Run | Output | Coverage | Field |
| --- | --- | --- | --- |
| converged | no code | `unknown`: a field judges nothing | yes |
| reached `maxIterations` | `topopt.not_converged` | `unknown` | yes |
| the cases hold different groups | `topopt.cases_unsupported`, no figures | `fail` | none |
| a case holds no group, a part of the mesh has no held node or held nodes on one line only, or a solve isn't in equilibrium | `topopt.no_support`, no figures | `fail` | none |

A part of the mesh is a set of elements joined by shared faces. Two blocks that meet only at a node or along an edge are two parts, since that join is a hinge, and each needs its own supports.

The run has converged when the field keeps no more of the volume than `volumeFraction` allows, its largest change from the previous iteration is under 0.01 and the compliance changed by under 0.1 %. The run is SIMP with a penalty of 3 and a Gaussian density filter of `filterRadiusMm`. It uses a Heaviside projection of sharpness 1 and an optimality-criteria update with a move limit of 0.2. scikit-topt does the finite elements, the filter matrix, the projection, the sensitivities and the volume bisection. The provider's own loop drives them, because scikit-topt's optimiser class writes plots and checkpoints and stops on criteria of its own (`src/benchhand_topopt_scikit/run.py`). The volume target holds for the whole design space. The elements on held and loaded nodes and the kept elements stay at density 1, and the rest share what volume is left. Several cases run as one problem over one set of supports, with their compliance averaged, so every case must hold the same groups.

`volumeFraction` is the most the field may keep. The first design is the inverse Heaviside projection of the design elements' share, so the first field keeps exactly the target, and each update's bisection holds the projected volume to it. A field that keeps more than `volumeFraction` + 0.001 is never declared converged, and never returned: the provider answers `internal-error` instead. Every compliance comes from a solve in equilibrium: the stiffness times the displacements gives back the forces to a residual of 10⁻⁶ of their norm, or the run is `topopt.no_support`.

The provider checks the mesh, the group map and every group the request names before it judges the supports. It refuses a request with `invalid-params` before any run in these cases:

- The input breaks `SolverDensityInput`, read as a receiver reads it (protocol section 9).
- `field` isn't a plain path beneath `outDir`, or it is the mesh or the group map, or lies inside one: publishing the field renames a new file onto its name, which would replace the input. The paths are compared resolved, and as files when both exist.
- The mesh isn't a regular file, isn't a gmsh MSH 4.1 ASCII file of linear tetrahedra, or is over 64 MiB, 100,000 nodes or 100,000 volume elements, or has a line over 64 KiB (`mesh.py`). A node or element tag isn't positive. A tetrahedron's line isn't one tag and four nodes, or its nodes repeat or lie in one plane. Its digest isn't `meshSha256`.
- The group map isn't a regular file of at most 16 MiB, isn't JSON, names one key twice in an object, breaks `SolverGroupMap`, or names another mesh's digest, or a node or element id the mesh lacks (C-25).
- A group the request names isn't in the map, or has another role there. A loaded group holds no node or shares one with a held group of its case, so the support would take part of its force.
- The solid elements leave nothing to design at the volume target.
- The density filter would hold more than 10,000,000 neighbour pairs: `filterRadiusMm` is too large for the mesh. The pairs are counted before the filter's matrix is built.

The mesh reader is the provider's own (`mesh.py`), because meshio drops the element tags that the group map names. It reads one line at a time and checks every count a header gives against its cap before it allocates a table, so its memory stays near the mesh's own size. A mesh path that is a FIFO or a device is opened without blocking and refused by its type.

Each run is single-threaded and deterministic. Each process sets every thread pool to one thread before numpy loads (`startup.py`), and nothing in the run is random, so two runs give the same output and the same field bytes. It is bounded by `maxIterations`, at most 200, the mesh caps, the filter's pair limit and a memory limit of 4 GiB, held three ways (`memory.py`):

- **Estimate.** Before the run starts, the provider estimates its peak from the mesh's element and node counts, fitted above every block measured, from 16,464 to 196,608 elements. A compact block of about 97,000 elements peaks at 2.7 GiB and a slab of as many at 1.6 GiB; the estimate of either is about 3 GiB. A mesh whose estimate is over the limit isn't run.
- **Watchdog.** The run is a child process (`solve.py`, `child.py`). Every 0.1 s the provider reads its resident memory, from `/proc` on Linux and from `ps` elsewhere, and kills it past the limit. macOS accepts `RLIMIT_DATA` but doesn't enforce it, so there the watchdog is the bound.
- **Process limit.** Each process caps its data segment (`RLIMIT_DATA`) at the limit, which Linux enforces, so an allocation past it is a `MemoryError` in the run.

Each gives the same answer: `input-unsupported`, which the host records as `provider.input_unsupported` with UNKNOWN coverage, with the evidence in `data.detail` and "use a coarser mesh or a smaller filterRadiusMm" as its fix. No field is written. The child stays in the provider's process group, so the host's kill of that group ends it too, and it exits when the provider's end of its pipe closes. Every 0.1 s the provider also checks for a cancel, and kills the child on one. Each iteration reports its progress. The provider takes one request at a time and requires the `artifacts` feature. scikit-topt imports matplotlib but never draws in a run, so the provider stands a stub in for it (`run.py`): matplotlib's font cache would be a write outside `outDir`.

## Why its own package

scikit-topt brings numba, scipy, matplotlib and scikit-fem. This folder is its own uv project with its own `uv.lock`, outside the root workspace, so none of them enters another environment. Its Python is 3.13 only: scikit-topt 0.3.15 needs a Python below 3.14, and on 3.12 it pulls in pyvista and VTK. No package in the lock is GPL.

## Layout

- `packages/benchhand-core/src/benchhand_core/providers/builtin/topopt-scikit/benchhand-provider.toml`: the manifest, package data of `benchhand-core`, so an installed benchhand finds the provider built-in as a checkout does. Its command is `python -m benchhand_topopt_scikit`, and its environment is `uv` with a hashed lock.
- `src/benchhand_topopt_scikit/provider.py`: the hook. `mesh.py` reads the mesh, `groups.py` checks the group map, resolves the request and checks the supports, and `memory.py` holds the memory limit. `solve.py` starts the run's child process (`child.py`) and watches it, `run.py` runs the optimisation in it, and `outcomes.py` holds what the child sends back.
- `requirements.txt` beside the manifest: the lock that it names, written by `lock.py` from `uv.lock`. Every entry is an exact pin with its sha256. The provider and the two workspace packages it needs, `benchhand-provider` and `benchhand-contracts`, have no wheel at the source lock's pins: the lock pins each at its version with the empty file's sha256, which no wheel has. A candidate's wheels are on no index for rc.1 to rc.9, and on PyPI from rc.10 once its upload is approved. A release stamps each pin with its version and its release wheel's sha256 (`tools/release/release_gate/dist.py`), and the release workflow (`release.yml`) builds `benchhand-topopt-scikit` from this folder, so a release's wheelhouse installs the lock as it is (`tests/test_release_providers.py`). Before a release only a source checkout installs it, from the built-in manifest: there the host builds each package from the workspace and pins it by its wheel's real sha256, for the distributions its `CHECKOUT_PROVIDERS` entry lists (`benchhand_core.freecad.workspace`). A copy of the manifest listed elsewhere gets its lock as it is, and the placeholder pins fail its build.
- `tests/fixtures/`: `topopt-cantilever`, a 120 × 40 × 10 mm block meshed at 5 mm, with its group map: held at the end face at x = 0, 100 N down on a 10 mm strip at the lower edge of the other end, and a pad on the top face to keep. `cantilever.py` writes both files, the same bytes every time.
- `tests/`: the provider process run through the conformance kit, with real runs on the fixture. `oracle.py` is an independent linear-elastic solve that the runs' loads, supports and compliance are checked against.
- `packages/benchhand-core/src/benchhand_core/topopt/`: the core's run. It takes a built part by its build job, version commit and part. It checks that build as `jobs.result` does, and copies the part's STEP and features document out of it, each held to its receipt row (`source.py`). It meshes that STEP through `solver-calculix` (`solver/mesh`, one group for each feature and role, `plan.py`), checks the mesh reply and keeps its own copy of the mesh and the group map (`mesh.py`). It sends `solver/density` that copy and never the files the mesh provider wrote. It reads the field it gets back and holds the figures and the field to the request and the mesh (`field.py`, `figures.py`). It then publishes the VTU with its record, `density.record.json` (`record.py`, `contracts/solver/topopt.tsp`), together as a new folder of `.benchhand/cache/topopt/` (`publish.py`). The record names the version commit, the STEP's and features document's digests, the mesh's digest, the scikit-topt version, the part, the load cases in terms of the mesh's groups and the keep set, with the density bounds the core read from the field. A build that doesn't hold, a refusal of either provider, or a reply the core can't use is a finding (`codes/topopt.py`), and nothing is published.
- `host_tests/`: the shipped manifest and lock started through the real host, in the root workspace: the edge `benchhand` builds from a checkout finds this manifest built-in, with no settings of the user's. `test_topopt_run.py` runs the core's whole flow on `topopt-cantilever` as gmsh writes it to a STEP, with the real `solver-calculix` and this provider, each in its own environment. It needs a gmsh of a version `solver-calculix` accepts, and skips without one unless `BENCHHAND_TEST_GMSH_FROM_FREECAD=1`.

## Tests

```sh
task provider-topopt-scikit
```

The task runs `uv run --project providers/topopt-scikit --locked pytest`, then `host_tests/` in the root workspace: the host builds the environment from the shipped lock, which fetches scikit-topt, numba and scipy from the index, and starts the provider. A converged run takes 5 to 10 s, so CI runs the suite in the heavy tier only (`provider-conformance` in `ci.yml`): nightly, in release candidates and on a pull request labelled `ci:heavy`.

## Bumping scikit-topt

1. Read scikit-topt's changelog between the pinned release and the new one. Look for changes to `FEM_SimpLinearElasticity`, `FEMDomain.from_nodes`, `bisection_with_physical_volume`, `build_filter_matrix`, the Heaviside projection and `dC_drho_simp`, which `run.py` calls.
2. In `pyproject.toml`, change `scikit-topt==0.3.15` to the new exact version. `git grep -n '0\.3\.15' providers/topopt-scikit` lists the other places that name it.
3. Run `uv lock --project providers/topopt-scikit`, and check that the lock holds no GPL package.
4. Run `uv run --project providers/topopt-scikit python providers/topopt-scikit/lock.py`. It rewrites the built-in `requirements.txt` and the manifest's `sha256`. Run it again after a version change of the provider or of a workspace package it needs.
5. Bump `version` in `pyproject.toml`, in the built-in `benchhand-provider.toml` and in `provider.py` (`VERSION`).
6. Run `task provider-topopt-scikit`.

## Not built yet

- A release's licence evidence: the exact-version licence of every distribution in the lock, bundled native libraries included.
