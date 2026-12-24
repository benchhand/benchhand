<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.15: meshing and boundary faces

Bead bhn-ni4ib.16. Design-v8.7 §6 (Static analysis), §2 (Features) and §14 (M3.15). The `solver/mesh` hook of `providers/solver-calculix` meshes a part's STEP with gmsh into tetrahedra at a given size and order. It resolves each requested feature id to the STEP's faces through the part's `features.json`, and marks each one as a group. The deck, the solve, the load check and the convergence loop belong to M3.16 and M3.17.

## What landed

- **The hook** (`provider.py`, `meshing.py`). It returns the mesh (MSH 4.1 ASCII) and its group map as artifacts, and `SolverMeshOutput` holds the counts and the mesh quality. The coverage is `unknown` with a mesh and never `pass`, because a mesh judges nothing. It reads the STEP once and stages that copy, and both gmsh runs read the copy. Each run is single-threaded, so two runs give the same mesh byte for byte.
- **Feature ids to faces** (`faces.py`). gmsh reads the staged STEP into OpenCASCADE and ranks its trimmed faces by distance from each witness point. A witness must lie on exactly one face within 1e-6 mm, the kernel's own bound. That face's outward normal at the witness must then match the patch's normal, within a cosine of 1 - 1e-6 (about 0.081 degrees, the part sheet's bound). Any other outcome is `fea.feature_unknown`: a witness on no face or on several, a face with another normal, or a feature the file lacks. The normal only refuses. It never picks one of several faces.
- **Groups and refusals.** A group holds the volume elements with a face on its faces' triangles, and the nodes of those faces. A gmsh run that fails is `fea.mesh_failed`. A `loaded` group that no volume element has a face on is `fea.load_unapplied`.
- **Output paths** (`destinations.py`). An output that names the STEP, the features file or the other output is refused with `invalid-params` before gmsh starts. So is one that resolves outside `outDir` or lies under a file, which would otherwise fail only after gmsh had run. The provider compares paths by what they name on disk. It compares an existing entry by its device and inode. It compares a name not there yet by the nearest existing folder plus the rest of the name, folded as that folder's volume folds names, and it probes each folder once.

## The status layers

A `fail` from the hook belongs to the request, one layer below a check. It says this mesh can't be made. It never says that a part fails a requirement. The rule for whatever reads it:

| The hook gives | The analysis report (`contracts/solver/analysis.tsp`) | `fea.strength` and `fea.stiffness` |
| --- | --- | --- |
| `fail` with `fea.feature_unknown`, `fea.mesh_failed` or `fea.load_unapplied` | `status: failed` with that `code`, and no value | `unknown` with that code, and no `measured` |
| `unknown` with `fea.timeout` | `status: failed` with that `code` | `unknown` with that code |
| `unknown` with `fea.solver_missing` | none: it comes before any solve | `unknown` with that code |
| `unknown` with a mesh | read by the solve (M3.16) | set only by a converged solve |

No core code consumes the hook yet: `fea.strength` and `fea.stiffness` are still `Deferred` in `checks/expected.py`, so each load case reads `check.not_built`. The rule is stated here, in `mesh_hook`'s docstring, in the README and in the `SolverMeshInput` contract. M3.16 implements it.

## Verification

- `tests/test_mesh_gmsh.py` runs the hook with FreeCAD 1.1.4's bundled gmsh 4.15.0 on the fea-beam's STEP and `features.json`, which the kernel wrote for `tests/fixtures/fea-beam`. It meshes all five convergence levels, resolves `fixed` and the force to the two end faces, and covers the review's stale-locator case: the 100 mm beam's `load_end` witness and its +x normal against a revised 110 mm box, refused with `fea.feature_unknown`.
- `tests/test_mesh.py` runs every outcome with a stand-in gmsh. That includes the alias cases: a hard link of the STEP, a link of a folder, and, on a volume that ignores case, the STEP in capitals and two new names that differ only in case. Linux runners skip the case tests, and the nightly macOS job (`macos.yml`) runs them.

## Known gaps

- `features.json` isn't bound to one STEP revision. A stale witness that still lies on one face with the same normal, such as one left on a face that only moved along its own plane, resolves to that face. Binding the features file to its STEP's digest would close that gap. It needs a change to the kernel's writer and to `store/features`.
- The face query and the normals have only run with gmsh 4.15.0 on Linux aarch64. The qualification legs cover Linux x86-64 and macOS arm64.
