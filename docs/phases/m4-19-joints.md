<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.19: the document's joints

Bead bhn-hdcaj.19. Design-v8.7 §22 and §14 (M4.19), owner decision O26. It builds on M4.18's document stage and the `cad-app/document-export` hook (#1257).

## What landed

- **The `Joints` group.** The FreeCAD document's `Assembly` holds one `Assembly::JointGroup` labelled `Joints`. It holds:
  - one joint per joint of the record, labelled `<joint id> <type>` with the record's type, such as `j-003 revolute`;
  - one grounded joint per occurrence that no joint names as its `child`, labelled `<occurrence id> grounded`. The child is the last occurrence of the joint's `child` instance path.
- **A joint** is FreeCAD 1.1's own Assembly joint (`JointObject.Joint`):
  - Its `JointType` is `Revolute` for `revolute`, `Slider` for `prismatic` and `Fixed` for `fixed`.
  - `Reference1` names the joint's `parent` instance and `Reference2` its `child`. A reference's object is the App::Link of the first occurrence of the instance path, FreeCAD's moving part. Its subname names each later occurrence's link, and the Assembly of each subassembly between them that no occurrence places.
  - Both frames are detached, so FreeCAD never recomputes them from geometry. Each puts the joint at its `origin` with +Z along its `axis` in world coordinates. FreeCAD holds each frame in the frame of its reference's object, as `Placement1` and `Placement2`.
  - A revolute joint's `AngleMin` and `AngleMax` are its `range` less its `nominal`, and both are enabled. A prismatic joint's `LengthMin` and `LengthMax` are the same. A fixed joint enables no limit. The scene is built at the nominal pose, so the limits are taken from it.
- **No solve.** The export job never recomputes the document, so FreeCAD's solver never runs and each link stays at M4.18's pose. A recompute of the Assembly would run MbD, which was checked by hand.
- **The readback** reports, for a joint:
  - its `JointType`;
  - `Reference1` and `Reference2`: the Labels of the reference's object and of each object its subname names;
  - `Frame1` and `Frame2`: each frame in world coordinates, as FreeCAD's Assembly composes it (`UtilsAssembly.getJcsGlobalPlc`);
  - the eight limit properties.

  A grounded joint reports its `ObjectToGround`'s Label. An object's parent is now the innermost object whose `Group` holds it. An Assembly also lists the joints of the plain group in it, which made the parent read as `Assembly`.
- **The hook's checks** (`document_joints.joints_problem`, run by `scene_problem` before any job): it refuses two joints of one id, an axis of no length, or an instance path that the scene doesn't hold. Each gives `unknown`.
- **The core's expected tree** (`benchhand_core.freecad.document_joints`, called by `expected_document_tree`) builds the same objects from the scene. `tree_differences` compares `Frame1` and `Frame2` with `frames_agree`: the origins within 1e-9 mm and the +Z axes within 1e-9 rad. The turn about +Z is free, and each block must be a proper rotation. A joint the scene can't place is `DocumentTreeError`, which the build reports as `build.document_refused`. The object count includes the group, the joints and the grounded joints.
- **Contract**: `provider/protocol` 2.15.0 adds the joint properties to `CadAppDocumentProperties`: `JointType`, `Reference1`, `Reference2`, `Frame1`, `Frame2`, the four `Enable…` flags, `AngleMin`, `AngleMax`, `LengthMin`, `LengthMax` and `ObjectToGround`. Each is optional, so the change is additive. The lead may renumber it against #1261 and #1256.

## Tests

- `packages/benchhand-core/tests/freecad/test_freecad_document_joints.py`: the expected tree of `lamp-fdm`, of a copy with `j-003` off its nominal, and of `slider-sweep`, each derived through `document_input`. It covers the group's contents, `j-003`, the fixed joints, the grounded set, and that no link's placement moves. It also covers references through placed and unplaced subassemblies, the refusals, and `frames_agree` at 0.9e-9 and 1.2e-9 mm and at 0.9e-9 and 1.4e-9 rad.
- `providers/freecad/tests/test_document_scene.py`: the hook's joint refusals and a joint into a placed subassembly through an unplaced one.
- `providers/freecad/tests/test_document_export_freecad.py` (`-m wheel`, FreeCAD 1.1.4): the shipped provider exports four jointed scenes, and each reads back as the core's expected tree:
  - `lamp-fdm` and its copy off its nominal, from their fixtures;
  - `slider-sweep`;
  - M4.18a's nested scene with three joints into placed and turned subassemblies.

  An independent `freecadcmd` reads each joint's own `Placement1` and `Placement2`. Composed with the kernel's world placement of each reference's instance (M3.3a's `build_scene`), each puts the joint at its origin about its axis within 1e-9 mm and 1e-9 rad. Each link is at its `at` and `rot`, and each solid at the kernel's world placement.

## Verified against a copy of a real record

`test_document_export_freecad.py` derives each scene with the build's `document_input` from `tests/fixtures/lamp-fdm`, from a copy of it with `j-003`'s `nominal = 10`, and from `tests/fixtures/slider-sweep`. Each part's STEP is a 10 mm cube. The shipped `freecad` provider wrote each document in FreeCAD 1.1.4, its environment built from the workspace's wheels.

On `lamp-fdm`, `Joints` held `j-003 revolute`, `j-007 fixed`, `j-008 fixed`, `j-009 fixed`, `base grounded` and `upper-link grounded`, and nothing else. `j-003` read back `Revolute`, with `Reference1` `upper-link` (LMP-0003) and `Reference2` `head` (LMP-0004). Its `AngleMin` −45 and `AngleMax` 45 were enabled, and both frames sat at [360, 0, 40] with +Z along [0, 1, 0]. The copy off its nominal read −55 and 35. The slider read `Slider` with `LengthMin` −20 and `LengthMax` 30. Every tree equalled the core's expected tree.

`tests/test_acceptance_document.py`, which builds `lamp-fdm` from installed wheels with the real kernel, wasn't run on this host. The owner's lane rules keep it for the qualification workflow (`freecad-qualification.yml`). Its expected tree is the core's, so it now covers the joints too.

## Known gaps

- **`j-002`, the elbow**, joins LMP-0002 to LMP-0003. `lamp-fdm` doesn't include LMP-0002 (M1.5), so `j-002` isn't asserted.
- **A grounded joint inside a placed subassembly** grounds that occurrence's link in the subassembly's definition, which every instance of the subassembly shares. FreeCAD's `ObjectToGround` takes an object, not an instance path.
- **Labels.** A subassembly whose title makes its Label `<id> grounded` or `<id> <type>`, the Label of a grounded joint or a joint, can't be written. FreeCAD would rename it, so the hook is `unknown` and the core's tree has a Label twice: both refuse.
- **Visibility.** The `Joints` group and its joints are shown, as FreeCAD makes them. The hidden-by-default rules of the groups are M4.20's.
- **Solver.** Nothing checks that FreeCAD's solver accepts the document, only that it never ran. A recompute solves it, as one did by hand in `freecadcmd`.
