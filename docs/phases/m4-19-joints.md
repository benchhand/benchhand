<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.19: the document's joints

Bead bhn-hdcaj.19. Design-v8.7 §22 and §14 (M4.19), owner decision O26. It builds on M4.18's document stage and the `cad-app/document-export` hook (#1257).

## What landed

- **The `Joints` group.** The FreeCAD document's `Assembly` holds one `Assembly::JointGroup` labelled `Joints`. It holds:
  - one joint per joint of the record, labelled `<joint id> <type>` with the record's type, such as `j-003 revolute`;
  - one grounded joint per occurrence that no joint names as its `child`, labelled `Grounded <occurrence id>`, as §22 has it.
- **A joint** is FreeCAD 1.1's own Assembly joint (`JointObject.Joint`):
  - Its `JointType` is `Revolute` for `revolute`, `Slider` for `prismatic` and `Fixed` for `fixed`.
  - `Reference1` names the joint's `parent` instance and `Reference2` its `child`. A reference's object is the App::Link of the first occurrence of the instance path, FreeCAD's moving part (`UtilsAssembly.getMovingPart`). Its subname names each later occurrence's link, and the Assembly of each subassembly between them that no occurrence places.
  - The record gives `origin` and `axis` in the frame of the `parent` instance. Both frames are that joint frame composed with the parent instance's world placement at nominal, so they coincide there, and FreeCAD's zero is `nominal` (§22). FreeCAD holds each frame in the frame of its reference's object, as `Placement1` and `Placement2`.
  - The joint isn't suppressed, and both frames are detached, so FreeCAD never recomputes them from geometry.
  - A revolute joint's `AngleMin` and `AngleMax` are its `range` less its `nominal`, and both are enabled. A prismatic joint's `LengthMin` and `LengthMax` are the same. A fixed joint enables no limit. The scene is built at the nominal pose, so the limits are taken from it.
- **No solve.** The export job never recomputes the document, so FreeCAD's solver never runs and each link stays at M4.18's pose. A recompute of the Assembly would run MbD, which was checked by hand.
- **The readback** reports, for a joint:
  - its `JointType`;
  - `Reference1` and `Reference2`: the Labels of the reference's object and of each object its subname names;
  - `Frame1` and `Frame2`: each frame in world coordinates, as FreeCAD's Assembly composes it (`UtilsAssembly.getJcsGlobalPlc`);
  - `Suppressed`, `Detach1` and `Detach2`;
  - the eight limit properties.

  A grounded joint reports its `ObjectToGround`'s Label. An object's parent is now the innermost object whose `Group` holds it. An Assembly also lists the joints of the plain group in it, which made the parent read as `Assembly`.
- **What FreeCAD can hold.** FreeCAD 1.1.4 moves and grounds a reference's first object whole, and a placed subassembly is one rigid part of it. So a joint is refused when:
  - its two ends are in the same first occurrence, as 8be01da4's `arm/plate` to `arm/rail` slider was. FreeCAD would join `arm` to itself;
  - its `child` is inside a placed subassembly, such as `arm/elbow/pin`. FreeCAD would move the whole of `arm`, which the record grounds. With the subassembly placed twice, `arm2/pin` would keep no grounding of its own.

  Each `child` is therefore a single-instance occurrence, and every instance of every other occurrence is grounded alike, by its one grounded joint.
- **The hook's checks** (`document_joints.joints_problem`, run by `scene_problem` before any job), in three passes over the joints:
  - two joints of one id, an axis of no length, or an instance path that the scene doesn't hold;
  - then two ends in one moving part;
  - then a `child` inside a placed subassembly.

  `scene_problem` then refuses joints whose references alone would read back past the runner's 16 MiB of a job's result. Each gives `unknown`.
- **The core's expected tree** (`benchhand_core.freecad.document_joints`, called by `expected_document_tree`) builds the same objects from the scene, and refuses the same joints. `tree_differences` compares `Frame1` and `Frame2` with `frames_agree`: the origins within 1e-9 mm and the +Z axes within 1e-9 rad, the turn of each frame about +Z free. It also compares the turn of `Frame2` about `Frame1` with `frame_turns_agree`, within 1e-9 rad, because FreeCAD measures a revolute joint's angle between the frames' X axes. Each block must be a proper rotation. A joint the scene can't place, or that FreeCAD can't hold, is `DocumentTreeError`, which the build reports as `build.document_refused`. The object count includes the group, the joints and the grounded joints.
- **Contract**: `provider/protocol` 2.16.0, the minor after main's 2.15.0 (#1261), adds the joint properties to `CadAppDocumentProperties`: `JointType`, `Reference1`, `Reference2`, `Frame1`, `Frame2`, `Suppressed`, `Detach1`, `Detach2`, the four `Enable…` flags, `AngleMin`, `AngleMax`, `LengthMin`, `LengthMax` and `ObjectToGround`. Each is optional, so the change is additive. The lead may renumber it at landing.

## Tests

- `packages/benchhand-core/tests/freecad/test_freecad_document_joints.py`: the expected tree of `lamp-fdm`, of a copy with `j-003` off its nominal, and of `slider-sweep`, each derived through `document_input`. It covers the group's contents, `j-003`, the fixed joints, the grounded set, and that no link's placement moves. It also covers:
  - references through placed and unplaced subassemblies, and the refusals;
  - `frames_agree` at 0.9e-9 and 1.2e-9 mm and at 0.9e-9 and 1.4e-9 rad, and `frame_turns_agree` at 0.9e-9 and 1.4e-9 rad;
  - a copy of `lamp-fdm` whose `upper-link` is at [10, 20, 30] turned +90° about +Z. Both `j-003` frames are at [10, 380, 70] about [-1, 0, 0], and a readback at the raw [360, 0, 40] about [0, 1, 0] differs;
  - `Frame2` alone turned 30° about its +Z, which differs. Both frames turned together don't;
  - a suppressed joint, an attached frame, or a readback that leaves either flag out: each differs;
  - a joint that moves one instance of a subassembly placed twice, which has no tree.
- `packages/benchhand-core/tests/kernel/test_build_document.py`: the build fails with `build.document_mismatch` and no receipt for the moved parent's raw frames, for `Frame2` alone turned 30°, for a suppressed joint and for an attached frame, each with matching digests. The moved parent's faithful frames and both frames turned together pass.
- `providers/freecad/tests/test_document_scene.py`: the hook's joint refusals, a joint from a placed subassembly through an unplaced one, and the reference bound: 100 joints from a path through 99 Assemblies of 205-character Labels pass, and 1,000 are refused.
- `providers/freecad/tests/test_document_export_freecad.py` (`-m wheel`, FreeCAD 1.1.4): the shipped provider exports four jointed scenes, and each reads back as the core's expected tree:
  - `lamp-fdm`, its copy off its nominal and its copy with `upper-link` moved and turned, from their fixtures;
  - `slider-sweep`;
  - M4.18a's nested scene with three joints from placed and turned subassemblies to occurrences at the top.

  An independent `freecadcmd` reads each joint's own `Placement1` and `Placement2`. Composed with the kernel's world placement of each reference's instance (M3.3a's `build_scene`), each puts the joint at its origin about its axis in its parent's frame, within 1e-9 mm and 1e-9 rad, and the two frames coincide. Each link is at its `at` and `rot`, and each solid at the kernel's world placement.

  The same file covers the review's other cases under FreeCAD:
  - The moved parent's frames read back at [10, 380, 70] about [-1, 0, 0]. The core's document stage credits the published bytes, and refuses them with the raw frames.
  - A real `lamp-fdm` FCStd saved and reopened with `j-003` suppressed, or with its second frame attached at the Placement2 it had, keeps every other field. The document stage refuses both with `build.document_mismatch`, though the digests match.
  - The shipped provider answers 8be01da4's nested scene `unknown`, naming `j-002`, with no artifact and no FCStd. It refuses a joint that moves `arm/elbow/pin` of a subassembly placed twice the same way.

## Verified against a copy of a real record

`test_document_export_freecad.py` derives each scene with the build's `document_input` from `tests/fixtures/lamp-fdm`, from a copy of it with `j-003`'s `nominal = 10`, and from `tests/fixtures/slider-sweep`. Each part's STEP is a 10 mm cube. The shipped `freecad` provider wrote each document in FreeCAD 1.1.4, its environment built from the workspace's wheels.

On `lamp-fdm`, `Joints` held `j-003 revolute`, `j-007 fixed`, `j-008 fixed`, `j-009 fixed`, `Grounded base` and `Grounded upper-link`, and nothing else. `j-003` read back `Revolute`, with `Reference1` `upper-link` (LMP-0003) and `Reference2` `head` (LMP-0004). Its `AngleMin` −45 and `AngleMax` 45 were enabled, and both frames sat at [360, 0, 40] with +Z along [0, 1, 0]. The copy off its nominal read −55 and 35, and the copy with `upper-link` moved read both frames at [10, 380, 70] about [-1, 0, 0]. The slider read `Slider` with `LengthMin` −20 and `LengthMax` 30, and its frames at [10, -20, 5], the rail's `at`. Every tree equalled the core's expected tree.

`tests/test_acceptance_document.py`, which builds `lamp-fdm` from installed wheels with the real kernel, wasn't run on this host. The owner's lane rules keep it for the qualification workflow (`freecad-qualification.yml`). Its expected tree is the core's, so it now covers the joints too.

## Known gaps

- **`j-002`, the elbow**, joins LMP-0002 to LMP-0003. `lamp-fdm` doesn't include LMP-0002 (M1.5), so `j-002` isn't asserted.
- **Joints inside a subassembly.** §22 puts a subassembly's joints in the one `Joints` group. FreeCAD can't hold a joint whose ends share a placed subassembly, or whose `child` is inside one, without a flexible `Assembly::AssemblyLink`, which the document doesn't use. Such a scene gets no document, and the build says why (`build.document_refused`). Exporting them is a rule FreeCAD can't meet as §22 builds the document, so it goes back to the owner.
- **A grounded joint inside a placed subassembly** grounds that occurrence's link in the subassembly's definition, which every instance of the subassembly shares. FreeCAD's `ObjectToGround` takes an object, not an instance path. Since no `child` is inside a placed subassembly, every instance is grounded alike.
- **Labels.** A subassembly whose title makes its Label `<id> <type>`, the Label of a joint, can't be written. FreeCAD would rename it, so the hook is `unknown` and the core's tree has a Label twice: both refuse. A grounded joint's `Grounded <id>` starts with a capital, which no entity id, part number or fixed Label of the document shares.
- **The reference bound** is the hook's alone. The core sends such a scene, and the build fails with the hook's `unknown`, before any FreeCAD job runs.
- **Visibility.** The `Joints` group and its joints are shown, as FreeCAD makes them. The hidden-by-default rules of the groups are M4.20's.
- **Solver.** Nothing checks that FreeCAD's solver accepts the document, only that it never ran. A recompute solves it, as one did by hand in `freecadcmd`.
