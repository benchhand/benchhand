<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.11: the kernel `joint_sweep` operation

Bead bhn-ni4ib.12. Design-v8.7 §6 (Motion sweeps) and §14 (M3.11). It sweeps over M3.19's collision model, kinematics and fixtures [C-57].

## What landed

- **The contract** (`contracts/provider/protocol.tsp`): `KernelJointSweepInput` and `KernelJointSweepOutput`, a new `kernel/inspect` operation. The request carries the scene's occurrences at nominal, the joint table (a fixed joint too, because its child rides on its parent) and the `fit` and `contact` interfaces as occurrence pairs with the regions they state. The result has one subject per side of each revolute or prismatic joint (`pass`, `fail` with `sweep.collision`, `unknown` with `sweep.clearance_unbounded`) and one `not_applicable` with `fixed_joint` per fixed joint. The wire protocol version and `x-version` stay as they were: the operation is a new member of an existing `oneOf`, as `wall_thickness` was.
- **`benchhand_kernel.sweep`**: the operation. `inspection.op_joint_sweep` serves it, and refuses it with `kernel.query_invalid` in an environment without python-fcl and pin (the cadquery lock).
  - *Samples.* A pose every 1 deg or 1 mm from nominal to the range's end, the end last. Each pose runs the exact overlap components of every moving occurrence against every occurrence that stays. FCL orders the pairs, nearest first, and clears none.
  - *Between samples.* A pair is certified clear on an interval when its exact distance at both ends exceeds how far any point of the moving occurrence can move: `r` times half the step in radians for a revolute joint, with `r` the farthest corner of its bounding box from the axis, or half the step for a prismatic one. The bounding boxes' gap stands in for the exact distance where it already exceeds the bound, and is never more than it. Pairs not certified halve the step, down to 1/64 of the first step, and only they are sampled again.
  - *Fit regions.* An interface whose regions all contain the joint's origin leaves only those regions out of the bound: each region is cut from the occurrence it is stated on, in that occurrence's frame, so a lug on the moving plate and a stop on the bushing's plate are bounded like any other pair. A cut OCCT can't make leaves the pair with no bound. Each result lists the interfaces left out.
  - *Results.* `fail` names the pose and the pair. Its `measured` is the last first-step sample up to which every interval is certified clear. `pass` has the authored travel. `unknown` lists up to 64 intervals with no bound and has no `measured`.
- **`measure.cut_box`**, used for the region cuts.

## Departures from the design text

- A component that reaches a fit region's face within 1e-6 mm is inside it, where `no_interference` calls it on the boundary (`interference.fit_boundary`). A region is often the box of its feature, as the slider's is, so the overlap ends at the face. Without this the slider fixture couldn't pass.
- A rotated occurrence's component is read in the frame of the region's occurrence when its world box falls outside the region. The fixtures place both plates at 30 deg about Z, and a world box round the pin's thin tube is far larger than the tube. M3.3b's `no_interference` reads only the world box.
- `r` is taken per moving occurrence, not for the whole subtree. That is never larger than the subtree's, so a certified interval stays certified.
- A pair that touches at a sample, with no overlap, has a distance of 0, which no interval can certify. In `hinge-sweep` the plate meets the block at exactly 60.0 deg, so the interval from 59 to 60 is not certified and the first overlap is at 61 deg: `measured` is 59, not 60. The same holds for the slider at 20.0 mm: the first overlap is at 21 and `measured` is 19.

## Verification

`task kernel-test -- build123d providers/kernel/tests/kernel/test_joint_sweep.py`, on the M3.19 fixtures, run through the provider over the protocol:

| Case | Result |
|---|---|
| `hinge-sweep-clear` | `low` pass, `measured` 45 deg. `high` pass, 90 deg. Both name IF-001 as left out |
| `hinge-sweep` | `low` pass, 45. `high` fail at 61 deg naming `stop-block`, `measured` 59 |
| `hinge-sweep`, block moved 0.001 mm off the plate at 60 deg, range ending at 60 | `high` unknown, `sweep.clearance_unbounded`, last interval 59.984375 to 60 (1/64 deg) |
| `hinge-sweep-lug` | `high` fail at 30.5 deg, between the samples at 30 and 31, pair `moving` and `fixed`, `measured` 30. `low` pass |
| `slider-sweep` | `low` pass, 20 mm. `high` fail at 21 mm naming `end-stop`, `measured` 19 |
| a 0.05 mm fin and post, 30.5 deg and 10.5 mm | fail at 30.5 and at 10.5, never a pass |
| a fixed joint | `not_applicable`, `fixed_joint`, no side |

Two runs of `hinge-sweep` in two providers give equal results. A sweep of a fixture takes about 1 to 3 s in OCCT, so the module is a kernel-suite module and never a pull request case.

## Known gaps

- Nothing tests the path where the region cut fails: OCCT's Boolean doesn't fail on the fixtures, and a region the pair's samples would reject can't reach it. The pair then has no bound, and the sweep is `unknown` unless a sample finds an overlap.
- A fit region is cut only where it contains the joint's origin. A fit whose regions don't is explained nowhere, so its overlap is a collision.
- The result doesn't list the intervals past the 64th that have no bound, and stops halving once it holds 64.
- Sweeps of the lamp's real joints are M3.12's: the host builds this request from the scene and the record. A joint whose parent or child is a subassembly path, not an occurrence, is refused by `kinematics`, as in M3.19.
- macOS arm64 and Linux arm64 weren't run (this host is Linux x86-64).
