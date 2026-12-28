<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.6a: print-bed layouts in the release

Bead bhn-bn3w.9.18. Design-v8.8 §14 M6.6a. It rewrites bhn-b4an.1, the lead's hand-made print plate of IR-227. A build lays its FDM parts out on the machine's bed, as `print/plates/<machine>-<n>.3mf` and `.step`, reads each plate back, and carries the plates into the release.

## What landed

- **Contract: provider/protocol 2.29.0.** `KernelExportInput` gets an optional `plates` list. Each `KernelExportPlate` has a name, `<machine>-<n>`, the bed's X and Y, the material, and up to 64 `KernelPlateItem`s. Each item names the part's published `print/<PN>.3mf` with its sha256, and `at_mm`, where the low corner of the part's turned bounding box goes. `KernelExportOutput` gets `plates`: each plate's two files and its `KernelPlateReadback`, with the fields `plate.read`, `plate.items`, `plate.transform`, `plate.triangles`, `plate.bed`, `plate.placement`, `plate.overlap` and `plate.step`. A failure names its part when it is one item's. `formats` and `outputs` may be empty, for a request of plates alone.
- **Provider** (`benchhand_kernel.plates`, `benchhand_kernel.plate_readback`). The plate's 3MF holds each item's own 3MF object, as modelled, and one build item each, in order. Each transform is the part's rotation at six decimals, then the shift that sets the turned mesh's low corner at `at_mm` and its lowest point on Z 0. The STEP is one product named for the plate: a compound of each part's shape, turned and moved the same way. Both are written by the deterministic writers that already exist (`threemf.dumps_plate`, `step.write_step`). lib3mf reads the plate and each item's own 3MF back and holds each item against its part's 3MF, under the item's transform, and inside the bed. The kernel reads the STEP back, checking one shape, every item's solids, and bounds within the bed. Without lib3mf the readback is `unknown` with `readback.oracle_missing`.
- **Layout** (`benchhand_core.process.fdm.plates.layout`). Parts are grouped by material, and each group starts its own plate. Within a group, parts go in part-number order along X from the 5 mm margin, 5 mm apart, in rows along Y. A part that doesn't fit the plate starts the next plate, and so does the 65th part. Each part takes the extent its `[hints.fdm]` orientation gives (`oriented_extent`), which is exact for quarter turns and an upper bound otherwise, so parts never meet. A part larger than the bed less its margins, or taller than the machine, is on no plate, and `fdm.fits_build_volume` judges it. Plates are numbered from 1 for the version's FDM machine, whose id comes from its snapshot (`resolved_snapshots`).
- **Build stage** (`benchhand_core.kernel.plate_stage`, through `BuildCall.plates`, which `model.build` sets). The stage runs in a build of every part, after the process plugins, over each made FDM part, built or reused:
  1. One `kernel/inspect` `inspect` request on kernel-build123d gives the bounds of the geometry each part is printed from.
  2. The layout is made, and both roles of each plate are planned before the plates are asked for.
  3. One `kernel/export` of the plates alone follows, each item naming its part's `print/<PN>.3mf` in the job directory, read with no link followed.

  A reply counts only when it names build123d, passes, validates, and lists exactly the plates asked, with both verified files at their destinations. Each plate is then published create-only. The final measurement counts a plate role only as the bytes this build published, and the receipt names kernel-build123d as the producer.
- **Readback in `fdm.print_readback`** (`on_plate`). A plate failure on a part's item, or on the whole plate, fails that part, naming the field. A pass stays a pass only while the part's plate read back as a pass and both of the plate's roles hold the published bytes. A part on no plate, or on a plate that wasn't read back, keeps no pass. The result's report gains `plate`, with the plate's name and the sha256 of its files.
- **Release.** The plates are receipt rows under `print/`, so `release.prepare` plans them as zip entries and `release.compose` ships them with the receipt's digests. No release code changed.

## Acceptance

Fail-on-old was run with the new and changed tests copied into a worktree of origin/main at d2df6b491.

| Acceptance | Test | On origin/main |
|---|---|---|
| A waived `lamp-fdm` release holds the plates with the build's digests | `packages/benchhand-core/tests/kernel/test_build_plates.py::test_a_waived_lamp_release_holds_the_plates_with_the_build_s_digests` | fails (ImportError: no `plate_stage`) |
| Each plate item's triangles equal its part's 3MF under the item's transform, and lie inside the bed | `providers/kernel/tests/kernel/test_plates.py::test_each_plate_item_is_its_part_s_3mf_under_the_item_s_transform_inside_the_bed_and_reads_back_as_a_pass`, `::test_the_plate_s_step_holds_both_parts_solids_on_the_bed` (real build123d, lib3mf) | fails (ImportError: no `plate_readback`) |
| A plate with an item moved off the bed fails readback, naming it | `providers/kernel/tests/kernel/test_plates.py::test_a_layout_that_puts_a_part_past_the_bed_fails_the_readback_naming_it`, `::test_a_plate_changed_in_one_way_fails_the_readback_by_the_field_it_breaks_naming_the_part[an item moved off the bed]` and its four siblings; in the build, `test_build_plates.py::test_a_plate_with_an_item_off_the_bed_fails_that_part_s_print_readback_naming_it` | fails (ImportError) |
| Two builds give identical plate bytes | `providers/kernel/tests/kernel/test_plates.py::test_one_layout_gives_the_same_plate_bytes_twice` (real kernel); `test_build_plates.py::test_two_builds_ask_for_the_same_plates_and_publish_the_same_bytes_the_second_from_reused_parts` (the same layout from reused parts) | fails (ImportError) |
| Removing a plate before attach gives `output.missing` | `test_build_plates.py::test_a_plate_removed_before_the_measurement_is_output_missing_and_the_build_is_recorded_as_failed`, `::test_a_reply_that_lists_no_plate_keeps_none_and_each_planned_plate_is_output_missing` | fails (ImportError) |
| The layout: margin, gap, order, rows, plates, materials, orientation, 64 items | `packages/benchhand-core/tests/process/test_fdm_plates.py` | fails (no module `plates`) |
| `model.build` lays the lamp's plates out through the real tools | `packages/benchhand-core/tests/api/test_build_tools.py::test_a_saved_version_builds_through_a_job_into_its_receipt_through_the_real_tools` (the receipt lists `print/plates/h2d-1.3mf` and `.step`) | fails (no plate rows) |

## Verified on a real record

A copy of `tests/fixtures/lamp-fdm` was saved with the H2D library entry the tests use and built twice through the real host. The kernels and provider wheels were built from this branch, and the build went through `build_version` with `Plates`. Both builds give `print/plates/h2d-1.3mf` and `.step`, with LMP-0001 and LMP-0004 on one plate. `outputs_present` passes with 17 planned outputs. Both parts' `fdm.print_readback` say the plate reads back as laid out. LMP-0001 passes. LMP-0004 stays `unknown` with `readback.not_compared` from its own print files, as on origin/main. The second build reuses both parts and writes the same bytes: sha256 `e82583d2…` for the 3MF and `3af3d48b…` for the STEP. Without a machine in the library, the same build lays out no plate. It gives `build.plates_unrun`, and neither part's readback passes.

## Departures

- **"Planned before dispatch" means before the plate request.** A plate's roles can't be known before the parts are built, as the record declares no part size. So the stage plans them once it has the parts' bounds, and before it asks for any plate. A plate the build then doesn't publish is `output.missing`. When the layout can't be made at all, for example with no machine or no bounds, no role is planned. Every part's `fdm.print_readback` then keeps no pass, and a `build.plates_unrun` warning says why.
- **One item per part number.** A part the assembly uses more than once is printed once per plate. The release's print files are per part number too.
- **The plate readback lives in `fdm.print_readback`** and adds no expected pair, as the bead calls it M3.20's readback.
- **Plate 3MFs carry no colour.** An item's object holds its part's mesh and name; the material is the plate's metadata.

## Known gaps

- design-v8.8 wasn't on the lane's host. This slice follows the bead's text, and its choices are recorded above.
- lib3mf reads coordinates as 32-bit floats. An item whose model or placed coordinates reach a magnitude where that spacing is past a quarter of the 0.001 mm tolerance (about 4096 mm) is not judged: the plate's readback is `unknown` with `readback.not_compared` and a `plate.read` entry naming the part, never a pass. A real plate never gets near it, as the bed and `fdm.fits_build_volume` cap a part at a few hundred millimetres. The readback has no second parser.
- A plate of 24 or more items on one spot makes more overlap failures than the protocol's 256-row cap, so the provider's reply is refused whole. It fails closed, and the diagnostics aren't yet bounded.
- The wheel test (`tests/test_release_providers.py`) doesn't yet assert the plates of an installed candidate.
