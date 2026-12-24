<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.16: the deck writer and the result parser

Bead bhn-ni4ib.17. Design-v8.7 §6 (Static analysis), §14 (M3.16) and OA-19. The `solver/solve` hook of `providers/solver-calculix` solves one load case on a mesh that `solver/mesh` wrote, at one mesh size. It writes a CalculiX deck for one linear static step, runs ccx once, and reads the displacements, the von Mises stresses, the reaction and each force's resultant back. The convergence over the five levels, the exclusion zone's eligibility rules, `fea.strength` and `fea.stiffness` belong to M3.17.

## What landed

- **The contract** (`contracts/provider/protocol/solver/solve.tsp`, `provider/protocol.schema.json` 2.12.0). `SolverSolveInput` takes the core's copy of the mesh and its group map, as `solver/density` does, with the material, the `held` groups, one `SolverSolveForce` per loaded group and `excludeMm`. `SolverSolveOutput` holds the ccx version, the node count, one `SolverForceCheck` per force (its force, the deck's loads at its group's nodes that aren't held, and ccx's total there), the reaction, the nodes outside the zone, and the largest displacement and stress. The schema refuses either value next to the code `fea.load_mismatch`, so a check can't take a measured value from a solve whose loads don't check.
- **The faces** (`deck.py`, `msh.py`). A group's faces are the triangles of the mesh's physical surface of its id, which `solver/mesh` writes, each one volume element's face on the boundary. The map's nodes and elements must be those of the faces. Faces are never rebuilt from a group's nodes, so the loads and the zone are on the faces the request named.
- **The deck** (`deck.py`). The deck holds the volume's nodes and tetrahedra (`C3D4`, or `C3D10` in ccx's node order), one isotropic material and every held node fixed in every direction. Each force is written as the consistent nodal loads of a uniform traction over its group's faces, integrated against each second-order face's own surface Jacobian, and the loads are summed by node. The material and the totalled sets carry the deck's mark, a digest of the deck, which ccx echoes in both result files.
- **The run and the readback** (`solving.py`, `results.py`). ccx runs single-threaded with its direct solver, in a scratch folder that is removed after, bounded in time and output. The provider reads `job.frd` and `job.dat` a line at a time, within a cap set by the deck's size, and takes only results of this deck: its mark, its mesh, its one step's last increment, with every result block, the `ERROR` block too, of that one increment, each node once with finite values, and the `9999` end record. Anything else is `fea.solver_failed`.
- **The load check** (C-05). Each force is checked on its own: its group's total less the other forces' deck loads at its nodes that aren't held, off its own loads there by more than 0.1 % of them, a zero total under a nonzero force, a force whose 0.1 % the seven printed digits of its group's total can't resolve, a reaction that doesn't balance the deck's loads off the held nodes within 0.1 %, or a nonzero force that moves nothing, is `fea.load_mismatch` with neither value. Faces that share an edge with another loaded face or with the support are checked, not refused.
- **The zone** (`zone.py`). The stress is read over the nodes outside the zone round the faces of the held and loaded groups: a second-order face is measured as 16 flat triangles through points of its curved surface, its nodes among them, each with a bound on how far it lies from the surface. A node is in the zone within `excludeMm` of a point of the surface, or within `excludeMm` less that bound of a triangle, so every node farther than `excludeMm` from every face has its stress read. The triangles sit in a bounding-box tree whose size depends on their number alone.
- **Qualification.** `freecad-qualification.yml` runs `tests/test_solve_ccx.py` in the same step and report as the mesh cases, and `tools/ci/freecad_evidence.py` requires each of its cases.

## Verification

FreeCAD 1.1.4's Linux aarch64 AppImage, its sha256 checked against `catalogue.BUNDLES`, was unpacked as a managed install on Linux aarch64. The provider's lookup took its gmsh 4.15.0 and ccx 2.23. `tests/test_solve_ccx.py` then meshed and solved the fea-beam's STEP and `features.json`, which the kernel wrote for `tests/fixtures/fea-beam`, through the provider as the host starts it, with `BENCHHAND_TEST_GMSH_FROM_FREECAD=1`. All eight cases passed, in two runs. At the finest level, 0.9975 mm, second order, 75,246 nodes:

| Case | Value | Analytic | Off by |
| --- | --- | --- | --- |
| `fea-beam`, largest displacement | 2.0023 mm | F·L³/(3·E·I) = 2.0 mm | +0.11 % |
| `fea-bar`, largest displacement | 0.004980 mm | F·L/(E·A) = 0.005 mm | -0.39 % |
| `fea-beam`, largest von Mises stress outside a 20 mm zone | 4.8004 MPa | 4.8 MPa, 20 mm from the held end | +0.01 % |
| Reaction at the held end | (0, 0, 10.000) N | 10 N | under 1e-9 N |

The stress peak lies at x = 20.01 mm on the face at z = 5, where the zone ends. Each finest-level solve took about 46 s of ccx on one thread. A ccx that strips the deck's `*CLOAD` lines and then runs the real ccx gave `unknown` with `fea.load_mismatch` and neither value. Two solves of one request at level 3 gave the same output. The fea-beam's loaded end and top face, which share an edge, solved with their loads checked, to the largest displacement ccx gives for a deck of the same mesh with the two forces' nodal loads summed by node.

A ninth case, added with the per-force check, puts 10 N down on the loaded end and a small force along Y on the top face, three quarters of 0.1 % of the end's loads on the top's nodes. The deck solved with its loads checked, and a ccx that strips only the Y `*CLOAD` lines gave `fea.load_mismatch` and neither value. The nine cases and the eight real-gmsh mesh cases passed twice more on the final code, with the same bundle.

The reference's bore-load cases port as follows. The load that reaches no node is M3.15's `fea.load_unapplied` (`test_mesh.py`). The solver that drops the loads is the stripped-`*CLOAD` case above, and its stand-in twin is in `test_solve.py`. The zero-result unit cases (`LoadApplication`) run against `solving.load_mismatch`.

## Known gaps

- No core code calls `solver/solve` yet. `fea.strength` and `fea.stiffness` stay `Deferred`, and so each load case reads `check.not_built` until M3.17.
- `fea-bar` is the fea-beam's mesh with its 10 N along the axis, set in the test. No project fixture `tests/fixtures/fea-bar` exists, because nothing in the core runs a solve yet.
- The zone measures a second-order face by 16 flat triangles through points of its surface, and takes their bound off `excludeMm`, so near a curved face it can fall short of the true zone by up to twice that bound, the bound being about a twelfth of a mid-side node's offset from the straight edge between its corners. Where the bound exceeds `excludeMm` only the points of the surface count.
- `probe` stays `unknown` with `fea.solver_unverified`. No capability check runs a known solve and compares it, so a version is still the only evidence the tools work.
- The bundled tools have solved on Linux aarch64 only. The qualification legs cover Linux x86-64 and macOS arm64.
