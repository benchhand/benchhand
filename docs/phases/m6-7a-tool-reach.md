<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.7a: kernel `tool_reach` over the collision model

Bead bhn-bn3w.9.20 (design-v8.8 §14, M6.7). It closes bhn-3g4c and bhn-n02r8 into it; the lead closes or moves those beads. This is the kernel half. The host check that builds a request from a step's state and judges the reply comes later.

## What landed

- **The contract** (`contracts/provider/protocol/kernel/inspect.tsp`, protocol 2.13.0): the `tool_reach` operation of `kernel/inspect`.
  - `KernelToolReachInput` carries the geometry, the placed occurrences, the reaches and an optional `budget` of samples, 20,000 at most and by default.
  - A `KernelReach` names the operated `base`, the `unit` that moves with it, the occurrences `in_place` at the step's state, the `receiving` occurrence whose frame `approach` is in, `reach_mm` and the `envelope`. The envelope is a part number of the geometry (`envelope_part`) or a sourced STEP file with its sha256 (`envelope`).
  - `KernelToolReachOutput` has one subject per reach in the request's order, the obstacle sets built, the samples taken and the budget in force.
  - A subject holds the envelope's world bounds at the engaged pose, its samples and its intervals, each `clear`, `unbounded` or `collision`. It is `pass`, `fail` with `reach.collision`, or `unknown` with `reach.clearance_unbounded` or `reach.budget_exceeded`.
- **The frame** (`contracts/project/assembly.tsp`, 0.3.1): the descriptions of a `tool_access` entry now state the frames. `approach` is in the receiving part's frame, the step's `into`. `reach` is how far the envelope backs out. `envelope` and `envelope_part` are in the operated part's frame at the engaged pose: the step's `part`, or a unit's base, the part its bench step names. Only descriptions change.
- **`benchhand_kernel.reach`** and one entry in `inspection.OPERATIONS`.
  - The envelope is placed by the base's placement alone, and the approach is rotated by the receiving occurrence's.
  - Obstacles are `in_place` less `unit`. Reaches with the same obstacles share one obstacle set.
  - The walk is `sweep.Side`'s, M3.11's exact clearance bound and halving, on a prismatic motion of 1 mm per mm. Each sample is charged to the budget.
  - `sweep.py` gains two small seams: `Run.fcl`, so the reaches share one collision model, and `Side.walk(found)`, so a walk the budget stops keeps what it found.
  - Both kernels serve it: python-fcl only orders the obstacles.
- **Refusals** (`kernel.query_invalid`, never an answer in part): a reach id or occurrence named twice, an occurrence the request doesn't hold, a base outside its unit, an approach of length 0, a placement that isn't rigid, an envelope with no solid, and an envelope part with no geometry.

## Departures and known gaps

- **The ported envelope.** The reference's socket envelope is a tube over the screw head and a bar up to z 80 for its holder. The bar already passes through the bracket at the engaged pose. Here the envelope is the tube, and the tool access's `reach` is the bar's 50 mm. The bracket is then found at its distance along the approach, 10 mm, and not at the engaged pose.
- **A touching envelope is never certified.** An envelope that touches an obstacle at the engaged pose, such as a socket seated on a cover, has a distance of 0 there. The halving reaches its floor and the reach is `unknown`, as a touching joint is in M3.11. A directional bound would need a design decision.
- **The walk stops at the first collision**, so the travel past it isn't listed.
- **"A joint shifted by 5 mm"** is tested as the operated occurrence placed 5 mm away, the placement a joint shifted by 5 mm gives it. The kernel takes placements and no joint table.
- **Not wired to a build.** No host code sends `tool_reach`, and no `reach.*` code is registered in `benchhand_core.codes`. The host check registers them. No project fixture declares a tool access with an envelope, so the gate's run is on the ported reference fixture, not on a copy of a project record.

## Verification

`task kernel-test -- build123d|cadquery providers/kernel/tests/kernel/test_tool_reach.py`: 15 passed in each kernel, through the real provider. They are 15 failures or errors on origin/main, and 3 repeated build123d runs passed. `test_joint_sweep.py` and `test_inspect.py` still pass with the `sweep.py` seams.

| Case | Result |
|---|---|
| blocked-socket, the bracket in place | `fail`, `reach.collision` with `bracket` at 10 + 1/64 mm, clear to 10 - 1/64 |
| the bracket removed | `pass`, one clear interval from 0 to 50 mm |
| the screw placed 5 mm along y | the envelope's box moved by (0, 5, 0) |
| the screw turned a quarter about z | the box from x 20 to y 20 |
| the receiving part turned upside down | the approach reversed: `cover` at 0.5 + 1/64 mm |
| six reaches in two states | `obstacle_sets` 2 |
| budget 3 | `unknown`, `reach.budget_exceeded`, and the next reach too with 0 samples |
| bench unit, the unit moving | `pass`; with the body alone, `fail` against `cap` at 0 |
