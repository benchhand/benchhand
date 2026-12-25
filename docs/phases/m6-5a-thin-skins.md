<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.5a: thin horizontal skins judged by layer count

Bead bhn-bn3w.9.15 (design-v8.8 §14, M6.5). It rewrites bhn-fpou; the lead closes or moves that bead.

## What landed

- **Kernel** (`contracts/provider/protocol/kernel/inspect.tsp`, protocol 2.18.0): `wall_thickness` takes an optional `rotation`, the part's hinted orientation. A sampled part's row gains the optional `skins`, with `unskinned_min_mm` and `rays_outside_skins`.
  - **Skins.** A skin is a `KernelWallSkin`: an `upper_face` that faces up above a `lower_face` that faces down, their regions overlapping in x and y. `thickness_mm` is the exact distance between their planes in z, to 9 decimals. `benchhand_kernel.skins` finds them over the valid closed solids of the part turned by the rotation. Only planar faces pair, so a domed or slanted skin is in no pair.
  - **The rays apart from the skins.** The kernel sorts each wall ray that hit. A skin's own ray runs from one face of a listed pair to the other, the first face it leaves the material through. `unskinned_min_mm` is the shortest ray that isn't one. `rays_outside_skins` counts the rest that lie in no listed skin of their solid, `across` and `up` by their direction in the turned part. A ray lies in a skin when both its ends are between the skin's planes and over the region its faces share, and it is at least as long as the skin is thick. A ray across a plate lies in the plate's skin. A ray across an upright wall lies in none, even inside the wall's own 20 mm top-to-bottom pair.
  - **Bounds.** A part with more than 400 horizontal planar faces over all its solids gets no `skins`, and absence lists nothing. At most 1,000 pairs are kept, the thinnest. A rotation about an axis of no length is refused with `kernel.query_invalid` before any part is read.
  - The wall sample is still of the part as modelled.
- **Calibration** (`contracts/process/fdm.tsp`, 0.3.0): `FdmCalibration.min_skin_layers`, an integer from 1 to 1000.
- **`fdm.min_feature`**: the plugin's wall request carries the hinted rotation. The result is the worst of the skin step and the wall steps.
  - **The skin step.** The thinnest listed skin is counted in whole layers of the hinted `layer_height_mm`, else of the saved machine's `layer_max_mm`. It is judged against `calibrated.min_skin_layers` with basis `calibrated`, else 3 with basis `generic`. The count is exact decimal arithmetic over the figures as written: 0.6 mm holds 3 layers of 0.2 mm, and 0.749999875 mm holds 2 of 0.25 mm. With no layer height at all the step is `unknown` with `hint.missing`.
  - **The wall steps.** `unskinned_min_mm` is judged by the nozzle rule. A ray that runs up or down outside every skin is `unknown` with `wall.sampled`, even beside a warning, because a curved or sloped skin can't be judged by layers. With no thin ray, the walls pass only when a skin is listed and no ray lies outside every skin. A ray across an upright wall, or any ray outside the skins, leaves the walls `unknown` with `wall.sampled`.
  - **A row that can't vouch for its skins.** Without the two fields, or with fields that don't read or don't agree with the sample, every ray is a wall's, judged on `sampled_min_mm` with no pass. A thinnest ray shorter than the thinnest skin and than every other ray doesn't agree. So does a ray outside the skins with no shortest other ray.

## Departures and known gaps

- **What a skin's pass covers.** A skin is exact only about its two planes. A ray that lies in a skin, such as one across a plate, is still a sample of the plate's width in x and y, and a narrower neck between samples isn't seen. The design's 0.6 mm floor passes only on that allowance. A ray of the same plate thinner than the nozzle rule still fails or warns.
- **A pair may span a cavity.** The top and bottom of a hollow block pair too, besides each skin of the cavity. The thinnest decides, so the extra pair can only add a thicker, passing one. A ray from the block's floor meets the cavity first, so it is the cavity skin's own ray, never the spanning pair's.
- **A ray lies in a skin by its two ends.** A ray whose ends are in a skin's region but whose middle leaves it, around a notch in x and y, still counts as lying in it. It runs through material all the way.
- **Part orientation of a pair.** A pair is only as horizontal as its hint's rotation makes it, to a 1e-9 tolerance on the unit normal.
- **The thickness to 9 decimals.** OCCT confuses points closer than 1e-7 mm, and a floor from z 10.0 to 10.6 is 0.5999999999999996 mm apart in floating point. The kernel gives it as 0.6. The core then adds no allowance.

## Verification

`task kernel-test -- build123d|cadquery providers/kernel/tests/kernel/test_wall_skins.py providers/kernel/tests/kernel/test_inspect.py` runs the review's regressions on the real provider and judges its rows with the real check. Those regressions are a 0.65 mm floor beside a 0.7 mm upright wall, a 0.4 mm skin beside a 0.39995 mm wall at 0.125 mm layers, 0.6 and 1.2 mm domes, and a floor beside a dome. The core cases are in `packages/benchhand-core/tests/process/test_fdm.py`, and the schema rules in `tests/test_kernel_contracts.py`. `task contracts-check` is clean.
