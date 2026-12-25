<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.9b: the `dynamics-mujoco` provider and the lamp case

Bead bhn-bn3w.9.25. Design-v8.8 M6.9 (Motion dynamics), O29 (c). It adds the MuJoCo provider that M6.9a's stub stood in for, a build's dispatch of each motion case, and the `lamp-fdm-motion` fixture.

## What landed

- **The contract** (`provider/protocol` 2.18.0, the next minor after main's 2.17.0, from #1272). `DynamicsHoldInput` gains `bodies`: every part occurrence of the built scene as a `DynamicsBody`, with its world placement at nominal, its mass in grams, its centre of mass in its own frame and its inertia tensor about that centre, `inertia_g_mm2`. `KernelMassPropsInput` gains `inertia`, and with it each part with a density gets its `inertia_g_mm2` from OCCT's `GProp_GProps.MatrixOfInertia` times its density, in both kernels (they share `inspection.py`). 2.15.0's input carried no mass, and a run can't do without one. The schema keeps the new fields optional so the change is minor, and the provider refuses a request without `bodies` or a body without `inertia_g_mm2`.
- **The provider** (`providers/dynamics-mujoco`). It is its own uv project and lock with `mujoco-core` 4.2.0 (Apache-2.0), a built-in of `benchhand-core`, stamped by the release as the other own providers are. The model follows the kernel's Pinocchio joint model's rules. Each moving joint is one body. A held joint is free but for its declared dry friction and damping, with no limit, and every other joint is welded at its start. Each part brings its mass at its centre and its own inertia about it. Contacts are off, the steps the fewest of at most 0.5 ms that end at the duration, with RK4, and 20 no-slip iterations remove the creep of MuJoCo's soft friction. The run is single-threaded and bounded at 240 s of wall time, from before the scene is built to the output, past which it answers `motion.timeout`. A step MuJoCo didn't take as asked, such as one it reset after a bad velocity, gives no drift. `NOTICE` names MuJoCo's licence and the wheel carries it. `providers/dynamics-mujoco/README.md` has the details.
- **The dispatch** (`kernel/motion_stage.py`). After the joint sweep, a build of a version with motion cases asks `kernel-build123d` for each part's mass and inertia (`mass_props` with `inertia`, from its verified STEP and its density: the part's own `density_g_cm3`, else its material's). It then sends each case that `unsendable` passes to `dynamics-mujoco`, with the bodies, and judges the reply with M6.9a's `hold_results`. A version with no motion case leases neither provider, so it makes no MuJoCo environment. A part with no density, or a mass reply that leaves a part out, gives one two rows or gives one no inertia, sends no case: each is `motion.not_run`. The results reach `checks.json` only through the build's final measurement: a part whose STEP isn't the verified bytes any more withdraws them as `build.output_changed`, as FEA's are, and the report, published before that measurement, holds none. `BuildCall` carries the port as `dynamics`, beside `document`.
- **New codes:** `motion.timeout`, a run past its bound, the provider's or the host's hook deadline; `motion.mass_estimated`, a case where a part that moves with a held joint has only an estimated mass.
- **Estimated masses** (the lead's ruling in review round 1; the owner reviews it later). An FDM part's volume times density is only an estimate: its infill makes it lighter by an amount the record doesn't give, and with opposing loads a heavier part doesn't bound the drift. A case where such a part moves with a held joint earns no `pass`: it is `unknown` with `motion.mass_estimated`, its drift kept in `measured` as information. A `fail` stays one only when the case fails at the low end too: the core sends it once more in `motion/<n>-low/` with each such part at its stated infill's share of its solid mass, or 0.1 % with none stated, its inertia scaled with it. A part whose infill is stated as 100 %, or of another process, has a known mass. The record has no field that declares a part's mass, so no mass comes from the record.
- **The fixture** `tests/fixtures/lamp-fdm-motion`. It is `lamp-fdm` with `head-reach`, which holds the head tilt `j-003` level for 10 s under REQ-004's 0.8 kg head at the lampholder insert, with the pivot's declared 1.5 N m. REQ-008 limits the drift to 1 degree, and the flow's build list adds `motion.hold`.

## Acceptance

| Acceptance | Test | On origin/main 84dd6e753 |
|---|---|---|
| A plain `lamp-fdm` build creates no MuJoCo environment | `api/test_build_tools.py::test_a_plain_lamp_fdm_build_builds_no_topology_solver_or_dynamics_environment` (the real host, every built-in found, a builder whose `uv` doesn't exist) and `kernel/test_build_motion.py::test_a_plain_lamp_fdm_build_asks_no_provider_for_motion` | fail: `dynamics-mujoco` isn't a built-in; `BuildCall` has no `dynamics` |
| A single pendulum with known friction torque drifts within 2 % of the closed form | `providers/dynamics-mujoco/tests/test_hold.py::test_a_pendulum_with_known_friction_drifts_its_closed_form_answer_within_2_percent` (3.4441 deg against 3.4449), and the slide's `..._in_mm_within_2_percent` | fail: no provider |
| `lamp-fdm-motion` gives `motion.hold` with `measured` drift, the same on two runs | `providers/dynamics-mujoco/host_tests/test_lamp_motion.py::test_the_lamp_s_head_at_full_reach_gets_a_measured_drift_from_mujoco_and_the_same_one_twice`: the real kernels and MuJoCo through the checkout's host, two builds, the same drift measured each time, `unknown` with `motion.mass_estimated` since the printed head's mass is an estimate. `::test_the_lamp_s_head_with_friction_below_its_load_s_torque_drifts_past_req_008_s_limit` runs 0.3 N m, which fails measured at the estimate and at the low end | fail: no provider, no fixture |
| A run past its bound gives `motion.timeout` | `test_hold.py::test_a_run_past_its_bound_fails_with_motion_timeout_and_no_drift` and `kernel/test_build_motion.py::test_a_run_past_its_bound_is_unknown_with_motion_timeout[provider-bound, host-deadline]` | fail: no provider; `BuildCall` has no `dynamics` |
| The provider's notice names the MuJoCo licence | `providers/dynamics-mujoco/tests/test_conformance.py::test_the_installed_distribution_carries_the_notice_naming_mujoco_s_licence_and_version` | fail: no provider |

The core tests fail on origin/main because `BuildCall` takes no `dynamics`. The fail-on-old runs copied the new tests and fixture into a scratch worktree of origin/main. The provider's tests ran three times with identical results.

## Verification against a real record

`host_tests/test_lamp_motion.py` built a copy of `lamp-fdm-motion` on this host. The real `kernel-cadquery` built the parts, `kernel-build123d` swept the joints and gave the masses and inertias, and `dynamics-mujoco` ran from its shipped lock. After review round 1, both builds gave `motion.hold` on `head-reach/j-003` the same drift, 7.5e-14 deg, within REQ-008's limit, as `unknown` with `motion.mass_estimated`: the printed head's mass is an estimate, so the drift is information only. The 0.3 N m variant drifted 73.1 deg and failed measured, and its run at the head's low-end mass, in `motion/1-low/`, failed too. The two tests took 1034 s (17 minutes).

## Departures from the design text

- **Inertia.** The design asks for MJCF from "the kernel's mass properties". `mass_props` gave a mass and a centre and no inertia, so review round 1's fix extends it with each solid's inertia tensor about its centre, and the model uses it.
- **Contract.** The lead asked that M6.9a's contract not change unless it must. It must, because the input had no masses or inertias; 2.18.0 adds `bodies` and `mass_props`'s `inertia` as optional fields.
- **Masses.** The design says volume times density is an upper bound and that it errs toward `fail`. With opposing loads it doesn't, so an estimated mass earns no pass (`motion.mass_estimated`, above).
- **Joint limits.** A joint's `range` is no stop in the run. A stop the record doesn't declare would hold a joint the friction doesn't, which would read as a false pass.
- **"From installed wheels."** The first acceptance sentence is held through the real host from a checkout, not from installed wheels: the wheel suite isn't run in a lane. The release stamps the provider's lock as it does `topopt-scikit`'s.

## Known gaps

- **PyPI.** `benchhand-dynamics-mujoco` is in `release_gate.pypi.PROJECTS`, but the owner hasn't reserved the project or its trusted publisher yet. A release's upload of it fails at PyPI until the owner does.
- **CI.** `ci.yml`'s `provider-conformance` job gains a step for `task provider-dynamics-mujoco` (the provider's own suite), a new heavy-tier job, `provider-dynamics-mujoco-host`, runs the lamp's motion case through the host (`task provider-dynamics-mujoco-host`; with it in, `provider-conformance` took 36 minutes), `package-contents` checks the folder, and `security.yml` leaves its lock projects out of the audit as it does the other own providers'. No workflow is new. The release workflows build the wheel through `pypi-inventory` and need no change.
- **Wheel test.** `tests/test_release_providers.py` doesn't start `dynamics-mujoco` from the release's wheels yet.
- **The low-end run is a sensitivity case** (delta review, R1 check 2). The record states only an infill, which guarantees no mass, so the low end of an estimated mass bounds nothing. `low_fraction` also rounds a stated infill under 0.1 % up to 0.1 %. Opposing loads can fail at both ends and balance between them. This affects only a `fail` that stands, never a `pass`: an estimated mass earns no pass.
- **Other rows after the late recheck.** When the recheck before the receipt finds an output changed, only the `motion.hold` rows of `checks.json` are rewritten. A part's FEA rows and the assembly's rows stay as the first publication wrote them. No receipt credits them, so a receipt-backed reader never sees them.
- **The deadline tests on the old code** (delta review, R1 check 6). They stop at the missing `run.clock` seam on the pre-fix head, so they don't show the old wrong result on their own.

## Review round 1 (PR #1271)

Each fix's test fails on the pre-fix head (9c597cc82).

| Finding | Fix | Test |
|---|---|---|
| P0: point masses hide the drift of coupled joints | Real inertia: `mass_props` `inertia`, `DynamicsBody.inertia_g_mm2`, each body's full tensor | `test_hold.py::test_two_coaxial_links_of_one_lever_and_different_inertias_turn_apart` (0.115 deg in 10 ms; 0 for point masses); `kernel/test_inspect.py::test_mass_props_asked_for_inertia_gives_each_dense_part_its_tensor_about_its_centre` on both kernels |
| P1: solid CAD masses can hide drift under opposing loads | `motion.mass_estimated`, with the low-end run for a fail | `kernel/test_build_motion.py::test_a_drift_within_the_limit_of_a_moving_part_with_an_estimated_mass_is_unknown`, `..._a_fail_of_an_estimated_mass_stands_only_when_the_low_end_fails_too`, `..._a_fail_at_an_estimated_mass_that_holds_at_its_low_end_is_unknown`; `checks/test_motion.py::test_what_moves_with_a_held_joint_follows_fixed_joints_and_never_the_world_or_a_parent` |
| P1: a reset or a bad step credited | Every step checked: finite `qpos` and `qvel`, no MuJoCo warning, the clock at the steps taken | `test_hold.py::test_a_step_mujoco_resets_for_a_bad_velocity_gives_no_drift` |
| P1: a motion pass survives the final rejection of a STEP | Motion results kept apart until the final measurement, `build.output_changed` otherwise | `kernel/test_build_motion.py::test_a_head_step_replaced_while_the_case_runs_withholds_the_motion_credit` |
| P1: contradictory mass rows | Two rows for one part, one body or one joint are refused | `kernel/test_build_motion.py::test_two_mass_rows_for_one_part_send_no_case`; `test_hold.py::test_a_scene_the_model_can_t_be_built_from_is_refused_before_any_run[body-twice, joint-twice]` |
| P1: work past the deadline credited | One deadline from before the scene's building, read after the first forward pass, after each checkpoint and before the output | `test_hold.py::test_work_past_the_deadline_in_the_first_forward_pass_is_motion_timeout`, `..._in_the_last_checkpoint_is_motion_timeout` |
| P1: drift sampled past the duration | Equal steps that end at the duration | `test_hold.py::test_a_slide_s_drift_is_sampled_only_within_the_duration_asked` |

## Review round 2 (PR #1271 delta review)

Each fix's test fails on the round-1 head (1beb6022c). The fail-on-old runs copied the new tests into a scratch worktree of that commit. The guards for a body that doesn't move pass on both, as they should.

| Finding | Fix | Test |
|---|---|---|
| P0: six zeros give back the point model | The provider refuses, with `invalid-params`, a body that moves with a principal moment that isn't above 0. The core sends no case in which such a body moves (`motion.not_run`). A payload stays a point. The tests' pendulum is a 10 mm cube, not a point | `test_hold.py::test_a_moving_body_whose_inertia_is_a_point_s_is_refused_with_no_drift` (`coaxial((0.0, 0.0))`); `kernel/test_build_motion.py::test_a_mass_reply_that_makes_a_moving_part_a_point_sends_no_case`. Guards: `test_a_body_that_stays_in_the_world_needs_no_inertia_above_0`, `test_a_point_inertia_for_a_part_that_doesn_t_move_still_sends_the_case` |
| P0: the recheck before the receipt leaves a motion pass | When it withholds the receipt, every `motion.hold` row becomes `unknown` with `build.output_changed` and no `measured`, in the build's checks and in `checks.json`, which `replace_in_job` renames over the first | `kernel/test_build_motion.py::test_a_head_step_removed_after_the_checks_withdraws_the_motion_pass_with_the_receipt` |
| Note: a clock of NaN or one that stands still | Each step must leave a finite time past the one before it | `test_hold.py::test_a_step_whose_clock_isn_t_finite_or_doesn_t_advance_gives_no_drift[not-a-number, stalled]` |
| Note: a part's own density ignored | The part's `density_g_cm3`, else its material's, as the FreeCAD document reads it | `kernel/test_build_motion.py::test_a_motion_case_sends_the_kernel_s_masses_and_the_scene_s_bodies_and_is_judged_measured` (the upper link at 2.0 g/cm^3) |
