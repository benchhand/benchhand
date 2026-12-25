<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.22: `mount` in a build

Bead bhn-hdcaj.22. Design-v8.7 §2 (Assembly operations, O28) and §14 (M4.22). M4.22a (`docs/phases/m4-22a-mount-distance.md`) landed the contract, the kernel's `mount_distance` and the judgement; this part wires them into a build.

## Already on main

- `mount` in `contracts/project/assembly.tsp`, `joint.mount_not_fixed` and `joint.mount_point_missing` at save (`project/checks/schema.py`; `project/checks/test_save_checks.py::test_a_mount_on_a_revolute_joint_is_joint_mount_not_fixed`).
- `kernel/inspect` `mount_distance`, `checks/mount.py` and its codes (M4.22a).
- The bump row: a changed `mount` is a patch (`project/suggest.py`, the `joint-mount` golden in `test_suggest.py`).

## What landed

- **The expected pair** (`checks/expected.py`). `mount` is expanded on the id of each fixed joint that declares a mount point. A joint without one has no pair and so no result. A mount on another joint type is the save check's finding and gets no pair either. A flow list that names `mount` for a record with no mount still stands once on `project`, as `joint_sweep` does.
- **The dispatch** (`kernel/build_job.py`, `kernel/mount_stage.py`). When the expected set has a `mount` pair to run, a build whose assembly was built sends one `kernel/inspect` `mount_distance` request in its own new folder `mount/`, over the scene the assembly was built from and the verified geometry of each part it places, reused or built. It goes to the provider of the kernel that assembled the scene (both kernels serve the operation), so a project with no `build123d` environment needs none for its mounts. The reply is read by `mount_results`. The sweep's reply handling was lifted into `sweep_stage.inspection_of`, which both stages use.
- **`mount.unmeasured`** also covers a build that couldn't ask: no built assembly (a build of some parts), a cancel first, a request past its contract, a refused or unusable reply. Each mount is `unknown` with the reason in its message and, for a failed call, the provider's code in its `report`.
- **The report line** (`contracts/report/report.tsp`, 0.3.0). `report/report.json` holds `mounts`: the matched `mount` result of each fixed joint that declares one, in the record's joint order. The result's `message` is the line.

## Acceptance

| Acceptance | Test |
|---|---|
| `mount` passes on `j-007` at the bushing's seat | `kernel/test_build_mount.py::test_a_mount_on_the_bushing_s_seat_passes`; through the real provider host, `api/test_build_tools.py::test_a_mount_the_lamp_declares_is_measured_through_the_real_provider_host` |
| 0.1 mm off the seat fails with `mount.off_contact`, naming LMP-0001 | `test_build_mount.py::test_a_mount_moved_0_1_mm_off_the_seat_fails_naming_the_base` |
| A revolute joint with `mount` gives `joint.mount_not_fixed` at save | `project/checks/test_save_checks.py::test_a_mount_on_a_revolute_joint_is_joint_mount_not_fixed` (M2.7); no mount pair: `checks/test_expected.py::test_a_mount_on_a_revolute_joint_is_the_save_check_s_and_gets_no_pair_of_its_own` |
| A joint without `mount` gets no `mount` result | `test_build_mount.py::test_only_a_joint_that_declares_a_mount_gets_a_mount_result` |
| A changed `mount` is a patch, every part reused | `kernel/test_build_reuse.py::test_a_changed_mount_is_a_patch_measured_again_with_every_part_reused` |
| Two runs give identical results | `test_build_mount.py::test_two_builds_of_one_version_give_identical_mount_results` |

## Known gaps

- **Not run on the real lamp.** The build tests use the in-process stand-in kernel and the fixture provider, whose distances are what the test says. The lamp's base imports `cadmodel`, which no kernel environment here holds, and the one real-tool lamp build (`tests/test_release_providers.py`, a `wheel` test) takes 25 minutes or more. The kernel's own distances are proved in `providers/kernel/tests/kernel/test_mount_distance.py` (M4.22a), the judgement in `checks/test_mount.py`. A wheel case for `j-007` is not added.
- **`lamp-fdm`'s flow doesn't list `mount`.** A joint that declares a mount is expected anyway and reads `check.excluded` until the list names it.
- The design's bore, shank and contact-patch checks of the prototype's #341 are not ported (M4.22a).
