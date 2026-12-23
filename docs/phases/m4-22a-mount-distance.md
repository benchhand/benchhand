<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.22a: mount distance inspect and check

Bead bhn-hdcaj.28, split from M4.22 (bhn-hdcaj.22). Design-v8.7 §2 (Assembly operations, O28) and §14 (M4.22). This is the standalone part. M4.22 keeps `mount` in a build's expected set and the reuse of parts after a mount change.

## What landed

- **The contract** (`contracts/provider/protocol/kernel/inspect.tsp`, protocol 2.3.0): the `mount_distance` operation of `kernel/inspect`. `KernelMountDistanceInput` carries the geometry, the scene's placed occurrences and the mounts to measure (`KernelMountPoint`: the joint, the instance paths of its two sides and the point in the parent's frame). `KernelMountDistanceOutput` has one `KernelMountMeasure` for each mount, in the request's order: the point in the world frame and a `KernelMountSide` for the parent and the child, with its occurrence, part number and `distance_mm`. `mount` itself was already in `contracts/project/assembly.tsp`.
- **`benchhand_kernel.mount`** and one entry in `inspection.OPERATIONS`: the kernel measures in the parent's frame: the parent's shape unplaced, the child's placed relative to the parent, so no placement is rounded into the point and a common translation changes nothing. The world point is for the reply only. Each side's distance is `measure.boundary_distance`, the exact distance to the nearest face of the side's solids. A loose face or an open shell's face is no boundary of a solid and is never measured to, and a side with no solid is refused. A point inside a solid reads as its distance to the nearest face and never as 0. Both kernels serve it, because it needs OCCT only. A request it can't answer (an unknown occurrence, one occurrence as both sides, a joint or occurrence named twice, a placement that isn't a rotation and a translation, a point or a translation that isn't finite or lies beyond 1e6 mm, a side with no solid, a part without geometry) is refused with `kernel.query_invalid`, never answered in part.
- **`benchhand_core.checks.mount`**: `mounts_of` reads the fixed joints that declare a point, `mount_input` builds the kernel's request, and `mount_results` judges the reply. The result is `pass` when both distances are within 0.01 mm (inclusive, as the design's "within" has it) and `fail` with `mount.off_contact`, naming each part it misses. A mount with no row in the reply, two rows for one joint, a row for another occurrence or part, a world point other than the mount point through the parent's placement, or a distance that isn't finite is `unknown` with the new code `mount.unmeasured`. It establishes no quantity, so `measured` is absent.
- **The report line** is the result's `message`, which `CheckResult` defines as what the report shows, and its `report` holds the point, the tolerance, both distances and the parts missed.
- **The bump row** (a changed `mount` is a patch) was already on main: `project/suggest.py` reads `mount` among a joint's patch fields, and `test_suggest.py` has the `joint-mount` golden. Nothing changed there.

## Departures and known gaps

- **No report section.** `report.json` has sections for the BOM, the furnished parts and the analyses, and no list of check results. A `mount` section needs `mount` in the expected set, which M4.22 builds, so the line stays the result's message until then.
- **The lamp isn't the test scene.** The lamp's base (LMP-0001) imports `cadmodel`, which no kernel environment holds, so the kernel suite uses a block with a bore and a sleeve in it, with the same shape of seat. M4.22's gate runs on `lamp-fdm`'s `j-007`. The core tests use `lamp-fdm`'s scene and joint ids.
- **Not wired to a build.** Nothing calls `mount_input` or `mount_results` yet. A mount whose side isn't an instance of the scene is left out of the request and reads `unknown`.

## Verification

`task kernel-test -- cadquery|build123d providers/kernel/tests/kernel/test_mount_distance.py`: 22 passed in each kernel, through the real provider, one case through the real host (`start_provider`, `call_hook`). `packages/benchhand-core/tests/checks/test_mount.py` holds the judgement on literal replies.

| Case | Result |
|---|---|
| point on the sleeve's outer wall, the seat | parent 0, child 0 |
| the point 0.1 mm outward | parent 0.1, child 0.1 |
| the sleeve's outer wall 1 mm above the block | parent 1.0, child 0 |
| a point inside the block | 2.0 to the bore wall, never 0 |
| both parts moved by (100, 20, 5) | the world point (104, 20, 11), distances 0 |
