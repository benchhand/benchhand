<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.5a: thin horizontal skins judged by layer count

Bead bhn-bn3w.9.15 (design-v8.8 §14, M6.5). It rewrites bhn-fpou; the lead closes or moves that bead.

## What landed

- **Kernel** (`contracts/provider/protocol/kernel/inspect.tsp`, protocol 2.18.0): `wall_thickness` takes an optional `rotation`, the part's hinted orientation, and a sampled part's row gains the optional `skins`. A skin is a `KernelWallSkin`: an `upper_face` that faces up above a `lower_face` that faces down, their regions overlapping in x and y, with the exact distance between their planes in z as `thickness_mm`. `benchhand_kernel.skins` finds them over the valid closed solids of the part turned by the rotation.
  - Only planar faces pair, so a domed or slanted skin is in no pair.
  - A part with more than 400 horizontal planar faces gets no `skins`, and absence lists nothing. At most 1,000 pairs are kept, the thinnest, so a pair that isn't listed is thicker than each that is.
  - The wall sample is still of the part as modelled.
- **Calibration** (`contracts/process/fdm.tsp`, 0.3.0): `FdmCalibration.min_skin_layers`, an integer from 1 to 1000.
- **`fdm.min_feature`**: the plugin's wall request carries the hinted rotation. The thinnest listed skin is judged in whole layers of the hinted `layer_height_mm` against `calibrated.min_skin_layers` with basis `calibrated`, else 3 with basis `generic`. A part with skins but no layer height is `unknown` with `hint.missing`. A sampled wall thinner than the thinnest skin is still judged by the nozzle rule. A part with no listed skin has only the wall rule, so removing `skins` from a reply can never make a pass.

## Departures and known gaps

- **What a skin pass covers.** The wall sample reports only its minimum. When that minimum is the thinnest skin's own thickness, the skin's exact judgment replaces the wall step, which is what lets a 0.6 mm floor pass. A wall between the skin's thickness and two nozzles is then not reported as a warn, and sampling still bounds no region between samples. A skin listing is a fact only about the faces it names.
- **A pair may span a cavity.** The top and bottom of a hollow block pair too, besides each skin of the cavity. The thinnest decides, so the extra pair can only add a thicker, passing one.
- **The 0.6 mm domed sample.** A 0.6 mm sampled wall is under two nozzles (0.8 mm), so a domed skin of that thickness warns by the wall rule. The `unknown` with `wall.sampled` of the acceptance holds for a domed sample of 0.8 mm or more, which is the case tested.
- **Part orientation of a pair.** A pair is only as horizontal as its hint's rotation makes it, to a 1e-9 tolerance on the unit normal.

## Verification

`task kernel-test -- build123d|cadquery providers/kernel/tests/kernel/test_wall_skins.py providers/kernel/tests/kernel/test_inspect.py`, `packages/benchhand-core/tests/process/test_fdm.py` and `tests/test_kernel_contracts.py`. `task contracts-check` is clean.
