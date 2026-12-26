<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.5b: supports off protected faces

Bead bhn-bn3w.9.16 (design-v8.8 §14, M6.5). It rewrites bhn-mntz.2; the lead closes or moves that bead.

## What landed

- **Kernel** (`contracts/provider/protocol/kernel/inspect.tsp`, protocol 2.21.0): a new `kernel/inspect` operation, `support_map`, served by `benchhand_kernel.supports` in both kernels.
  - **The request** names the parts' geometry, a `features.json` that holds each part's entry, the `protect` feature ids, 1 to 16 `orientations` (`as-modelled` or a rotation) and `overhang_max_deg`.
  - **Features.** Each `protect` id is resolved to the faces of the part's STEP that hold its witness points, each witness on exactly one face whose outward normal there is the witness's. A feature that doesn't resolve is `unresolved` with the reason. `draw_sheet` and `support_map` now share one features reader, `inspection.read_features`.
  - **One map per orientation.** The part is turned about the origin and rests on the bed, the lowest point of its valid closed solids.
    - `overhangs` lists the faces that need support, with their areas. A planar face needs support when its outward normal points down past the threshold and it isn't on the bed. A cylinder or cone about a vertical axis is decided exactly. Any other curved face needs support only where a sample shows it.
    - `landings` lists where rays cast along the print files' -z from the overhangs' sample points first enter the material, with the overhangs they came from. A protected face escapes the projection test only when every normal of it, bounded over the whole face and not read at one sample, points down by more than the print files' precision can tilt it.
    - `unclassified` lists what the kernel can't decide, with the reason. `curved` is a curved face no sample or exact rule decides. `boundary` is a face a ray met on its edge or from inside. `shadowed` is a protected face that the exact projection of an overhang or an undecided face covers by any area, where no ray was seen to land. `ambiguous` is a face whose normal lies within float error of the threshold, or a downward face whose top lies above the bed by no more than that error: no tolerance clears a face. A face that the print files' precision could tilt across the threshold, either way, is `ambiguous` too: the 3MF places each corner within 1e-6 mm plus the 0.001 mm its export check allows against the STL, which can turn a plane's normal by the angle whose sine is twice that over its width, and a cylinder's or cone's by as much over its mean generator. Each triangle of the face's print mesh can turn by as much over its own width, so a sliver makes its face `ambiguous`.
    - **The print files' own mesh.** The map reads the mesh the export writes, `glb.face_meshes`, on the provider that exports it. A cylinder's or cone's triangles are chords that can point another way than any normal of the face, so each is judged too: the face takes a verdict, or escapes the projection test, only when its normals and every triangle agree. A face with no triangle in that mesh, or one the turned part's index doesn't name, is `ambiguous` before any rule, a face on the bed included: missing evidence never clears a face.
    - The contract states the rule a consumer relies on: a resolved protected face in none of the three lists is exactly clean.
    - **The print files' turn.** When the six-decimal matrix the export applies is a rotation, as each quarter turn's is, the map turns the part by it. When it isn't, the map uses the exact rotation and reads each normal, and projects each face, through the linear map from it to the print files' placement. It bands only what that rounding can still move: a vertical cylinder's or cone's normal, and a height, so no face lies on the bed.
    - A part with more than 2,000 faces, no valid closed solid, or a face outside its valid closed solids is `unmapped`. An unmapped part resolves no feature.
- **Calibration** (`contracts/process/fdm.tsp`, 0.5.0): `FdmCalibration.overhang_max_deg`, over 0 and under 90. `FdmHints.protect` is now read by a check.
- **`fdm.protect_supports`** (`benchhand_core.process.fdm.supports`):
  - **Request.** A part with `protect` asks for its map in a second round, once the machine is resolved. The hinted orientation comes first, then as modelled and each quarter turn about x, y and z. The threshold is the calibrated `overhang_max_deg`, else 45 with basis `generic`.
  - **Fail.** A protected face that needs support fails, naming the feature and its face. One that supports land on fails, naming the feature, its face and the overhang faces.
  - **Unknown.** A protected face the kernel can't decide is `unknown` with `support.unclassified`, and so is an unmapped part. A feature that resolves to no face is `unknown` with `support.feature_unknown`. A reply whose maps aren't the orientations asked, in order, is `unknown` with `measurement.missing`.
  - **Pass.** The check passes only when every protected face is clean.
  - **Next action.** A result that isn't a pass carries, in its report's `next_action`, the quarter turns that fit the build volume exactly and keep every protected face clean, least support area first. Its message names the first of them.
  - **No write.** Nothing writes `orientation`: the agent or the user does.
  - **Not applicable.** A part with no `protect` is `not_applicable` with `protect.none`, declared before dispatch, and is never mapped.
- **Build** (`kernel/process_stage.py`, `kernel/build_job.py`): a `support_map` request is sent with the part's `features.json` where its kernel wrote it, with the sha256 the build verified. Without one it is `build.process_unrun`, so the check reads unknown. A part built in a distinct manufactured state gets none, as its features are the installed state's. The request goes to build123d's provider, which exports the print files, whatever kernel built the part. CadQuery's environment pins another OCCT, which may cut a face into other triangles, so its map would bound a mesh the print files don't hold. A `support_map` reply that names another kernel than build123d is `kernel.reply_invalid`, so the check reads unknown.

## Departures and known gaps

- **The next action is in the check result.** It is `report.next_action` of the `fdm.protect_supports` result, beside a message that names the first turn. The build tool's envelope `next_actions` aren't fed from check results, and wiring them is outside this bead.
- **Quarter turns are single-axis.** The offered turns are the ten rotations a `[hints.fdm]` orientation can name about one coordinate axis. A turn that needs two axes, such as lying on a side and then spinning, isn't offered.
- **The support area orders, it doesn't measure.** `support_area_mm2` sums whole overhang faces, including a curved face only part of which needs support.
- **Unknown over credit.** A curved protected face such as a dome on top reads `unknown` (`curved`), as no exact rule clears it. A protected face under an overhang whose supports material between would stop reads `unknown` (`shadowed`), never `pass`.
- **A manufacturing STEP.** The witnesses in `features.json` are of the part's installed STEP, and a face of the manufacturing STEP can hold one by chance. A part built in a distinct manufactured state is never mapped, so its check reads `unknown` until its features name that state.
- **Cost.** The provider meshes each part once per map, and every orientation reuses that mesh. The 2,000-face cap and the GLB's deflection don't bound OCCT's triangle count, memory or meshing time. The host bounds the wait with its hook deadline and stops an unresponsive provider after the cancel grace. The fixtures take a few seconds; that is a measurement, and nothing caps it.
- **Not run on a real record.** The provider cases run on STEPs the tests build, and the build case runs on the lamp fixture with a fake kernel. No `model.build` of a real project with `protect` ran with the real kernel.

## Verification

`task kernel-test -- build123d|cadquery providers/kernel/tests/kernel/test_support_map.py` drives the real provider over the protocol and judges its row with the real check, one case per acceptance sentence:

- a blind bore turned 180° about x fails naming `seat_bore`, and the next action lists `as-modelled` first;
- in that orientation it passes;
- a deck under a roof fails, naming the deck's face and the roof's underside;
- a protected dome is `unknown` with `support.unclassified`;
- a rib between the roof's rays is `shadowed`;
- a witness on no face is `support.feature_unknown`;
- the flipped bore fails at a calibrated 89.999°, and a flat underside 8e-7 mm above the bed is never clear;
- a loose sheet beside a block is unmapped, so `unknown`;
- a 0.0005 by 0.001 mm pad under the roof is `shadowed`, and the turn that leaves it there isn't offered;
- a wall the print files' six-decimal matrix tilts past a calibrated 44.999995° fails;
- the seat bore spun 30° about z, whose matrix the print files round, still passes.
- a wall the exporter's mesh cuts into a sliver 1e-5 mm wide is `ambiguous`, and no turn that keeps it is offered;
- a box's protected underside on the bed, with no triangle of it, or of any face, in the print mesh, is `ambiguous`, and so is one the turned part's index drops;
- a flared cone under a dome whose print mesh holds a triangle facing up is `shadowed`, and one holding a triangle past the limit is `ambiguous`.

`World.inspect` checks that no request changed the record. The core rules are in `packages/benchhand-core/tests/process/test_fdm.py`: no `protect`, the request and the calibrated basis, replies that don't answer, the turns offered, and no write of `orientation`. The build's features document, the map asked of build123d's provider for a part built on CadQuery, a map reply of another kernel crediting nothing, and no map of a part printed in a distinct manufactured state, are in `packages/benchhand-core/tests/kernel/test_build_process.py`. Each new test fails on origin/main.
