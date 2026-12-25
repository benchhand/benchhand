<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.18: static analysis on the lamp, from installed wheels

Bead bhn-ni4ib.19. Design-v8.7 §14 (M3.18, O21) with C-04, C-06 and C-31. M3.17 (#1252) solves a load case on a stand-in kernel and a box. This change builds a load case of the real lamp through an installed candidate's `model.build`, on the real kernel-cadquery and the real gmsh and ccx, and records what that gives.

## What landed

- **`tests/fixtures/lamp-fdm-fea`.** A copy of `lamp-fdm` that differs in three files, which `tests/test_lamp_fixtures.py` pins:
  - `parts/LMP-0001/part.toml` has the load case `head`: the two mounting slots and their counterbores held, and 7.85 N (0.8 kg × 9.81) down on `seat`, the bore at the pivot.
  - `materials.toml` gives `petg` `e_mpa = 2000`, `nu = 0.35` and `strength_mpa = 40`. `lamp-fdm` has no elastic data, so its load case would read `fea.material_missing`.
  - `requirements.toml` adds REQ-102, `safety_factor` at least 2, `verified_by` the `fea.strength` pair of `LMP-0001/head`. REQ-004 is unchanged and unbound [C-04].
  `lamp-fdm` has no load case and is untouched, so M4.5 and M4.6 don't change for it.
- **A defect in `solver/mesh`, found by the first real run.** Every level of the lamp's base plate was `fea.solver_failed`: ccx refused the deck with `*ERROR in e_c3d: nonpositive jacobian`, at all five sizes, with the 0.6 mm engraving removed too. gmsh's default second-order mesh puts the mid-side nodes of a boundary element on the curved surface. Where an element's size passes the radius of a bore or a fillet, the element turns inside out. The fea-beam is planar, so no earlier real run met it. `-optimize_ho` repairs the elements but gives a different mesh on each run (two runs of one request, one host: different mesh bytes, different stress at levels 1 and 2), which breaks the provider's same-request, same-bytes rule and the acceptance "two clean runs give identical numbers". `solver/mesh` now passes `-setnumber Mesh.SecondOrderLinear 1` for a second-order mesh, so every element is straight-sided. That is valid wherever its four corners are, byte-identical between runs, and a no-op for a planar part: the fea-beam's real-tool suites (`test_mesh_gmsh.py`, `test_solve_ccx.py`) pass unchanged.
- **Two wheel cases** in `tests/test_release_providers.py`, on two clean builds of `lamp-fdm-fea` (each its own project, caches and part cache) through the installed `benchhand mcp`. They skip without a gmsh and a ccx on `PATH`. `freecad-qualification.yml` runs them on each platform leg with the bundle's tools first on `PATH`, in their own JUnit report, and `tools/ci/freecad_evidence.py` requires each case passed.

## Result on w2 (Linux aarch64, FreeCAD 1.1.4's bundled gmsh 4.15.0 and ccx 2.23)

Both clean builds gave `fea.strength` and `fea.stiffness` on `LMP-0001/head` `unknown` with `fea.not_converged`, and no `measured`. Their reports are equal in every number. The five levels, `solver-calculix`'s hooks timed one after another on one thread (one run, with another job on the host during level 5, so the times are indicative):

| Level | Mesh size (mm) | Nodes | Mesh time (s) | Solve time (s) | Largest displacement (mm) | Largest von Mises outside the zone (MPa) |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 11.409 | 8,650 | 1.3 | 1.8 | 0.011591 | 0.1299 |
| 2 | 7.606 | 14,013 | 1.4 | 3.1 | 0.011772 | 0.1786 |
| 3 | 5.071 | 27,301 | 1.9 | 7.2 | 0.011682 | 0.1522 |
| 4 | 3.381 | 65,439 | 3.2 | 26.1 | 0.011626 | 0.1604 |
| 5 | 2.254 | 178,213 | 7.6 | 177.7 | 0.011595 | 0.2137 |

Between levels 4 and 5 the displacement changes by 0.27 % and the stress by 24.95 %, so the study isn't converged: the peak stress keeps rising as the mesh resolves the plate's small fillets and chamfers, and the displacement alone would have converged. In a build, the static analysis took 6.5 minutes from its first probe to its last, the five levels about 4 of them.

The macOS and Linux x86-64 numbers aren't here: this change ran on w2 alone. The qualification workflow runs the same cases on `macos-arm64`, `linux-x86_64` and `linux-aarch64` at the next dispatch or release-candidate tag, and its evidence record needs them passed. The bundled tools have run on Linux aarch64 only (`catalogue.BUNDLE_VERIFIED`). Fill the table for those hosts from that run's `freecad-lamp-fea-tests.xml` and the build's `checks.json` (each level's `size_mm` and `nodes` are in the `report`; the times need a run like the one above).

## Acceptance

| Acceptance | Test | On origin/main |
| --- | --- | --- |
| A build records `fea.strength` and `fea.stiffness` for LMP-0001's load case through the installed server, each converged with `measured` or `unknown` with `fea.not_converged`, never `pass` without `measured` | `tests/test_release_providers.py::test_an_installed_candidate_records_fea_strength_and_stiffness_of_lamp_fdm_fea_converged_with_measured_or_unknown_not_converged` | fails with the fixture and the old mesher: `unknown` with `fea.solver_failed` |
| Two clean runs on one host give identical numbers | `::test_two_clean_builds_of_lamp_fdm_fea_on_one_host_give_identical_numbers` | fails with the old mesher (no levels), and with `-optimize_ho` it would differ at levels 1 and 2 (measured) |
| A converged base case leaves REQ-004 `unknown` [C-04] | `tests/test_lamp_fixtures.py::test_req_102_is_bound_to_the_load_case_s_strength_at_a_safety_factor_of_2_and_req_004_stays_unbound` and `::test_no_build_result_measures_a_requirement_yet_so_req_004_and_req_102_both_read_unknown` | fail (no fixture) |
| The expected set of lamp-fdm-fea holds the two pairs on `LMP-0001/head`; lamp-fdm's are unchanged | `packages/benchhand-core/tests/checks/test_expected.py::test_the_lamp_s_load_case_makes_strength_and_stiffness_expected_on_the_base_plate_alone`, `tests/test_lamp_fixtures.py::test_lamp_fdm_and_the_other_lamps_have_no_load_case` | fail (no fixture) |
| A second-order mesh is straight-sided | `providers/solver-calculix/tests/test_mesh.py::test_only_a_second_order_volume_mesh_asks_gmsh_for_straight_sided_elements` | fails (no `Mesh.SecondOrderLinear`) |

## Departures and known gaps

- **No converged lamp case.** The acceptance allows `fea.not_converged`, and that is what the real lamp gives on w2. The wheel cases accept a converged `pass` or `fail` with `measured` too, so a change that makes the study converge isn't a regression. Which level the stress should converge at, and whether the peak is a singularity in the part or a feature the mesh must resolve, is a question for the analysis that reads the plate, not for this change.
- **REQ-004 has no verdict.** `requirements_met` is M4.5's, so every requirement reads `unknown` today; REQ-102's pair has no verdict to carry yet. The tests pin that REQ-004 is unbound and that no outcome other than `unknown` exists.
- **The load is the head's weight on the pivot bore.** It acts along the pivot axis and carries no moment, which isn't REQ-004's "full horizontal reach". The bead names 7.85 N at the pivot bore, and that is the case.
- **The wheel cases skip without gmsh and ccx.** A skip is no evidence: `freecad-qualification.yml`'s record needs each case passed.
- **Straight-sided elements approximate curved faces by flat facets.** The error shrinks with the size, which the five-level study already refines, but a stress at a small fillet reads lower than on a curved element at the coarse levels. The second-order faces' loads and the zone's clearance were already worked out on flat triangles through the nodes, so nothing else changes.
