<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.5a: thin horizontal skins judged by layer count

Bead bhn-bn3w.9.15 (design-v8.8 §14, M6.5). It rewrites bhn-fpou; the lead closes or moves that bead.

## What landed

- **Kernel** (`contracts/provider/protocol/kernel/inspect.tsp`, protocol 2.19.0): `wall_thickness` takes an optional `rotation`, the part's hinted orientation. A sampled part's row gains the optional `skins`, with `unskinned_min_mm` and `rays_outside_skins`.
  - **Skins.** A skin is a `KernelWallSkin`: an `upper_face` that faces up above a `lower_face` that faces down, their regions overlapping in x and y. `thickness_mm` is the exact distance between their planes in z, never rounded up. `benchhand_kernel.skins` finds them over the valid closed solids of the part turned by the rotation. Only planar faces pair, so a domed or slanted skin is in no pair.
  - **The rays apart from the skins, as information.** No verdict reads these fields. The kernel sorts each wall ray that hit. A skin's own ray runs from one face of a listed pair to the other, the first face it leaves the material through. `unskinned_min_mm` is the shortest ray that isn't one. `rays_outside_skins` counts the rest that lie in no listed skin of their solid, `across` and `up` by their direction in the turned part. A ray lies in a skin when both its ends are between the skin's planes and over the region its faces share, and it is at least as long as the skin is thick. A ray across a plate lies in the plate's skin. A ray across an upright wall lies in none, even inside the wall's own 20 mm top-to-bottom pair.
  - **Bounds.** A part with more than 400 horizontal planar faces over all its solids gets no `skins`, and absence lists nothing. At most 1,000 pairs are kept, the thinnest. A rotation about an axis of no length is refused with `kernel.query_invalid` before any part is read.
  - The wall sample is still of the part as modelled.
- **Calibration** (`contracts/process/fdm.tsp`, 0.3.0): `FdmCalibration.min_skin_layers`, an integer from 1 to 1000.
- **`fdm.min_feature`**: the plugin's wall request carries the hinted rotation. A skin can only add a fail, and the result is the worse of the skin rule and the wall rule.
  - **The wall rule** is main's, unchanged, over every sampled ray, a skin's own too. `sampled_min_mm` fails under the calibrated `min_feature_mm` or one nozzle, and warns under two nozzles. Otherwise the wall is `unknown` with `wall.sampled`, never `pass`, because a sample is a lower-bound witness.
  - **The skin rule.** The thinnest listed skin is counted in whole layers of the hinted `layer_height_mm`, else of the saved machine's `layer_max_mm`. It fails when it holds fewer than `calibrated.min_skin_layers`, with basis `calibrated`, or else fewer than 3, with basis `generic`. The message names the layer count. The count is exact decimal arithmetic over the figures as written: 0.6 mm holds 3 layers of 0.2 mm, and 0.749999875 mm holds 2 of 0.25 mm. A skin with enough layers, or a part with no layer height at all, adds nothing.
  - **What this gives.** A 0.4 mm floor at 0.2 mm layers fails, naming 2 layers against 3. A 0.6 mm floor on a 0.4 mm nozzle reads the wall rule's `warn` under two nozzles, not `pass`. A dome reads the wall rule, `warn` at 0.6 mm and `unknown` at 1.2 mm, never `pass`.

## Departures and known gaps

- **No skin passes a wall.** The kernel sets a skin's own rays apart, but a skin is exact only about its two planes. Review 2 showed three ways that split gave false credit. A through-hole's 0.3 mm ligament fell between samples. Rays that missed were dropped at 149/150 coverage. A schema-valid reply could claim the thinnest ray for a thinner skin. So the consumer reads none of `unskinned_min_mm` and `rays_outside_skins`.
- **A pair may span a cavity.** The top and bottom of a hollow block pair too, besides each skin of the cavity. The thinnest decides, so the extra pair can only add a thicker one, which adds nothing.
- **Part orientation of a pair.** A pair is only as horizontal as its hint's rotation makes it, to a 1e-9 tolerance on the unit normal.
- **The thickness is never rounded up.** It is the float nearest the exact difference of the two plane heights, or the next one down when that nearest is above it. A 0.74999999975 mm floor reads as that, 2 layers of 0.25 mm, where the earlier 9-decimal rounding gave 0.75 and 3 layers. The cost falls on a floor modelled away from z = 0. From z 10.0 to 10.6 it is 0.5999999999999996 mm, so at 0.2 mm layers it reads 2 layers and fails. That fail is conservative, and it only happens on an exact layer boundary.

## Verification

`task kernel-test -- build123d|cadquery providers/kernel/tests/kernel/test_wall_skins.py providers/kernel/tests/kernel/test_inspect.py` runs the review's regressions on the real provider and judges its rows with the real check. Those regressions are a 0.65 mm floor beside a 0.7 mm upright wall, a 0.4 mm skin beside a 0.39995 mm wall at 0.125 mm layers, 0.6 and 1.2 mm domes, and a floor beside a dome. Review 2 added a 0.74999999975 mm floor at 0.25 mm layers, which fails, and the through-hole ligament, which doesn't pass. Its missed-ray and spoofed-ray rows are core cases: neither passes, and the spoofed row still fails the calibrated 0.75 mm wall. Each of review 2's regressions fails on e219d1fc. The core cases are in `packages/benchhand-core/tests/process/test_fdm.py`, and the schema rules in `tests/test_kernel_contracts.py`. `task contracts-check` is clean.
