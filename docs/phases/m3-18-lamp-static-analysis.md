<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.18: static analysis on the lamp, from installed wheels

Bead bhn-ni4ib.19. Design-v8.7 §14 (M3.18, O21) with C-04, C-06 and C-31. M3.17 (#1252) solves a load case on a stand-in kernel and a box. This change builds a load case of the real lamp through an installed candidate's `model.build`, on the real kernel-cadquery and the real gmsh and ccx, and records what that gives.

## What landed

- **`tests/fixtures/lamp-fdm-fea`.** A copy of `lamp-fdm` that differs in three files, which `tests/test_lamp_fixtures.py` pins:
  - `parts/LMP-0001/part.toml` has the load case `head`: the two mounting slots and their counterbores held, and 7.85 N (0.8 kg × 9.81) down on `seat`, the bore at the pivot.
  - `materials.toml` gives `petg` `e_mpa = 2000`, `nu = 0.35` and `strength_mpa = 40`. `lamp-fdm` has no elastic data, so its load case would read `fea.material_missing`. Each value is a model assumption, sourced in the fixture's README because the material schema has no notes field. The modulus is about 5.5 % below the 2116.8 ± 68.1 MPa X-Y modulus of the PolyLite PETG data sheet, V5.4. Poisson's ratio has no cited source. The strength is the fixture's own, not a tested allowable for the printed plate.
  - `requirements.toml` adds REQ-102, `safety_factor` at least 2, `verified_by` the `fea.strength` pair of `LMP-0001/head`. REQ-004 is unchanged and unbound [C-04].
  `lamp-fdm` has no load case and is untouched, so M4.5 and M4.6 don't change for it.
- **A defect in `solver/mesh`, found by the first real run.** Every level of the lamp's base plate was `fea.solver_failed`: ccx refused the deck with `*ERROR in e_c3d: nonpositive jacobian`, at all five sizes, with the 0.6 mm engraving removed too. gmsh's default second-order mesh puts the mid-side nodes of a boundary element on the curved surface. Where an element's size passes the radius of a bore or a fillet, the element turns inside out. The fea-beam is planar, so no earlier real run met it. `-optimize_ho` repairs the elements but gives a different mesh on each run (two runs of one request, one host: different mesh bytes, different stress at levels 1 and 2), which breaks the provider's same-request, same-bytes rule and the acceptance "two clean runs give identical numbers". `solver/mesh` now passes `-setnumber Mesh.SecondOrderLinear 1` for a second-order mesh, so every element is straight-sided. That is valid wherever its four corners are, byte-identical between runs, and a no-op for a planar part: the fea-beam's real-tool suites (`test_mesh_gmsh.py`, `test_solve_ccx.py`) pass unchanged.
- **Two wheel cases** in `tests/test_release_providers.py`, on two clean builds of `lamp-fdm-fea` (each its own project, caches and part cache) through the installed `benchhand mcp`. They skip unless `BENCHHAND_TEST_LAMP_FEA=1` and a gmsh and a ccx are on `PATH`. Only `freecad-qualification.yml` sets it: it runs them on each platform leg, with its 45-minute limit, with the bundle's tools first on `PATH`, in their own JUnit report, and `tools/ci/freecad_evidence.py` requires each case passed. `ci.yml`'s wheels job has no gmsh or ccx and doesn't set it, so the two builds, about 13 minutes, never run there.
- **The judge of a build's results** (`tests/_fea_evidence.py`), which both wheel cases read. It trusts neither the results' status nor the report's. A `not_converged` report must have run all five levels, with both results `unknown` with `fea.not_converged` and no `measured`. A `converged` report must have both changes between its last two levels, recomputed from the levels, under 3 %. `fea.stiffness` must then pass with the finest displacement measured in mm. `fea.strength` must be either `unknown` with `fea.strength_ineligible` and no `measured`, or `pass` or `fail` with the safety factor, the strength over the finest stress, measured as `dimensionless`. The levels must refine by 1.5, and the report's own convergence must match the recomputed one. Each row must match the check-result schema and its report the analysis schema, so an empty load check or reaction and an explicit `measured: null` are faults. A credited strength needs the levels to bear out its eligibility: at least 1,000 nodes outside the zone on the finest level, at least 10 % on each of the last two, and that share as `kept_fraction`. Its verdict comes from the recomputed safety factor, so a factor within the tolerance of 1 can't turn a failure into a pass. The repeatability case judges both builds too, so two equal truncated or misreported studies don't pass. `tests/test_fea_evidence.py` runs the judge over the record of w2's two builds (`tests/fixtures/fea-reports/`) and over that record changed as a defect could change it.
- **A curved stress raiser with an analytic peak**, `tests/fixtures/fea-kirsch`: an 80 x 40 x 2 mm plate with a 10 mm hole at its centre, held at one end and pulled with 400 N at the other. The hole is neither held nor loaded. Heywood's and Howland's finite-width factor for d / W = 0.25 is 3.229, so the peak at the hole's edge is 16.146 MPa. `test_build_fea_ccx.py` requires the study to converge to within 3 % of it on the real tools and the strength to be credited. `test_mesh_gmsh.py` requires the second-order mesh of the hole to be straight-sided, each mid-side node at its edge's midpoint, with the same bytes on two runs. The kernel suite pins that the fixture's `features.json` is the one the cadquery kernel writes.

## Result on w2 (Linux aarch64, FreeCAD 1.1.4's bundled gmsh 4.15.0 and ccx 2.23)

Both clean builds gave `fea.strength` and `fea.stiffness` on `LMP-0001/head` `unknown` with `fea.not_converged`, and no `measured`. Their reports are equal in every number. The five levels, `solver-calculix`'s hooks timed one after another on one thread (one run, with another job on the host during level 5, so the times are indicative):

| Level | Mesh size (mm) | Nodes | Mesh time (s) | Solve time (s) | Largest displacement (mm) | Largest von Mises outside the zone (MPa) |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 11.409 | 8,650 | 1.3 | 1.8 | 0.011591 | 0.1299 |
| 2 | 7.606 | 14,013 | 1.4 | 3.1 | 0.011772 | 0.1786 |
| 3 | 5.071 | 27,301 | 1.9 | 7.2 | 0.011682 | 0.1522 |
| 4 | 3.381 | 65,439 | 3.2 | 26.1 | 0.011626 | 0.1604 |
| 5 | 2.254 | 178,213 | 7.6 | 177.7 | 0.011595 | 0.2137 |

The meshes of all five levels have the same bytes on two mesh-only runs of the lamp's STEP, and the same as the run above (sha256 `4525d7e53a3f…` at level 1 to `feec65b0231d…` at level 5).

Between levels 4 and 5 the displacement changes by 0.27 % and the stress by 24.95 %, so the study isn't converged: the peak stress keeps rising as the mesh resolves the plate's small fillets and chamfers, and the displacement alone would have converged. In a build, the static analysis took 6.5 minutes from its first probe to its last, the five levels about 4 of them.

The two builds of the wheel cases at fix round 1, timed from each level's files in the job folder. A level's mesh time runs from the end of the level before it, so it holds the hooks' overhead:

| Level | Build 1 mesh (s) | Build 1 solve (s) | Build 2 mesh (s) | Build 2 solve (s) |
| --- | --- | --- | --- | --- |
| 1 | 2.2 | 2.7 | 2.1 | 2.6 |
| 2 | 2.5 | 4.1 | 2.4 | 4.0 |
| 3 | 2.9 | 8.2 | 2.7 | 8.2 |
| 4 | 4.2 | 27.4 | 4.1 | 27.1 |
| 5 | 9.1 | 182.2 | 8.8 | 177.9 |

From the first probe to the last solve, the builds took 398 s and 392 s. The wheel run took 832 s with the candidate's build. Their results are the ones the record in `tests/fixtures/fea-reports/` holds, byte for byte.

## The Kirsch plate on w2

The same tools, through the core's build job on the solver provider (`test_build_fea_ccx.py`):

| Level | Mesh size (mm) | Nodes | Largest displacement (mm) | Largest von Mises outside the zone (MPa), straight-sided | The same, gmsh's default curved elements |
| --- | --- | --- | --- | --- | --- |
| 1 | 4.473 | 3,126 | 0.21383 | 14.322 | 14.987 |
| 2 | 2.982 | 6,515 | 0.21445 | 16.081 | 16.156 |
| 3 | 1.988 | 13,455 | 0.21474 | 16.109 | 16.135 |

It converges at level 3, where the stress changes by 0.17 % and the displacement by 0.14 %, at 0.23 % below the analytic 16.146 MPa, and `fea.strength` passes with a safety factor of 2.48. The whole study took about 9 s. The level-3 mesh has the same bytes on two runs, and so does the default curved mesh.

With #1278's band rule (`fd7e0f60b`) and this change's mesher applied together, the eight cases of `test_build_fea_ccx.py` pass on these tools, its curved-neck positive control and its span negative control among them. The neck converges to 10.064 MPa, 0.64 % above its 10.0 MPa, with bands of 2.51, 2.47 and 1.51 MPa, and is credited. The span's bands carry 6.71, 6.75 and 6.20 MPa against 0.8 x 7.460 MPa, so its strength is withheld. The Kirsch plate's bands carry 5.29 and 5.15 MPa against 0.8 x 16.109 MPa, so it is still credited.

The macOS and Linux x86-64 numbers aren't here: this change ran on w2 alone. The qualification workflow runs the same cases on `macos-arm64`, `linux-x86_64` and `linux-aarch64` at the next dispatch or release-candidate tag, and its evidence record needs them passed. The bundled tools have run on Linux aarch64 only (`catalogue.BUNDLE_VERIFIED`). Fill the table for those hosts from that run's `freecad-lamp-fea-tests.xml` and the build's `checks.json` (each level's `size_mm` and `nodes` are in the `report`; the times need a run like the one above).

## Acceptance

| Acceptance | Test | On origin/main |
| --- | --- | --- |
| A build records `fea.strength` and `fea.stiffness` for LMP-0001's load case through the installed server, each converged with `measured` or `unknown` with `fea.not_converged`, never `pass` without `measured` | `tests/test_release_providers.py::test_an_installed_candidate_records_fea_strength_and_stiffness_of_lamp_fdm_fea_converged_with_measured_or_unknown_not_converged` | fails with the fixture and the old mesher: `unknown` with `fea.solver_failed` |
| Two clean runs on one host give identical numbers | `::test_two_clean_builds_of_lamp_fdm_fea_on_one_host_give_identical_numbers` | fails with the old mesher (no levels), and with `-optimize_ho` it would differ at levels 1 and 2 (measured) |
| Neither case takes a truncated study, a converged label over a change of 3 % or more, or a measured value that isn't the report's | `tests/test_fea_evidence.py` | the stopped and the mislabelled study pass the old assertions; on 2c5636bf, the empty loads, the empty reaction, `measured: null`, 999 nodes outside the zone and a factor of 1.0 over 40.00000002 MPa each give no fault |
| Straight-sided elements converge to a curved stress raiser's analytic peak | `packages/benchhand-core/tests/kernel/test_build_fea_ccx.py::test_the_kirsch_plate_converges_to_the_peak_at_its_hole_s_edge_on_straight_sided_elements` | passes on the old mesher too (16.135 MPa) |
| The curved mesh is straight-sided and the same bytes twice | `providers/solver-calculix/tests/test_mesh_gmsh.py::test_the_kirsch_plate_s_curved_hole_meshes_to_straight_sided_elements_and_the_same_bytes_twice` | fails: mid-side nodes 0.024 mm off their edges at the hole |
| A converged base case leaves REQ-004 `unknown` [C-04] | `tests/test_lamp_fixtures.py::test_req_102_is_bound_to_the_load_case_s_strength_at_a_safety_factor_of_2_and_req_004_stays_unbound` and `::test_no_build_result_measures_a_requirement_yet_so_req_004_and_req_102_both_read_unknown` | fail (no fixture) |
| The expected set of lamp-fdm-fea holds the two pairs on `LMP-0001/head`; lamp-fdm's are unchanged | `packages/benchhand-core/tests/checks/test_expected.py::test_the_lamp_s_load_case_makes_strength_and_stiffness_expected_on_the_base_plate_alone`, `tests/test_lamp_fixtures.py::test_lamp_fdm_and_the_other_lamps_have_no_load_case` | fail (no fixture) |
| A second-order mesh is straight-sided | `providers/solver-calculix/tests/test_mesh.py::test_only_a_second_order_volume_mesh_asks_gmsh_for_straight_sided_elements` | fails (no `Mesh.SecondOrderLinear`) |

## Departures and known gaps

- **No converged lamp case.** The acceptance allows `fea.not_converged`, and that is what the real lamp gives on w2. The wheel cases accept a converged `pass` or `fail` with `measured` too, so a change that makes the study converge isn't a regression. Which level the stress should converge at, and whether the peak is a singularity in the part or a feature the mesh must resolve, is a question for the analysis that reads the plate, not for this change.
- **REQ-004 has no verdict.** `requirements_met` is M4.5's, so every requirement reads `unknown` today; REQ-102's pair has no verdict to carry yet. The tests pin that REQ-004 is unbound and that no outcome other than `unknown` exists.
- **The load is the head's weight on the pivot bore.** It acts along the pivot axis and carries no moment, which isn't REQ-004's "full horizontal reach". The bead names 7.85 N at the pivot bore, and that is the case.
- **The wheel cases skip without gmsh and ccx.** A skip is no evidence: `freecad-qualification.yml`'s record needs each case passed.
- **Straight-sided elements approximate curved faces by flat facets.** The error shrinks with the size, which the five-level study refines, but a stress at a small fillet reads lower than on a curved element at the coarse levels. Moving the mid-side nodes also changes the surface Jacobian that spreads a curved loaded face's force over its nodes, and the geometry the zone's clearance is measured on. The Kirsch plate bounds the effect on a curved stress raiser: its study converges at level 3 to 0.23 % below the analytic peak, and gmsh's default curved elements read the converged peak 0.16 % higher. The plate isn't a curved loaded face: the lamp's `seat` is one, and it lies in the zone.
