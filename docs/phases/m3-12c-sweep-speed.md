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

Both sides still `pass` with 45 deg.

## Tests

In `providers/kernel/tests/kernel/test_joint_sweep.py`:

- `test_a_thin_post_near_the_axis_of_a_long_arm_fails_where_the_exhaustive_sweep_first_finds_an_overlap`: an exhaustive sweep, with the exact Boolean at every 1/64 deg, first overlaps at 30.15625 deg. The sweep fails there and certifies only to 30.125 deg.
- `test_a_long_arm_turning_0_2_mm_between_the_plates_of_a_fork_is_certified_without_halving_a_first_step`: the lamp's hinge in small, with one sample a degree, 11 and 21 a side, where the old bound took 81 and 161.
- `test_in_hinge_sweep_high_fails_with_a_collision_at_the_first_halved_sample_past_60_deg_naming_the_block` now certifies one more 1/64 deg before the touch at 60 deg: `measured` is 60 less 1/64, where it was 60 less 2/64.
- `test_a_huge_nominal_bounds_the_arm_by_the_angle_the_model_evaluates_not_the_step_requested`: at a nominal of 2\*\*48 deg, the joint value rounds, so half a degree turns the arm 9/1024 rad. The exhaustive Boolean check of the poses the model evaluates first overlaps at 30/64 deg, with both ends clear. The bound now takes the turn the model evaluates, so the sweep fails there. With the requested step it read `pass`.

## Known gaps

- The real-lamp wheel test of M3.12b is on its own branch, so its 3000 s override of the `kernel/inspect` deadline is dropped there, not here.
- The baseline was measured once: it takes 25 min on a shared host.
- The thread pool is OCCT's default, one thread per core. Several sweeps at once on one host compete for the cores.
