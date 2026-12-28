<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Print readback reach on thin shade walls

Bead bhn-nnp24, from M3.R (the rc9 smoke on x86_64 with lib3mf). Design-v8.7 §6 (FDM), C-12. The readback's reach is the largest distance two meshes of one shape may lie apart, and the lamp's LMP-0004 sits close to it. This note answers the bead's three questions, records what was measured, and changes no limit.

## Answer

- **Does the reach scale with the export's deflection?** It already does: `readback.reach_mm(d)` is `2 * (d + d / 2) + 0.005` mm, so 0.155 mm at the deflection cap of 0.05 mm (`glb.LINEAR_CAP_MM`). LMP-0004 is at the cap (a diagonal of 100 mm or more gives 0.05 mm), so it gets the largest reach there is. Widening the reach for it is a loosening: a file that deviates by as much as the reach allows then passes. Nothing in this work proves a wrong file is still caught at a wider reach, so it stays 0.155 mm.
- **Should the export be finer for thin walls?** Not by the linear deflection. OCCT's mesher doesn't hold it on a torus of a large major radius and a small minor radius, which is the lamp's full-round rim (major 44.85 mm, minor 1.2 mm at a 2.4 mm wall). The angle is what bounds that torus. Tightening it is a change to every GLB, print file and part-cache key, so it is its own bead, and the numbers below don't make the case for it.
- **Is this the correct limit?** Yes. Where the export's own mesh of a shape lies farther from its STEP than the reach, a correct file can't be told from a wrong one, so the readback is `unknown` with `readback.not_compared`: never a pass, never a fail. That is the designed fail-closed answer (M3.20b). The explanation of `readback.not_compared` and the check's message now say so, and point here.

## What was measured

Host: Linux arm64, which has no lib3mf, so the files were not read back. What ran is the step before any file is read: `export.readback_expected`, which holds the export's own mesh of the STEP to the bare reach (`print_readback.vouched`). That is the step the bead's numbers come from. Environment: the cadquery test lock's `cadquery-ocp 7.9.3.1.1` and `cadquery 2.8.0` (`providers/kernel/locks/kernel-cadquery.test.txt`), `numpy 2.5.5`. The fixture is `tests/fixtures/lamp-fdm-fea/parts/LMP-0004` with only `shade_wall` changed. The deflection is 0.05 mm for every wall, and the reach 0.155 mm.

| `shade_wall` (mm) | Doubt | Lowest bound on the farthest point (mm) | Upper bound (mm) |
|---|---|---|---|
| 2.0 | the export's own mesh fails its comparison | 0.1716 | 0.1716 |
| 2.05 to 2.1 | none | 0.1056 to 0.1171 | 0.1238 to 0.1266 |
| 2.2 | none | 0.1126 | 0.1328 |
| 2.4 | none | 0.1245 | 0.1449 |
| 2.5 | none | 0.1309 | 0.1507 |
| 2.55 | none | 0.1468 | 0.1540 |
| 2.6 to 4.0, every 0.05 | none, except the 2.15 failure below | under 0.15 | 0.1493 at most |

- **2.4 mm** gives the bead's 0.1449 mm upper bound. **2.5 mm** gives 0.1507 mm here, not the bead's 0.1555 mm, so the x86_64 run differs in the last digits and the flip at 2.5 mm is **not reproduced on this host**: no wall from 2.05 to 4.0 mm (every 0.05 mm) gave a doubt, and 0.154 mm is the highest upper bound.
- **2.0 mm is a true miss.** A point of the export's own mesh lies 0.1716 mm from the shell, so the readback is `unknown`. The rim torus is the cause: that mesh lies up to 0.2011 mm from it (the farthest centre of any of its triangles), four times the deflection.
- **At 2.4 mm the same mesh misses too, and the vouch doesn't see it.** The rim torus's mesh lies up to 0.1696 mm from it, past the reach, yet no sampled point shows it and the shell vouches. The vouch is a sample of 600 points a side (`print_shapes.MAX_POINTS`), the design limit M3.20 states, so a pass here rests on the sample. This is not new, and it is no wrong pass for a wrong file: a file that follows the export's mesh is the file the export wrote.
- **The upper bound grows with the wall, and isn't a mesh error.** It rises by 0.006 mm per 0.05 mm of wall between 2.2 and 2.55 mm. The points that set it lie on the rim torus, near its tangent faces, and are credited to the face of the nearest reference triangle, which is the neighbouring shade face. A point above the reach is re-measured on the torus (`print_shapes._forward`, the `far` points), so this bound can't turn a pass into `not_compared` by itself.
- **2.15 mm fails to export at all**: `glb.MeshError: a face has no triangle`, raised by `export.tessellate`. It is a different fault from the readback's reach and isn't chased here. It needs its own bead.

## The mesher and the angle

The rim torus (face 28 at a 2.4 mm wall), meshed at the export's settings and at others, as the farthest centre of any triangle from the torus:

| Linear deflection (mm) | Angle (rad) | Farthest centre from the torus (mm) | Triangles of the whole part |
|---|---|---|---|
| 0.05 | 0.25 (export) | 0.1696 | 32,336 |
| 0.05 | 0.1 | 0.0131 | 68,558 |
| 0.025 | 0.25 | 0.0787 | 51,050 |
| 0.0125 | 0.25 | 0.0529 | 88,432 |
| 0.025 | 0.1 | 0.0828 | 88,890 |

The linear deflection alone is not monotonic and a tenth of the angle is not either (0.025 mm at 0.1 rad is worse than 0.05 mm at 0.1 rad). At an angle of 0.1 rad with the export's deflection, every face of the part lies within 0.0423 mm of its surface at 2.4 mm (0.0413 mm at 2.5 mm), at twice the triangles. That doesn't widen the readback's margin at 2.4 or 2.5 mm (0.1373 and 0.1431 mm upper bounds), because those bounds aren't mesh error. It does let a 2.0 mm wall vouch (0.1292 mm). A change of the angle has a cost no test here prices: every print file, GLB and part key changes. It is left to the owner.

## For users

A thin rounded rim or fillet on a large part can read `unknown` with `readback.not_compared`, and an edit that changes its radius can flip it. Nothing is wrong with the files: the readback can't prove them right. It never reads a pass for them. Check the files in a slicer, or waive `fdm.print_readback` for the part with a reason.

## Known gaps

- The flip at 2.5 mm on x86_64 is not reproduced. A run on x86_64 with lib3mf should print `print_shapes._forward`'s bounds for LMP-0004 at 2.4 and 2.5 mm to show which point sets the 0.1555 mm.
- The table's shades are one fixture's. Another model with another rim may differ.
