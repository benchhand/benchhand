<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.20: the document's groups and naming

Bead bhn-hdcaj.20. Design-v8.7 §22 and §14 (M4.20), owner decision O26, C-46. It builds on M4.18's document builder and M4.19's joints (#1272).

## What landed

- **The sourcing groups.** The document's root holds three `App::DocumentObjectGroup`: `Make`, `Buy` and `Existing`. All three are there even when one is empty. Each part's hidden App::Part sits in the group that its `supply` names, and the groups hold nothing else. FreeCAD shows a group by default, and the groups keep that setting.
- **`Construction`.** A hidden group at the root. For each joint it holds one hidden `App::Placement` labelled `<joint id> frame`, at the joint's frame in world coordinates, and nothing else. That frame is the one both of the joint's coordinate systems sit at. `App::Placement` holds no shape and no origin, so the readback reports only its `Visibility` and `Placement`.
- **The Label rule (C-46).** `benchhand_core.freecad.document_groups.label_collision` finds the first Label that two objects of the expected tree share, and names both objects by type and by where each sits. `expected_document_tree` raises `LabelCollisionError`, a `DocumentTreeError`. Ids are lowercase, so an occurrence can't be called `Joints`. A title can still make a Label that another object has: part `LMP-0004` titled `solid` gives the App::Part `LMP-0004 solid`, which is also its one solid's Label. The schema allows that.
- **The build.** `document_stage.expected_tree` turns the collision into `fcstd.label_collision`, a warning: no `cad-app/document-export` request is sent, the document's role `cad/<project>.FCStd` is `output.missing`, and the build goes on to its receipt. The code is registered in `codes/freecad.py`.
- **The provider.** The export job makes the four groups after the parts, puts each App::Part in its group, and adds each joint's frame to `Construction` from the same placement it gives the joint. The readback reports the `Placement` of an `App::Placement`. The provider's own rule still refuses a Label that FreeCAD changed: under FreeCAD 1.1.4, the scene with `LMP-0004` titled `solid` gives `LMP-0004 solid001`, and the job is `unknown`.
- **The comparison.** `tree_differences` compares a construction frame's `Placement` with `frames_agree`: origin and +Z each within 1e-9, with the turn about +Z free, as for a joint's frames.
- **The contract.** The descriptions of `CadAppDocumentProperties` and its `Placement` name the construction frame and the groups. This is a description change only, made in place at the unreleased 2.17.0 (`contracts_gen bump` passes), so the provider protocol stays at 2.17.0.

## Tests

`packages/benchhand-core/tests/freecad/test_freecad_document_groups.py`, on the scenes of `lamp-fdm` and `lamp-cnc-link` as `document_input` derives them:

- `Make` holds LMP-0001 and LMP-0004, `Buy` holds LMP-0008, LMP-0009 and LMP-0010, and `Existing` holds LMP-0003;
- each App::Part is in exactly one group and hidden;
- on `lamp-cnc-link`, LMP-0003 is in `Make`, and `Existing` is present and empty;
- `Construction` holds one hidden `<joint id> frame` for each joint, at that joint's `Frame1` and nothing else;
- the lamp's tree has a literal list of Labels, each once, with no suffix;
- the copy with LMP-0004 titled `solid` raises `LabelCollisionError`, naming both objects;
- a readback with an App::Part moved out of its group, or with a frame moved or shown, differs in that object. A frame turned about its +Z doesn't differ.

`packages/benchhand-core/tests/kernel/test_build_document.py`: the titled copy builds with `fcstd.label_collision` naming both objects. No request is sent, no `document/` folder exists, the role is missing, the receipt is written and every part is built.

`providers/freecad/tests/test_document_export_freecad.py` (real FreeCAD 1.1.4, `wheel`): `lamp-cnc-link` joins the jointed scenes that must read back as the core's tree. The groups, `Construction`, the unique Labels, and the provider's refusal of the titled copy each have a test there. The expected object lists of the one-cube scene there and in `tests/test_release_freecad.py` gain the four groups.

## Verified against a copy of a real record

Copies of `tests/fixtures/lamp-fdm` and `lamp-cnc-link`, each part's STEP a 10 mm cube, were derived with `document_input`. The export and readback jobs built, saved and reopened them under this host's `freecadcmd` 1.1.4, with the provider's sources and a scratch Python 3.11 site of the contracts' dependencies. Both read back with `tree_differences` empty against `expected_document_tree`, with 36 objects and every Label once. The titled copy was refused with `LMP-0004 solid001`. The 16 "invalid Reference" lines that FreeCAD logs while the joints are built are the same on `origin/main`.

## Known gaps

- **`cad.document: fail`.** The acceptance reads the collision as `cad.document: fail` with `fcstd.label_collision`. The `cad.document` check is M4.21's (`checks/expected.py` still lists it as deferred), so here the collision is a warning finding, the check stays `unknown` with `check.not_built`, and the role is `output.missing`. M4.21 maps the finding to the check's `fail`.
- **No document, and the role.** The build names the document's role before any stage runs, and a solid's Label depends on the solid count that the build measures. So `expected_tree` finds the collision when it builds the tree: the build sends no request, and the role stays missing.
- **The `Joints` group's visibility.** It stays as FreeCAD makes it. The design's hidden-by-default rule for `[Joints]` is not in this bead's acceptance.
- **Real-FreeCAD tests.** The `wheel` tests weren't run in this lane (the host rule). The same jobs ran by hand, as the section on the real record says.
