<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.9b: the `dynamics-mujoco` provider and the lamp case

Bead bhn-bn3w.9.25. Design-v8.8 M6.9 (Motion dynamics), O29 (c). It adds the MuJoCo provider that M6.9a's stub stood in for, a build's dispatch of each motion case, and the `lamp-fdm-motion` fixture.

## What landed

- **The contract** (`provider/protocol` 2.16.0). `DynamicsHoldInput` gains `bodies`: every part occurrence of the built scene as a `DynamicsBody`, with its world placement at nominal, its mass in grams and its centre of mass in its own frame. 2.15.0's input carried no mass, and a run can't do without one. The schema keeps `bodies` optional so the change is minor, and the provider refuses a request without it.
- **The provider** (`providers/dynamics-mujoco`). It is its own uv project and lock with `mujoco-core` 4.2.0 (Apache-2.0), a built-in of `benchhand-core`, stamped by the release as the other own providers are. The model follows the kernel's Pinocchio joint model's rules. Each moving joint is one body. A held joint is free but for its declared dry friction and damping, with no limit, and every other joint is welded at its start. Each part is a point mass at its centre. Contacts are off, the timestep a fixed 0.5 ms with RK4, and 20 no-slip iterations remove the creep of MuJoCo's soft friction. The run is single-threaded and bounded at 240 s of wall time, past which it answers `motion.timeout`. `NOTICE` names MuJoCo's licence and the wheel carries it. `providers/dynamics-mujoco/README.md` has the details.
- **The dispatch** (`kernel/motion_stage.py`). After the joint sweep, a build of a version with motion cases asks `kernel-build123d` for each part's mass (`mass_props`, from its verified STEP and its material's density). It then sends each case that `unsendable` passes to `dynamics-mujoco`, with the bodies, and judges the reply with M6.9a's `hold_results`. A version with no motion case leases neither provider, so it makes no MuJoCo environment. A part with no density, or a mass reply that leaves a part out, sends no case: each is `motion.not_run`, since a part left out would make the drift err low. `BuildCall` carries the port as `dynamics`, beside `document`.
- **New code:** `motion.timeout`, a run past its bound, the provider's or the host's hook deadline.
- **The fixture** `tests/fixtures/lamp-fdm-motion`. It is `lamp-fdm` with `head-reach`, which holds the head tilt `j-003` level for 10 s under REQ-004's 0.8 kg head at the lampholder insert, with the pivot's declared 1.5 N m. REQ-008 limits the drift to 1 degree, and the flow's build list adds `motion.hold`.

## Acceptance

| Acceptance | Test | On origin/main 84dd6e753 |
|---|---|---|
| A plain `lamp-fdm` build creates no MuJoCo environment | `api/test_build_tools.py::test_a_plain_lamp_fdm_build_builds_no_topology_solver_or_dynamics_environment` (the real host, every built-in found, a builder whose `uv` doesn't exist) and `kernel/test_build_motion.py::test_a_plain_lamp_fdm_build_asks_no_provider_for_motion` | fail: `dynamics-mujoco` isn't a built-in; `BuildCall` has no `dynamics` |
| A single pendulum with known friction torque drifts within 2 % of the closed form | `providers/dynamics-mujoco/tests/test_hold.py::test_a_pendulum_with_known_friction_drifts_its_closed_form_answer_within_2_percent` (3.4441 deg against 3.4449), and the slide's `..._in_mm_within_2_percent` | fail: no provider |
| `lamp-fdm-motion` gives `motion.hold` with `measured` drift, the same on two runs | `providers/dynamics-mujoco/host_tests/test_lamp_motion.py::test_the_lamp_s_head_at_full_reach_gets_a_measured_drift_from_mujoco_and_the_same_one_twice`: the real kernels and MuJoCo through the checkout's host, two builds, `pass` with 0 deg measured each time. `::test_the_lamp_s_head_with_friction_below_its_load_s_torque_drifts_past_req_008_s_limit` runs 0.3 N m, which fails measured | fail: no provider, no fixture |
| A run past its bound gives `motion.timeout` | `test_hold.py::test_a_run_past_its_bound_fails_with_motion_timeout_and_no_drift` and `kernel/test_build_motion.py::test_a_run_past_its_bound_is_unknown_with_motion_timeout[provider-bound, host-deadline]` | fail: no provider; `BuildCall` has no `dynamics` |
| The provider's notice names the MuJoCo licence | `providers/dynamics-mujoco/tests/test_conformance.py::test_the_installed_distribution_carries_the_notice_naming_mujoco_s_licence_and_version` | fail: no provider |

The core tests fail on origin/main because `BuildCall` takes no `dynamics`. The fail-on-old runs copied the new tests and fixture into a scratch worktree of origin/main. The provider's tests ran three times with identical results.

## Verification against a real record

`host_tests/test_lamp_motion.py` built a copy of `lamp-fdm-motion` on this host. The real `kernel-cadquery` built the parts, `kernel-build123d` swept the joints and gave the masses, and `dynamics-mujoco` ran from its shipped lock. Both builds gave `motion.hold` on `head-reach/j-003` as `pass`, 0 deg, within REQ-008. The 0.3 N m variant drifted 73.0 deg and failed measured. The two tests took 17 minutes on a cold environment cache.

## Departures from the design text

- **Inertia.** The design asks for MJCF from "the kernel's mass properties". `mass_props` gives a mass and a centre, no inertia tensor, so each part is a point mass at its centre. That leaves out each part's own rotational inertia, so a drift errs high.
- **Contract.** The lead asked that M6.9a's contract not change unless it must. It must, because the input had no masses; 2.16.0 adds `bodies` as an optional field.
- **Joint limits.** A joint's `range` is no stop in the run. A stop the record doesn't declare would hold a joint the friction doesn't, which would read as a false pass.
- **"From installed wheels."** The first acceptance sentence is held through the real host from a checkout, not from installed wheels: the wheel suite isn't run in a lane. The release stamps the provider's lock as it does `topopt-scikit`'s.

## Known gaps

- **PyPI.** `benchhand-dynamics-mujoco` is in `release_gate.pypi.PROJECTS`, but the owner hasn't reserved the project or its trusted publisher yet. A release's upload of it fails at PyPI until the owner does.
- **CI.** `ci.yml`'s `provider-conformance` job gains a step for `task provider-dynamics-mujoco`, `package-contents` checks the folder, and `security.yml` leaves its lock projects out of the audit as it does the other own providers'. No job or workflow is new. The release workflows build the wheel through `pypi-inventory` and need no change.
- **Wheel test.** `tests/test_release_providers.py` doesn't start `dynamics-mujoco` from the release's wheels yet.
