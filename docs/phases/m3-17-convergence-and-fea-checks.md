<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.17: convergence and the FEA checks

Bead bhn-ni4ib.18. Design-v8.7 §6 (Static analysis: Convergence, Strength eligibility, Results, Cache), §2 (Requirements), §9 (Part cache) and §14 (M3.17), with C-06 and C-31. It takes over M3.14's build-side acceptance (bhn-ni4ib.15). The build job now solves each load case of each made part it built on `solver-calculix`, judges `fea.strength` and `fea.stiffness` from a convergence study, and keeps the solves in the part cache.

## What landed

- **The contracts.** `provider/protocol` 2.13.0 adds `peakClearanceMm` to `SolverSolveOutput`. It is a lower bound on the distance from the peak stress node to the held and loaded faces: the least distance to the zone's flat triangles, less each one's bound. `store/part-cache-entry` 0.2.0 adds `analyses`, the `solver/analysis` report of each load case.
- **The provider** (`zone.py`, `solving.py`). `Zone.clearance` measures the peak node against every triangle of the zone. Among nodes of equal peak stress it takes the smallest clearance.
- **The study** (`benchhand_core.checks.fea`). Level 1 meshes at the bounds' diagonal over 20, and each next level at the last size over 1.5, for at most five levels. A case converges when the largest displacement and the largest stress outside the zone each change by less than 3 % of the later value between the last two levels. The finest level's values are reported. A level with no node outside the zone tracks a stress of 0, so a region that empties or fills between levels never converges.
- **Eligibility [C-06].** A converged stress counts as strength evidence only when all three hold:
  - nodes lie outside the zone (else `region_empty`);
  - the kept share is at least 10 % on both compared levels, and the finest level keeps at least 1,000 nodes (else `region_small`);
  - the peak's clearance exceeds the zone's size plus one coarse element, the first level's size (else `peak_at_zone_edge`). A stress without `peakClearanceMm` is never eligible.
- **The two checks.** Only a converged report sets `measured`. `fea.stiffness` passes with `displacement` in mm. `fea.strength` gives `safety_factor`, `strength_mpa` over the stress, and is `fail` below 1, else `pass`, when the stress is eligible. Without `strength_mpa` it is `unknown` with `fea.material_missing`. An ineligible stress gives `fea.strength_ineligible`, and `fea.stiffness` keeps its value. Each other outcome leaves both `unknown` with its code and no `measured`. Those outcomes are `fea.not_converged`, a mesh or solver code, `fea.load_mismatch`, `fea.timeout`, `fea.solver_missing`, and `fea.material_missing` for a material without `e_mpa` and `nu`. Each result's `report` is the `solver/analysis` report, with the values per level. Each measured value's message carries "homogeneous solid model; infill and orientation not modelled" [C-31].
- **The build job** (`kernel/fea_stage.py`, `kernel/build_job.py`). After the parts and the assembly, each level runs in its own new folder `fea/<PN>/<case>/<n>/`:
  1. `solver/mesh` meshes the published or reused STEP with second-order tetrahedra.
  2. The core keeps its own copy of the verified mesh and group map in `copy/`.
  3. `solver/solve` runs on that copy.

  Each output is checked against its protocol definition before it is read. `model.build` passes `HostSolver`, which sends each call to `solver-calculix` through the build's kernel port. A build with no solver leaves both checks at `check.not_built`, as before.
- **The part cache.** A part with load cases is keyed with the solver's key: the digest of the solver provider's runtime key, which covers its wheel, and its `probe`'s tools key, over both binaries. The build stores such a part only once every case has a `converged` or `not_converged` report, and only while a second probe gives the same key. The entry holds those reports. A hit takes the solves from the entry and sends no `solver/mesh` or `solver/solve`. A failed case, such as a timeout, isn't stored, so a later build solves it again.

## Acceptance

| Acceptance | Test | On origin/main |
| --- | --- | --- |
| `fea-beam` converges in at most 5 levels | `packages/benchhand-core/tests/kernel/test_build_fea_ccx.py::test_the_fea_beam_converges_within_five_levels_to_euler_bernoulli_s_tip_deflection` (real gmsh and ccx); `test_build_fea.py::test_a_load_case_converges_once_both_values_change_by_under_3_percent_and_no_more_levels_run` | fails (no module `benchhand_core.checks.fea`) |
| `strength_mpa = 40` gives a measured safety factor; a low strength fails, naming the value | `test_build_fea.py::test_a_converged_eligible_stress_gives_the_safety_factor_and_fails_below_1_naming_it` | fails (no module) |
| A stress that grows at every level: both `unknown` with `fea.not_converged`, the values per level, no `measured` | `test_build_fea.py::test_a_stress_that_grows_at_every_level_is_not_converged_with_the_values_per_level_and_no_measured` | fails (no module) |
| `ccx` replaced by a stub that exits 1 gives `fea.solver_failed` | `test_build_fea_ccx.py::test_a_ccx_that_exits_1_leaves_both_checks_unknown_with_fea_solver_failed` (real provider and gmsh); `test_build_fea.py::test_a_solve_that_fails_leaves_both_checks_unknown_with_its_code_and_no_measured[ccx-exits-1]` | fails (no module) |
| A material without `strength_mpa` gives `fea.material_missing` | `test_build_fea.py::test_a_material_without_strength_mpa_gives_strength_material_missing_and_keeps_the_stiffness`, `::test_a_material_without_its_elastic_data_solves_nothing_and_both_checks_read_material_missing` | fails (no module) |
| A second version that changes only `spec.md` reuses the solve and starts no solver; a changed `strength_mpa` misses | `test_build_fea.py::test_a_second_version_that_changes_only_spec_md_reuses_the_solve_and_starts_no_solver`, `::test_a_changed_strength_mpa_misses_the_cache_and_solves_again`, `::test_other_solver_tools_miss_the_cache_and_solve_again`, `::test_a_part_whose_solve_failed_is_stored_under_no_key_and_solves_again` | fails (no module) |
| `fea-ear` gives `fea.strength_ineligible` and no `measured`, and `fea.stiffness` keeps its value | `test_build_fea_ccx.py::test_the_fea_ear_wholly_inside_the_zone_gives_strength_ineligible_and_keeps_its_stiffness` (real tools); `test_build_fea.py::test_a_converged_stress_that_isn_t_strength_evidence_gives_strength_ineligible_and_keeps_the_stiffness[ear-wholly-inside-the-zone]` | fails (no module) |
| A kept share below 10 %, and a peak within one coarse element of the zone's edge, give the same | the same test's `kept-share-under-10-percent`, `under-1000-kept`, `peak-at-edge` and `no-clearance` cases, and `::test_a_peak_just_beyond_one_coarse_element_from_the_zone_s_edge_is_strength_evidence` | fails (no module) |
| Each value carries the model's label | `test_build_fea.py::test_each_measured_value_carries_the_model_s_label` | fails (no module) |
| The peak's clearance | `providers/solver-calculix/tests/test_solve.py::test_a_peak_s_clearance_is_its_distance_to_the_nearest_triangle_less_that_triangle_s_bound`, and the exact output of `::test_a_solve_reads_back_the_largest_displacement_the_stress_outside_the_zone_the_reaction_and_the_resultant` | both fail (no `Zone.clearance`; no `peakClearanceMm`) |

## Verification

A copy of `tests/fixtures/fea-beam`, with `strength_mpa = 40`, was saved and built by `build_version`. The kernel was a stand-in serving the STEP and `features.json` that CadQuery wrote for the fixture. The solver was the real `solver-calculix` provider, started by the conformance kit, with FreeCAD 1.1.4's bundled gmsh 4.15.0 and ccx 2.23, on Linux aarch64. The beam converged at level 2:

| Level | Size | Nodes | Largest displacement | Largest stress outside 5 mm |
| --- | --- | --- | --- | --- |
| 1 | 5.050 mm | 1,011 | 1.99521 mm | 5.590 MPa |
| 2 | 3.367 mm | 3,516 | 1.99763 mm | 5.678 MPa |

That is 0.12 % and 1.55 % between the levels. The displacement lies 0.12 % short of Euler-Bernoulli's 2.0 mm. The stress peak lies at the zone's edge by the held face, so `fea.strength` is `unknown` with `fea.strength_ineligible` (`peak_at_zone_edge`). `fea-ear` converged at level 2 with no node outside the zone: `region_empty`, with a displacement of 0.0240 mm. The three real-tool cases took about 40 s and passed three times.

## Departures from the design text

- **`fea-beam`'s safety factor.** The design asks for a *measured, met* `safety_factor` on `fea-beam` with `strength_mpa = 40`. A cantilever's largest stress outside the zone lies at the zone's edge by the held face, and C-06's third rule withholds such a peak, as the reference's own cantilever case does (`test_fea_stress.py`, `test_cantilever_4_5_to_3_mm_settles_away_from_support`). C-06 is the fail-closed rule, so it wins. The safety factor's pass, fail and value are proven on a converged, eligible solve from a stand-in solver, and the real beam proves the convergence and the ineligibility.
- **The solver key needs a probe.** The key holds the tools' key, which only the provider's `probe` gives, so a build of a part with load cases runs `probe` (each tool's version read) before the lookup, and once more before it stores. A hit runs no mesh or solve.

## Known gaps

- **Requirement verdicts are M4.5's.** "*measured, met*", "`fail`, naming the value" and "`unknown` until waived, then *waived*" are `requirements_met` verdicts, which `checks/expected.py` still defers. The checks carry the `measured` value that M4.5 reads.
- **`fea-bracket-sharp` isn't built.** There is no fixture and no real-tool run of the unfilleted L-bracket. A compact part's fifth level, its diagonal over 101, gives some hundreds of thousands of second-order nodes, too heavy for this shared host. The stand-in case of a stress that grows at every level covers the outcome.
- **The real-tool cases don't run in CI.** `test_build_fea_ccx.py` skips without `BENCHHAND_TEST_SOLVER_PYTHON`, an interpreter with the provider installed, and gmsh and ccx on `PATH`. `freecad-qualification.yml` doesn't run it yet.
- **No report file.** The build job writes no `report.json` yet (M4.1). The analyses live in each FEA result's `report` in `checks.json`, which `report.build_report` can read.
- **Where ccx came from.** On this host, w2 on Linux aarch64, ccx and gmsh came from an extracted FreeCAD 1.1.4 bundle on `PATH`, not from a managed install. The qualification workflow's other hosts aren't recorded here.
