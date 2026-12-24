<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.16: the deck writer and the result parser

Bead bhn-ni4ib.17. Design-v8.7 §6 (Static analysis), §14 (M3.16) and OA-19. The `solver/solve` hook of `providers/solver-calculix` solves one load case on a mesh that `solver/mesh` wrote, at one mesh size. It writes a CalculiX deck for one linear static step, runs ccx once, and reads the displacements, the von Mises stresses, the reaction and each force's resultant back. The convergence over the five levels, the exclusion zone's eligibility rules, `fea.strength` and `fea.stiffness` belong to M3.17.

## What landed

- **The contract** (`contracts/provider/protocol/solver/solve.tsp`, `provider/protocol.schema.json` 2.12.0). `SolverSolveInput` takes the core's copy of the mesh and its group map, as `solver/density` does, with the material, the `held` groups, one `SolverSolveForce` per loaded group and `excludeMm`. `SolverSolveOutput` holds the ccx version, the node count, one `SolverForceCheck` per force, the reaction, the nodes outside the zone, and the largest displacement and stress. The schema refuses either value next to the code `fea.load_mismatch`, so a check can't take a measured value from a solve whose loads don't check.
- **The deck** (`deck.py`). The deck holds the volume's nodes and tetrahedra (`C3D4`, or `C3D10` in ccx's node order), one isotropic material and every held node fixed in every direction. Each force is written as the consistent nodal loads of a uniform traction over its group's faces.
- **The run and the readback** (`solving.py`, `results.py`). ccx runs single-threaded with its direct solver, in a scratch folder that is removed after, bounded in time and output. The provider reads the displacement and the stress at each node from `job.frd`, and the total force at the held nodes and at each loaded group's nodes from `job.dat`.
- **The load check** (C-05). A resultant off its force by more than 0.1 %, a reaction that doesn't balance the forces within 0.1 %, or a nonzero force that moves nothing, is `fea.load_mismatch` with neither value.
- **The zone** (`zone.py`). The stress is read over the nodes farther than `excludeMm` from every face of a held or loaded group, measured to the faces' triangles.
- **Qualification.** `freecad-qualification.yml` runs `tests/test_solve_ccx.py` in the same step and report as the mesh cases, and `tools/ci/freecad_evidence.py` requires each of its cases.

## Verification

FreeCAD 1.1.4's Linux aarch64 AppImage, its sha256 checked against `catalogue.BUNDLES`, was unpacked as a managed install on Linux aarch64. The provider's lookup took its gmsh 4.15.0 and ccx 2.23. `tests/test_solve_ccx.py` then meshed and solved the fea-beam's STEP and `features.json`, which the kernel wrote for `tests/fixtures/fea-beam`, through the provider as the host starts it, with `BENCHHAND_TEST_GMSH_FROM_FREECAD=1`. All seven cases passed. At the finest level, 0.9975 mm, second order, 75,246 nodes:

| Case | Value | Analytic | Off by |
| --- | --- | --- | --- |
| `fea-beam`, largest displacement | 2.0023 mm | F·L³/(3·E·I) = 2.0 mm | +0.11 % |
| `fea-bar`, largest displacement | 0.004980 mm | F·L/(E·A) = 0.005 mm | -0.39 % |
| `fea-beam`, largest von Mises stress outside a 20 mm zone | 4.8004 MPa | 4.8 MPa, 20 mm from the held end | +0.01 % |
| Reaction at the held end | (0, 0, 10.000) N | 10 N | under 1e-9 N |

The stress peak lies at x = 20.01 mm on the face at z = 5, where the zone ends. Each finest-level solve took about 46 s of ccx on one thread. A ccx that strips the deck's `*CLOAD` lines and then runs the real ccx gave `unknown` with `fea.load_mismatch` and neither value. Two solves of one request at level 3 gave the same output.

The reference's bore-load cases port as follows. The load that reaches no node is M3.15's `fea.load_unapplied` (`test_mesh.py`). The solver that drops the loads is the stripped-`*CLOAD` case above, and its stand-in twin is in `test_solve.py`. The zero-result unit cases (`LoadApplication`) run against `solving.load_mismatch`.

## Known gaps

- No core code calls `solver/solve` yet. `fea.strength` and `fea.stiffness` stay `Deferred`, and so each load case reads `check.not_built` until M3.17.
- `fea-bar` is the fea-beam's mesh with its 10 N along the axis, set in the test. No project fixture `tests/fixtures/fea-bar` exists, because nothing in the core runs a solve yet.
- A resultant is ccx's total over every node of its group. A loaded group that shares nodes with a held group or another loaded one reads more than its own force, so such a solve is `fea.load_mismatch`. That refusal is fail-closed: no value is credited, but a part with adjacent loaded and held faces gets no solve. Splitting the shared nodes' forces would close the gap.
- The zone is measured to each face's flat triangles, so on a curved second-order face the distance can be off by up to a mid-side node's offset.
- `probe` stays `unknown` with `fea.solver_unverified`. No capability check runs a known solve and compares it, so a version is still the only evidence the tools work.
- The bundled tools have solved on Linux aarch64 only. The qualification legs cover Linux x86-64 and macOS arm64.
