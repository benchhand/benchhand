<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Motion

Goal: Check that each moving joint reaches its travel without a collision, and that a joint meant to hold its pose holds it under gravity and its payload.

## Joint sweeps

- Each revolute or prismatic joint of `assembly.toml` gives two `joint_sweep` pairs, on `<joint>/low` and `<joint>/high`: the build poses the joint at each end of its travel and checks the placed solids there. A fixed joint has no travel, so its pair is not applicable with `joint.fixed`.
- A sweep checks the two ends, never the path between them: never claim that a joint moves freely all the way from its two ends alone.
- Bind a travel requirement to `joint_sweep` with a limit in `deg` for a revolute joint or `mm` for a prismatic one.

## Motion cases

- A `[[motion_case]]` in `assembly.toml` is one dynamics run. It names the `held` joints, `gravity_m_s2`, a `duration`, the `payload` masses, and for each joint its `start` pose and its sourced `friction_nm` and `damping`.
- `motion.hold` measures how far each held joint drifts from its start, on `<case>/<joint>`: degrees for a revolute joint, mm for a prismatic one. Bind a holding requirement to it with a `max` limit.
- A held joint with no `friction_nm` isn't run, and its result is `unknown` with `motion.friction_missing`. Give a friction you measured or looked up, with its `source`, and never invent one.
- Simulated motion is no clearance evidence: no collision check reads it.

```toml https://benchhand.dev/contracts/project/assembly.schema.json
```
