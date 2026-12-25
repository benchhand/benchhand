<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.5b: supports off protected faces

Bead bhn-bn3w.9.16 (design-v8.8 §14, M6.5). It rewrites bhn-mntz.2; the lead closes or moves that bead.

## What landed

- **Kernel** (`contracts/provider/protocol/kernel/inspect.tsp`, protocol 2.20.0): a new `kernel/inspect` operation, `support_map`, served by `benchhand_kernel.supports` in both kernels.
  - **The request** names the parts' geometry, a `features.json` that holds each part's entry, the `protect` feature ids, 1 to 16 `orientations` (`as-modelled` or a rotation) and `overhang_max_deg`.
  - **Features.** Each `protect` id is resolved to the faces of the part's STEP that hold its witness points, each witness on exactly one face whose outward normal there is the witness's. A feature that doesn't resolve is `unresolved` with the reason. `draw_sheet` and `support_map` now share one features reader, `inspection.read_features`.
  - **One map per orientation.** The part is turned about the origin and rests on the bed, the lowest point of its valid closed solids.
    - `overhangs` lists the faces that need support, with their areas. A planar face needs support when its outward normal points down past the threshold and it isn't on the bed. A cylinder or cone about a vertical axis is decided exactly. Any other curved face needs support only where a sample shows it.
    - `landings` lists where rays cast along -z from the overhangs' sample points first enter the material, with the overhangs they came from.
    - `unclassified` lists what the kernel can't decide, with the reason. `curved` is a curved face no sample or exact rule decides. `boundary` is a face a ray met on its edge or from inside. `shadowed` is a protected face that the exact projection of an overhang or an undecided face covers, where no ray was seen to land.
    - The contract states the rule a consumer relies on: a resolved protected face in none of the three lists is exactly clean.
    - A part with no valid closed solid, or more than 2,000 faces, is `unmapped`.
- **Calibration** (`contracts/process/fdm.tsp`, 0.4.0): `FdmCalibration.overhang_max_deg`, over 0 and under 90. `FdmHints.protect` is now read by a check.
- **`fdm.protect_supports`** (`benchhand_core.process.fdm.supports`):
  - **Request.** A part with `protect` asks for its map in a second round, once the machine is resolved. The hinted orientation comes first, then as modelled and each quarter turn about x, y and z. The threshold is the calibrated `overhang_max_deg`, else 45 with basis `generic`.
  - **Fail.** A protected face that needs support fails, naming the feature and its face. One that supports land on fails, naming the feature, its face and the overhang faces.
  - **Unknown.** A protected face the kernel can't decide is `unknown` with `support.unclassified`, and so is an unmapped part. A feature that resolves to no face is `unknown` with `support.feature_unknown`. A reply whose maps aren't the orientations asked, in order, is `unknown` with `measurement.missing`.
  - **Pass.** The check passes only when every protected face is clean.
  - **Next action.** A result that isn't a pass carries, in its report's `next_action`, the quarter turns that fit the build volume exactly and keep every protected face clean, least support area first. Its message names the first of them.
  - **No write.** Nothing writes `orientation`: the agent or the user does.
  - **Not applicable.** A part with no `protect` is `not_applicable` with `protect.none`, declared before dispatch, and is never mapped.
- **Build** (`kernel/process_stage.py`, `kernel/build_job.py`): a `support_map` request is sent with the part's `features.json` where its kernel wrote it, with the sha256 the build verified. Without one it is `build.process_unrun`, so the check reads unknown.

## Departures and known gaps

- **The next action is in the check result.** It is `report.next_action` of the `fdm.protect_supports` result, beside a message that names the first turn. The build tool's envelope `next_actions` aren't fed from check results, and wiring them is outside this bead.
- **Quarter turns are single-axis.** The offered turns are the ten rotations a `[hints.fdm]` orientation can name about one coordinate axis. A turn that needs two axes, such as lying on a side and then spinning, isn't offered.
- **The support area orders, it doesn't measure.** `support_area_mm2` sums whole overhang faces, including a curved face only part of which needs support.
- **Unknown over credit.** A curved protected face such as a dome on top reads `unknown` (`curved`), as no exact rule clears it. A protected face under an overhang whose supports material between would stop reads `unknown` (`shadowed`), never `pass`.
- **A manufacturing STEP.** The witnesses in `features.json` are of the part's installed STEP. A part built in a distinct manufactured state is mapped on its manufacturing STEP, so a witness that doesn't lie on it reads `support.feature_unknown`.
- **Not run on a real record.** The provider cases run on STEPs the tests build, and the build case runs on the lamp fixture with a fake kernel. No `model.build` of a real project with `protect` ran with the real kernel.

## Verification

`task kernel-test -- build123d|cadquery providers/kernel/tests/kernel/test_support_map.py` drives the real provider over the protocol and judges its row with the real check, one case per acceptance sentence:

- a blind bore turned 180° about x fails naming `seat_bore`, and the next action lists `as-modelled` first;
- in that orientation it passes;
- a deck under a roof fails, naming the deck's face and the roof's underside;
- a protected dome is `unknown` with `support.unclassified`;
- a rib between the roof's rays is `shadowed`;
- a witness on no face is `support.feature_unknown`.

`World.inspect` checks that no request changed the record. The core rules are in `packages/benchhand-core/tests/process/test_fdm.py`: no `protect`, the request and the calibrated basis, replies that don't answer, the turns offered, and no write of `orientation`. The build's features document is in `packages/benchhand-core/tests/kernel/test_build_process.py`. Each new test fails on origin/main.
