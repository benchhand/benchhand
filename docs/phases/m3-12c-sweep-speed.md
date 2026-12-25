<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.12c: the joint sweep on the real lamp within its deadline

Bead bhn-9mtow. Design-v8.7 §6 (Motion sweeps) and §14 (M3.12). M3.12b (`docs/phases/m3-12b-lamp-sweep.md`) found that the real lamp's sweep took about 23 min against the 300 s that `kernel/inspect` gets, so a real project read `unknown` with `sweep.not_run`.

## What the profile showed

The lamp's `joint_sweep` request was rebuilt from the M3.12b run's project and STEP files and run through `inspection.op_joint_sweep` in the build123d environment, under py-spy.

- Joint `j-003` moves `head`, `head-bushing` and `head-insert` against `base`, `base-bushing` and `upper-link`: 9 pairs, of which 2 have meeting boxes at every pose.
- `head` and `upper-link` are 0.2 mm apart at every pose, across the hinge's axial gap. The bound took `head`'s reach of 126 mm from the axis, 2.2 mm per degree, so each 1 deg step was halved to 1/8 deg: 361 samples a side.
- Of the 1481 s, 1455 s were 814 calls of `measure.distance` (OCCT's `BRepExtrema_DistShapeShape`), about 1.8 s each for `head` against `upper-link`. The Booleans took 19 s and FCL 5 s.

## What changed

- **The bound takes the reach where a pair can meet.** A point where the pair meets between two samples lies in the other occurrence's box and near the moving occurrence's box at a sample. Its distance from the axis is at most the farthest corner of what those boxes share, and never more than the moving occurrence's own reach. Where they share nothing, the pair can't meet on that interval. For the lamp that reach is about 16 mm, so 0.2 mm certifies each 1 deg step: 46 samples a side. A prismatic joint keeps its bound.
- **The sweep's distances run on OCCT's thread pool** (`measure.distance(..., parallel=True)`), about 6 times faster for `head` against `upper-link`. Other callers keep the serial distance.
- The default deadline is unchanged.

## Timings

On fleet (64-core arm64), the lamp's request, from reading the STEP files to the result:

| Run | Load average | Wall time | Samples a side |
| --- | --- | --- | --- |
| Before, under py-spy | 200 down to 10 | 1481 s | 361 |
| Bound only, under py-spy | 7 | 201 s | 46 |
| After, under py-spy | 5 | 39 s | 46 |
| After, 3 runs | 5 to 21 | 36.5 s, 37.4 s, 37.1 s | 46 |
| After the magnitude bound and the evaluated motion | 20 | 37.7 s | 46 |

Both sides still `pass` with 45 deg.

## Tests

In `providers/kernel/tests/kernel/test_joint_sweep.py`:

- `test_a_thin_post_near_the_axis_of_a_long_arm_fails_where_the_exhaustive_sweep_first_finds_an_overlap`: an exhaustive sweep, with the exact Boolean at every 1/64 deg, first overlaps at 30.15625 deg. The sweep fails there and certifies only to 30.125 deg.
- `test_a_long_arm_turning_0_2_mm_between_the_plates_of_a_fork_is_certified_without_halving_a_first_step`: the lamp's hinge in small, with one sample a degree, 11 and 21 a side, where the old bound took 81 and 161.
- `test_in_hinge_sweep_high_fails_with_a_collision_at_the_first_halved_sample_past_60_deg_naming_the_block` now certifies one more 1/64 deg before the touch at 60 deg: `measured` is 60 less 1/64, where it was 60 less 2/64.
- `test_a_joint_at_2_48_is_refused_by_the_contract_and_by_the_kernel_and_never_swept`: review r1's revolute case and the delta review's prismatic case, both at 2\*\*48. At that size each evaluated pose rounds by more than the 1/64 a sweep resolves, so the revolute case read `pass` before fix1 and the prismatic one still read `pass` after it. The provider now refuses both with `invalid-params`, and the kernel refuses a request that gets past the contract with `kernel.query_invalid`. Both fail on c59d2721f.
- `test_past_the_admission_the_bound_of_the_poses_evaluated_at_2_48_mm_still_never_passes_the_slide`: the prismatic case again, with the admission check taken away. The bound now reads the motion from the two placements the model evaluates, so the side fails before the overlap at 21/64 mm. On c59d2721f the same request passed with `measured` 7/16.
- `test_a_slide_near_1e6_mm_fails_where_the_exhaustive_sweep_first_finds_a_thin_post`: an origin and a nominal near 999,990 mm, in range. A thin post sits between two first-step samples, and the exhaustive check of the evaluated poses every 1/64 mm first overlaps at 3 20/64 mm. The sweep fails there.
- `packages/benchhand-core/tests/checks/test_sweep.py::test_a_scene_placed_or_jointed_beyond_1e6_is_refused_by_the_contract_before_it_is_swept`: the host's request with a nominal or a placement of 2\*\*48 fails the generated contract, so the host never sends it and the sweep reads `unknown` with `sweep.not_run`. At 1e6 the request validates.

## The magnitude bound

`provider/protocol.schema.json` 3.0.0 bounds each number of a `joint_sweep` placement, and each of a joint's `axis`, `origin`, `nominal` and `range`, at `1e6` in magnitude (`KernelSweepMagnitude`). The kernel checks the same bound, `sweep.MAX_MAGNITUDE`, before it poses anything. A float's spacing at 1e6 is about 1e-10. The bound between two samples now comes from the two evaluated placements: the largest chord at a corner, over `2 cos(turn / 4)` for an arc, plus `MOTION_SLACK_MM` (1e-9 mm). The bump gate classes a tighter bound as breaking, so the schema takes a major version, but the wire protocol stays 1.

## Known gaps

- The real-lamp wheel test of M3.12b is on its own branch, so its 3000 s override of the `kernel/inspect` deadline is dropped there, not here.
- The baseline was measured once: it takes 25 min on a shared host.
- The thread pool is OCCT's default, one thread per core. Several sweeps at once on one host compete for the cores.
