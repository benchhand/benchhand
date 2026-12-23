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
  - *Between samples.* A pair is certified clear on an interval when its exact distance at both ends exceeds how far any point of the moving occurrence can move: `r` times half the step in radians for a revolute joint, with `r` the farthest corner of its bounding box from the axis, or half the step for a prismatic one. The bounding boxes' gap stands in for the exact distance where it already exceeds the bound, and is never more than it. Pairs not certified halve the step, down to 1/64 of the first step, and only they are sampled again. The search runs outwards from nominal: an interval's middle sample, then its earlier half, then its later half, and only then the first-step sample at its end, so a later overlap never hides an earlier one. A side with any travel, however short, has its end sampled and its interval bounded.
  - *Fit regions.* An interface whose regions all contain the joint's origin leaves out of the bound only what the sample rule excuses. A component the fit doesn't explain reaches outside one of its regions, so the fit's bound is each region's remainder (its occurrence with the region cut, in that occurrence's frame) against the whole of the other occurrence. A remainder with nothing left meets nothing, but the other side's remainder is still bounded. A pair with several fits is certified when one fit's bound clears it. A cut OCCT can't make gives that fit no bound, and the pair falls back on the plain distance of the two occurrences. Each result lists the interfaces whose regions were cut and left out.
  - *Results.* `fail` names the pose and the pair. Its `measured` is the travel from nominal up to which every interval, halved ones included, is certified clear. `pass` has the authored travel. `unknown` lists up to 64 intervals with no bound and has no `measured`.
- **`measure.cut_box`**, used for the region cuts.

## Departures from the design text

- A component that reaches a fit region's face within 1e-6 mm is inside it, where `no_interference` calls it on the boundary (`interference.fit_boundary`). A region is often the box of its feature, as the slider's is, so the overlap ends at the face. Without this the slider fixture couldn't pass.
- A rotated occurrence's component is read in the frame of the region's occurrence when its world box falls outside the region: the component's own solid is moved back to that frame and its tight bounds taken. The fixtures place both plates at 30 deg about Z, and a world box round the pin's thin tube is far larger than the tube. M3.3b's `no_interference` reads only the world box. `measure.Component` now carries its solid for this.
- `r` is taken per moving occurrence, not for the whole subtree. That is never larger than the subtree's, so a certified interval stays certified.
- A pair that touches at a sample, with no overlap, has a distance of 0, which no interval can certify. In `hinge-sweep` the plate meets the block at exactly 60.0 deg, so the halving reaches its floor on both sides of it: `measured` is 59.96875 (the bound uses the plate's farthest corner, so the last 1/32 deg before the touch is not certified) and the first overlap is at 60.015625. The slider meets its stop at 20.0 mm: `measured` is 19.984375 and the first overlap is at 20.015625.

## Verification

`task kernel-test -- build123d providers/kernel/tests/kernel/test_joint_sweep.py`, on the M3.19 fixtures, run through the provider over the protocol:

| Case | Result |
|---|---|
| `hinge-sweep-clear` | `low` pass, `measured` 45 deg. `high` pass, 90 deg. Both name IF-001 as left out |
| `hinge-sweep` | `low` pass, 45. `high` fail at 60.015625 deg naming `stop-block`, `measured` 59.96875 |
| `hinge-sweep`, block moved 0.001 mm off the plate at 60 deg, range ending at 60 | `high` unknown, `sweep.clearance_unbounded`, last interval 59.984375 to 60 (1/64 deg) |
| `hinge-sweep-lug` | `high` fail at 30.46875 deg, between the samples at 30 and 31, pair `moving` and `fixed`, `measured` 30.453125. `low` pass |
| `slider-sweep` | `low` pass, 20 mm. `high` fail at 20.015625 mm naming `end-stop`, `measured` 19.984375 |
| a 0.05 mm fin and post, at 30.5 deg and at 10.5 mm | fail at 30.359375 deg (`measured` 30.34375) and at 10.453125 mm (`measured` 10.4375), never a pass. The prismatic fin first reaches the post at 10.45 mm |
| the prismatic fin, a second post at 11 mm | fail at 10.453125 naming `post`, not the overlap at the sample at 11 |
| the prismatic fin, a fit whose post region holds the whole post and whose fin region only the fin's middle | fail naming `post`: the empty post remainder doesn't clear the fin's |
| a prismatic side of 5e-10 mm from a touch | `unknown`, the interval 0 to 5e-10 unbounded |
| a fit whose region has no thickness | not left out; the low side passes on the plain distance and the high side fails at 10.453125 |
| a fixed joint | `not_applicable`, `fixed_joint`, no side |

Two runs of `hinge-sweep` in two providers give equal results. A sweep of a fixture takes about 1 to 3 s in OCCT, so the module is a kernel-suite module and never a pull request case.

## Known gaps

- A region of no thickness is the cut failure the tests reach; an OCCT Boolean that fails takes the same path but no fixture makes one fail.
- Nothing tests that a component is read in the region's frame by its own solid rather than matched by volume rank: the lug and clear fixtures pass both ways.
- The fit-boundary departure above stands: the review asked for a component on a region's face to stay unbounded, as `no_interference` reads it. That makes `slider-sweep`'s low side `unknown` unless its region grows past the carriage, which is M3.19's fixture, so it waits for the lead's ruling.
- A fit region is cut only where it contains the joint's origin. A fit whose regions don't is explained nowhere, so its overlap is a collision.
- The result doesn't list the intervals past the 64th that have no bound, and stops halving once it holds 64.
- Sweeps of the lamp's real joints are M3.12's: the host builds this request from the scene and the record. A joint whose parent or child is a subassembly path, not an occurrence, is refused by `kinematics`, as in M3.19.
- macOS arm64 and Linux arm64 weren't run (this host is Linux x86-64).
