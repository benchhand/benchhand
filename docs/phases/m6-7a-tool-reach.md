<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.7a: kernel `tool_reach` over the collision model

Bead bhn-bn3w.9.20 (design-v8.8 §14, M6.7). It closes bhn-3g4c and bhn-n02r8 into it; the lead closes or moves those beads. This is the kernel half. The host check that builds a request from a step's state and judges the reply comes later.

## What landed

- **The contract** (`contracts/provider/protocol/kernel/inspect.tsp`, protocol 2.16.0): the `tool_reach` operation of `kernel/inspect`.
  - `KernelToolReachInput` carries the geometry, the placed occurrences, the reaches and an optional `budget` of samples, 20,000 at most and by default.
  - A `KernelReach` names the operated `base`, the `unit` that moves with it, the occurrences `in_place` at the step's state, the `receiving` occurrence whose frame `approach` is in, `reach_mm` and the `envelope`. The envelope is a part number of the geometry (`envelope_part`) or a sourced STEP file with its sha256 (`envelope`).
  - `KernelToolReachOutput` has one subject per reach in the request's order, the obstacle sets built, the samples taken and the budget in force.
  - A subject holds the base's world placement, the envelope's world bounds at the engaged pose, its samples and its intervals, each `clear`, `unbounded` or `collision`. It is `pass`, `fail` with `reach.collision`, or `unknown` with `reach.clearance_unbounded` or `reach.budget_exceeded`.
  - The schema holds a pass to its evidence: at least one reach, two samples at least, positive `measured` travel, and exactly one interval, `clear` from 0 to a travel above 0 and naming no obstacle. It can't hold that interval against the request, so the host checks that it ends at the reach's `reach_mm`.
  - The hook's coverage is `pass` only when every subject is `pass` or `fail`. A subject left `unknown` makes it `unknown`, with a reason that counts them.
  - The intervals of a request list at most 1 MiB of obstacle paths. An interval past that counts the rest in `obstacles_omitted`. A subject lists no more intervals than its samples, besides its collision, so the budget bounds them too.
- **The frame** (`contracts/project/assembly.tsp`, 0.4.1): the descriptions of a `tool_access` entry now state the frames. `approach` is in the receiving part's frame, the step's `into`. `reach` is how far the envelope backs out. `envelope` and `envelope_part` are in the operated part's frame at the engaged pose: the step's `part`, or a unit's base, the part its bench step names. Only descriptions change.
- **`benchhand_kernel.reach`** and one entry in `inspection.OPERATIONS`.
  - The envelope is placed by the base's placement alone, and the approach is rotated by the receiving occurrence's.
  - Obstacles are `in_place` less `unit`. Reaches with the same obstacles share one obstacle set.
  - A sourced envelope is read and verified once for each path and sha256, however many reaches share it.
  - The approach is scaled by its largest component before it is rotated, so any nonzero length names a direction.
  - The walk is `sweep.Side`'s, M3.11's exact clearance bound and halving, on a prismatic motion of 1 mm per mm. Each sample is charged to the budget.
  - The bound between two samples is M3.12c's (#1262): half the envelope's displacement between the two placements the walk evaluates, plus 1e-9 mm, at the largest corner of the envelope's box or of where it meets the obstacle's box. It is never read from the requested travel. `Backout.placements` gives those placements, so the reach takes the same rule as a joint sweep, with no step bound of its own.
  - `sweep.py` gains two small seams: `Run.fcl`, so the reaches share one collision model, and `Side.walk(found)`, so a walk the budget stops keeps what it found.
  - Both kernels serve it: python-fcl only orders the obstacles.
- **Refusals** (`kernel.query_invalid`, never an answer in part): a reach id or occurrence named twice, an occurrence the request doesn't hold, a base outside its unit, an approach of length 0, a placement that holds a number beyond 1e6 (`sweep.MAX_MAGNITUDE`, the kernel's admission rule as for `joint_sweep`), a placement that isn't rigid or whose last row isn't exactly 0 0 0 1, an envelope with no solid, and an envelope part with no geometry. Every occurrence's placement is checked before any file is read, including a unit member that is never placed.

## Departures and known gaps

- **The ported envelope.** The reference's socket envelope is a tube over the screw head and a bar up to z 80 for its holder. The bar already passes through the bracket at the engaged pose. Here the envelope is the tube, and the tool access's `reach` is the bar's 50 mm. The bracket is then found at its distance along the approach, 10 mm, and not at the engaged pose.
- **A touching envelope is never certified.** An envelope that touches an obstacle at the engaged pose, such as a socket seated on a cover, has a distance of 0 there. The halving reaches its floor and the reach is `unknown`, as a touching joint is in M3.11. A directional bound would need a design decision.
- **The walk stops at the first collision**, so the travel past it isn't listed.
- **"A joint shifted by 5 mm"** is tested as the operated occurrence placed 5 mm away, the placement a joint shifted by 5 mm gives it. The kernel takes placements and no joint table.
- **Not wired to a build.** No host code sends `tool_reach`, and no `reach.*` code is registered in `benchhand_core.codes`. The host check registers them. No project fixture declares a tool access with an envelope, so the gate's run is on the ported reference fixture, not on a copy of a project record.

## Verification

`task kernel-test -- build123d|cadquery providers/kernel/tests/kernel/test_tool_reach.py`: 24 passed in each kernel, through the real provider. The first 15 are 15 failures or errors on origin/main. The first fix round added 8 kernel cases: 6 fail on that round's first head (a891cc81), and the case of a second path with the same sha256 and the sliver case guard behaviour it already had. That round also strengthened the bench-unit case, which fails there too. The second fix round added 1 kernel case, the receiving placement whose last row isn't exactly 0 0 0 1, which fails on its first head (1b3d490d). The contract regressions are separate: `tests/test_kernel_contracts.py` has 12 mutations of the 50 mm pass for the Python and Ajv validators, and the 3 that the second round added (a clear interval of zero travel, one that starts past 0, and two clear intervals) are accepted on 1b3d490d. `test_joint_sweep.py` and `test_inspect.py` still pass with the `sweep.py` seams.

| Case | Result |
|---|---|
| blocked-socket, the bracket in place | `fail`, `reach.collision` with `bracket` at 10 + 1/64 mm, clear to 10 - 1/64 |
| the bracket removed | `pass`, one clear interval from 0 to 50 mm |
| the screw placed 5 mm along y | the envelope's box moved by (0, 5, 0) |
| the screw turned a quarter about z | the box from x 20 to y 20 |
| the receiving part turned upside down | the approach reversed: `cover` at 0.5 + 1/64 mm |
| six reaches in two states | `obstacle_sets` 2 |
| budget 3 | `unknown`, `reach.budget_exceeded`, and the next reach too with 0 samples |
| bench unit, the unit moving | `pass`; with the body alone, `fail` against `cap` at 0; `base_placement` the submitted quarter turn at x 100 |
| the clear reach with budget 1 | coverage `unknown` with a reason; the subject `unknown`, `reach.budget_exceeded`, 1 sample, no `measured` |
| approach 0 0 -1e-12 | the same pass as 0 0 -1 |
| six reaches, one sourced envelope | the file read once |
| the cap's placement sheared | `kernel.query_invalid` naming `cap` |
| the cap receiving, its last row 0 0 5e-7 1 | `kernel.query_invalid` naming `cap`, no `values`; with the exact row, `pass` |
| a 0.001 mm envelope past a 0.001 mm obstacle between samples | `unknown`, `reach.clearance_unbounded` |
| a unit member placed at x 2**48 | `kernel.query_invalid`, "holds a number beyond 1e+06 in magnitude", no `values`, no part read |

## Re-cut onto M3.12c

#1262 (M3.12c) removed `Joint.axis` and `Joint.rate`, and with them `Pair.rate`, and reads the bound between two samples from the evaluated placements. The first cut built its `sweep.Joint` with an axis and each `sweep.Pair` with a rate of 1.0, so on main both kernels' `tool_reach` raised a `TypeError`. The re-cut drops both, so the reach's bound is the evaluated-motion one with its slack. It also admits a placement only up to 1e6, through the same `sweep.bounded` rule. A 2**48 placement rounds each pose by 1/16 mm, more than the 1/64 mm a walk resolves. `reach_mm` is bounded on the wire at 10,000 mm, and `approach` gives only a direction.
