<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.3b: joint playback in the viewer

Bead bhn-bn3w.9.10. Design-v8.8 M6.3 (M6.3b, kept by O29 (c)). It follows M6.3a (bhn-bn3w.9.9, PR #1456: the GLB marks and the role filter) and M3.12 (bhn-ni4ib.13: the joint subjects the sweep poses).

The offline viewer gives each revolute or prismatic joint of the scene a slider over its `range`. The slider poses the joint's child, and what rides on it, from the joint frames the scene GLB carries. It is the prototype's kinematic motion in the browser. It is kinematics only: no check reads a pose, and M3.11's sweep remains the check of one.

## What landed

- **The joints reach the kernel** (provider protocol 2.28.0). `ExportTree` gains the optional `joints`, each a `KernelSweepJoint` as the record has it. `build_scene` sends every joint whose parent and child are both occurrences of the scene, a fixed one too, in joint id order (`kernel/scene.py`). A joint that names a subassembly path or nothing is left out, as the sweep poses no such joint either. A tree with no joint sends no `joints`, so its message and its assembly key are what they were.
- **The scene GLB holds a frame of each joint** (`viewer/glb-extras` 0.2.0). The kernel's `assemble` stage writes the scene's joints under a hidden `[Joints]` group, the root's last child (spec 006 FR-041, FR-045). It writes one node for each joint, named with the joint's type and limits, at its `origin` in its parent's placement. The node's mark holds the whole joint: type, parent, child, axis, origin, nominal and range. The product GLB holds none. The stage refuses a joint whose parent or child is no leaf of the scene, or a joint given twice, with `kernel.tree_refused`, before it reads any geometry.
- **The host holds the frames to the scene** (`viewer/marks.py`). Before the page is rendered, the GLB's joint marks must be the scene's joints, one each. Any of these is `build.viewer_refused`: a frame missing or given twice, a frame of a joint the scene doesn't hold, or one holding other values than the record's. The scene the viewer is given (`render_viewer`, `write_viewer`) now holds the joint marks beside the occurrence marks.
- **The pose** (`ui/viewer/src/joints.ts`). It follows the kernel's Pinocchio model (`benchhand_kernel.kinematics`). An occurrence rides on the nearest joint whose child is it or holds it, and a fixed joint's child rides on its parent's carrier. A revolute joint turns its riders about its axis through its origin by its value less `nominal`, in degrees, and a prismatic one slides them along the axis in mm. A joint below another moves with it. A joint table with an end that names no occurrence, a shared child, a loop, an axis of no length or a nominal outside its range poses nothing, and the page says why.
- **The page** (`ui/viewer/src/main.ts`, `page.html`). A "Joints" section lists one slider per moving joint, from `min` to `max`, starting at `nominal`. A value is clamped to the range before the scene is posed. A fixed joint has no slider. `src/marks.ts` reads the occurrence and joint marks from the glTF node definitions, as before.
- **Two harnesses.** `ui/viewer/scripts/pose.mjs` runs the page's own pose code in Node through three.js's GLTFLoader, so the pose is tested where no Chrome runs. `probe.mjs --pose` drags the page's sliders in Chrome.

## Review r1 (PR #1464)

GPT's review found two P0 false-credit paths. Both are fixed:

- **Matching marks, wrong pose.** The host compared marks only, and the page turns a joint about its parent occurrence's world matrix from the GLB. Now the host composes each node's transform from the scene's root, as three.js does: its `matrix`, or else its translation, rotation and scale (`viewer/frames.py`). Each occurrence's world matrix must be the one its placement gives it, and each joint frame's the one its parent's placement gives its `origin`. Both hold within 1e-8, to the kernel's 9-decimal rounding. Each joint frame must be a leaf of the hidden `[Joints]` group. A `SceneMark` now carries its leaf's placement. The test GLBs in `glb_support.py` write each leaf's placement and each frame's matrix, as the kernel does.
- **A nominal outside its range.** `build_scene` refuses a framed joint whose `nominal` lies outside its `range` with `kernel.tree_refused`, as the kernel's sweep refuses it. The page's rig refuses one too, so a GLB that holds one anyway gets no slider, and the page says why.

| The regression | The test | On 137e6f86 |
| --- | --- | --- |
| `fixed`'s rotation set to identity | `tests/viewer/test_viewer.py::test_a_glb_that_places_an_occurrence_or_a_joint_frame_elsewhere_than_the_scene_writes_no_viewer[fixed-unturned]` | fail (no `ViewerError`) |
| The joint frame alone moved 1 mm | `::…[frame-moved]` | fail |
| The scene's root turned, a frame with a child, a frame outside `[Joints]`, a matrix of 15 numbers | `::…[scene-turned]`, `[frame-with-child]`, `[frame-outside-group]`, `[short-matrix]` | fail |
| The control: the same placement as a translation and a quaternion | `::test_a_placement_given_as_translation_and_rotation_is_the_matrix_it_composes` | passes |
| `nominal = 100`, `range = [-45, 90]`, where the scene is built | `tests/kernel/test_scene.py::test_a_joint_with_a_frame_whose_nominal_lies_outside_its_range_gives_no_trees` | fail |
| The same, in the page's code | `tests/viewer/test_viewer.py::test_a_joint_whose_nominal_lies_outside_its_range_poses_nothing` | fail |
| The same, in Chrome | `::test_a_joint_whose_nominal_lies_outside_its_range_has_no_slider_and_the_page_says_why` | not run: no Chrome here |

The review's two P2s, the 64-character joint ID of `ExportTree.joints` and a prismatic Pinocchio case, are left for a later round.

## Acceptance

| Acceptance | Test | On origin/main d6dc9f078 |
| --- | --- | --- |
| On `hinge-sweep`, the plate corner at `nominal` + 30 deg lies where the kernel's Pinocchio pose puts it, within 1e-6 mm in the GLB's units | The page's code: `packages/benchhand-core/tests/viewer/test_viewer.py::test_at_nominal_plus_30_degrees_the_plate_corner_lies_where_the_kernel_s_pinocchio_pose_puts_it`; through the slider in Chrome: `::test_the_slider_at_nominal_plus_30_puts_the_plate_corner_where_the_kernel_s_pinocchio_pose_does`; Pinocchio at the same literal point: `providers/kernel/tests/kernel/test_collision_kinematics.py::test_at_nominal_plus_30_degrees_pinocchio_puts_the_hinge_plate_s_corner_where_the_viewer_s_slider_does` | error (main's `assemble_glb` takes no joints); error, likewise; passes, as a guard: Pinocchio was on main, and the viewer tests hold the same literal |
| A value outside `range` is clamped | `::test_a_value_outside_the_range_is_clamped_to_its_end`; through the slider: `::test_a_slider_set_past_its_range_poses_the_scene_at_the_range_s_end` | error; error |
| The reference's limit cases pass as ports (`reference/skills/cad-viewer/tests/test_viewer.py:758-787`) | `test_values_outside_the_joint_limits_are_rejected` as the clamp tests above; `test_fixed_unknown_and_degenerate_requests` as `::test_a_fixed_joint_moves_nothing_and_neither_does_an_unknown_joint_or_a_value_that_isn_t_a_number`; `test_tracks_move_only_the_parts_beyond_the_joint` as `::test_a_joint_moves_its_child_and_what_is_fixed_to_it_and_nothing_else` | error; error |
| A fixed joint has no slider | `::test_a_fixed_joint_has_no_slider` (lamp-fdm: j-003 alone, not j-007, j-008 or j-009) | error |

Also new, guarding the producer of the frames:

| Behaviour | Test | On origin/main |
| --- | --- | --- |
| The tree carries each joint between two scene occurrences, and no other | `tests/kernel/test_scene.py::test_the_tree_carries_each_joint_between_two_scene_occurrences_and_no_other`, `::test_a_tree_with_no_joint_carries_none` | fail; fail (`ExportTree` has no `joints`) |
| The kernel writes the frames under a hidden `[Joints]` group, at the origin in the parent's placement | `providers/kernel/tests/unit/test_assembly_glb.py::test_the_scene_s_joints_become_frames_at_their_origins_under_a_hidden_joints_group`, `::test_a_joint_whose_parent_is_no_leaf_of_the_tree_is_refused` | fail; fail |
| The stage refuses a joint it can't frame before reading geometry | `::test_the_assemble_stage_refuses_a_joint_it_cant_frame_before_it_reads_any_geometry[child-not-a-leaf]`, `[twice]` | fail (`kernel.assembly_failed`) |
| A GLB whose frames aren't the scene's joints writes no viewer | `tests/viewer/test_viewer.py::test_a_glb_whose_joint_frames_are_not_the_scene_s_joints_writes_no_viewer[missing, other-axis, twice, not-in-the-scene]`, and the kernel's own GLB writes it: `::test_the_kernel_s_scene_glb_with_its_joint_frames_writes_its_viewer` | fail |

The fail-on-old runs copied the new test modules, `glb_support.py`, `probe.mjs` and `pose.mjs` into a scratch worktree of origin/main. The only change there was a stand-in for the `scene_joints` import, which main lacks.

Ports not made: the reference's degenerate case, a motion plan of one step, has no counterpart, since a slider has no steps. `test_section_plane_runs_through_the_elbow_axis` at line 787 is a section view (spec 006 FR-044), not joint playback.

## Verification

Against a copy of `tests/fixtures/hinge-sweep`: the real build123d kernel built its three parts and wrote their GLBs (`glb.write_part_glb`), and `assemble_glb` wrote the scene GLB with its joint frame from the trees and joints `load_scene` gave. `write_viewer` accepted it, and Chrome opened the page with no error, listing one slider, `j-001` from -45 to 90. At 30 deg the corner (15, 40, 0) of the moving plate lay 8.95e-12 m from (95.669873, 87.5, 40) mm. Set to 200 deg, the slider took 90 and the corner lay 8.1e-12 m from where 90 deg puts it. The kernel's assemble suite (`task kernel-test -- cadquery providers/kernel/tests/kernel/test_assemble.py`, 25 passed) and its kinematics suite (`task kernel-test -- build123d providers/kernel/tests/kernel/test_collision_kinematics.py`, 18 passed) ran in their own environments.

## Departures from the design text

- The reference refused a value past a joint's limits. The bead clamps it, so the port asserts the clamped value and pose.
- The joint frames are written into the scene GLB only. The scene STEP file holds none: STEP has no joint marker here, and only the viewer reads the frames.

## Known gaps

- The companion doesn't show the sliders yet. It doesn't use `ui/viewer/src/roles.ts` either (M6.3a's gap).
- The host checks every joint mark against the scene. Since review r1 it also checks each occurrence's world matrix and each frame's placement.
- A kernel provider older than protocol 2.28.0 drops `joints` and writes no frame, so the viewer refuses that GLB when the scene has joints. No feature flag guards it, as none guarded 2.25.0's `role`.
- A joint whose parent or child is a subassembly path gets no frame and no slider, as the sweep reads it `sweep.not_run`.
- Each slider moves one joint. No motion plan or animation is played.
