---
title: "Tutorial: a bracket"
description: A worked example that takes a bracket from its first questions to a released version.
sidebar:
  order: 1
---

This tutorial takes one printed bracket through the stages of the flow, to a released version with a STEP AP242 file.
It goes further than [A first part through to STEP](/getting-started/first-part/): it adds bought screws, a requirement that a check measures, a static analysis and the release.
You need benchhand [installed](/getting-started/install/) and registered with your agent host, and `benchhand setup` run in the project folder once it exists.

## What you build

A shelf bracket: one printed part that screws to a wall rail and carries a shelf, and the two screws that hold it.
At the end, the project holds:

- the requirements, and the check that measures the one with a limit;
- the bracket's `part.toml` and `model.py`, and a `part.toml` and `model.py` for the screw;
- `assembly.toml`, which places the bracket and the screws;
- saved versions, each built version with its kept build and its check results;
- a release: a zip in `exports/` and a release tag.

The agent does the work through benchhand's tools.
You answer its questions, and you approve its decisions and the release.

## Say what it is for

Open a project in an empty folder outside any other Git repository, and ask the agent to design the bracket.
A folder inside another repository works too, but the first `project.open` there is refused with `git.enclosing_repo` until you confirm that the repository holds the project.
The agent calls `flow.guide` at each stage for that stage's steps.
[A first project](/getting-started/first-project/) describes how the project starts.

In GROUND the agent asks about the product and its use: what the shelf holds, where the bracket mounts, and how you make parts.
In INTENT it compares whole manufacturing routes against your answers, such as printing the bracket in PETG, and asks you to choose one.
It records your choice as a decision, which you approve.

## Write the requirements

In SPECIFY, tell the agent what the bracket must do, such as:

- carry the shelf and its load at the front edge, and bend no more than a set amount under it;
- fix to the rail with two screws;
- print on your printer, in one material.

The agent writes them in [`requirements.toml`](/reference/contracts/project/requirements/), one table per `REQ-nnn` id.
A requirement that a check can measure names its `quantity`, its `limit` and the check that verifies it:

```toml
[REQ-001]
text = "The front edge moves at most 1 mm under a 50 N shelf load."
priority = "must"
quantity = "displacement"
limit = { max = 1, unit = "mm" }
verified_by = [{ check = "fea.stiffness", subject = "BKT-0001/shelf" }]
```

A requirement is credited only by the check it names, and only when the value that check measures is within its `limit`, never by its own `status`.
The other two requirements name no quantity, so no check measures them, and the release asks you to waive each one.

The agent also writes [`interfaces.toml`](/reference/contracts/project/interfaces/): each screw's fit in its hole in the bracket.
Each end names an occurrence and a feature that the part's model names, such as the bracket's `hole_left` and the screw's `shank`.

## Pick a concept

In CONCEPT the agent writes two to four rough variants from primitive shapes, such as a plain L with a gusset, an L with a rib under the arm and an open truss.
It records each round of the comparison with `record.write_exploration` under `explorations/`.
`serve.start` gives you the URL of the companion page, which reads the explorations of a saved version, never the folder as it is now.
So the agent saves a version with `version.save` after each round it wants to show you, and you select that version on the page to see the round.
[The preview UI](/concepts/clients/preview-ui/) describes that page.

You choose one, and the agent records the choice as a decision that you approve.
It names that decision in the round that chose the concept, and a later save shows the choice on the page.

## Lay it out and model it

In LAYOUT the agent writes [`assembly.toml`](/reference/contracts/project/assembly/), which places the bracket once and the screw twice, and a folder under `parts/` for each part number.

In PARTS it models the bracket.
Its [`part.toml`](/reference/contracts/project/part/) says that the part is made, with its material, process and kernel, and gives its parameters and its load case:

```toml
title = "Shelf bracket"
supply = "make"
material = "petg"
process = "fdm"
kernel = "cadquery"
model = "model.py"
mass_target_g = 72

[parameters]
arm_length = 120.0
leg_thickness = 8.0
rib_depth = 22.0

[[load_case]]
id = "shelf"
fixed = ["rail_face"]
forces = [{ feature = "shelf_edge", n = [0.0, 0.0, -50.0] }]
```

The kernel that runs `model.py` is the part's `kernel`, else `[build] kernel` in `benchhand.toml`, else build123d.
`model.py` builds the geometry, and its `drawing_features` hook names the faces that the load case and the interfaces refer to: `rail_face`, the leg's back face, `shelf_edge`, the arm's end, and the two screw holes.
A load case that names a face the hook doesn't name isn't solved, and both `fea.*` checks read unknown.
`sdk.describe` lists the functions of `benchhand-sdk` that a model can import, such as its holes and fillets.

The analysis takes the material's elastic data from `materials.toml`, in a `[petg.mechanical]` table, never from a print preset:

```toml
# The filament maker's datasheet: tensile modulus 2000 MPa, Poisson's ratio 0.35, printed tensile strength 40 MPa.
[petg]
name = "PETG"
density_g_cm3 = 1.27

[petg.mechanical]
e_mpa = 2000
nu = 0.35
strength_mpa = 40
```

Without `e_mpa` and `nu`, the analysis solves nothing, both `fea.*` checks read unknown with `fea.material_missing`, and `REQ-001` gets no credit.

The screws are bought parts, with `supply = "buy"`.
A bought part names no process, and is identified by its designation, such as `ISO 4762 M5x12 - 8.8`, or by its manufacturer and part number.
A bought part that has no identity yet records why in `sourcing`, and the save reports it as unknown until it has one.
A bought part that the assembly places also needs geometry: a `model.py` that builds its envelope, or `step`, the relative path of a STEP file from its supplier, saved in its folder.
Without either, the part isn't built, the assembly refuses its occurrences with `build.assembly_incomplete`, and the version gets no kept build.

## Save, build and check

The agent saves the design with `version.save`, which takes the suggested version, and builds that version with `model.build`.
The save checks look at the files: their contracts and their references.
The build checks look at the built geometry:

- `mass_target` compares the bracket's mass with `mass_target_g`;
- `no_interference` checks that the bracket and the screws don't overlap;
- `features_present` checks that each feature the interfaces name is one the model names;
- `fea.strength` and `fea.stiffness` solve the load case at finer and finer meshes;
- the `fdm.*` checks judge the bracket against your printer, such as whether it fits the build volume.

`fea.stiffness` passes only when both the displacement and the stress converge and the displacement lies within the limit of `REQ-001`.
Without a requirement that sets a displacement limit, it reads `unknown` with `limit.missing`.
A sharp inner corner, such as where the rib meets the leg, makes the stress rise with each finer mesh, so the solve reads `fea.not_converged` and both checks stay unknown.
Rounding those corners with fillets lets it converge.
`fea.strength` reads unknown with `fea.strength_regional` at best, because the analysis reads no stress near the held and loaded faces.

The `fdm.*` checks need a machine for the process.
Without one, the save warns `machine.missing`, and the checks that depend on the machine read unknown.
`machine.new` adds your printer to your machine library, and `[machines]` in `benchhand.toml` names it.
A check that doesn't apply reads `not_applicable`, which is separate from unknown: `fdm.enclosure` is `not_applicable` for PETG, which needs no enclosure.

`attach.outcome` in the build's result says whether this build is now the version's kept build: only `attached` means it is.
[Versions and the freeze](/concepts/record/versions-and-freeze/#build-a-version) explains each outcome.

Each fix is a new version: the agent edits the files, saves, and builds the new version.
A part whose inputs haven't changed, such as the screw, can reuse its earlier build when the part cache holds it.

## Move through the stages

In DETAIL a part can get its fits and its drawing, and [Tutorial: a drawing](/guides/tutorials/drawing/) covers the drawing.
BOM, ANALYSIS, CRITIQUE and RECONCILE follow.

The agent moves between stages with `flow.advance`.
A move whose conditions aren't met, such as a build check that doesn't pass, still goes ahead, with the warning `flow.condition_unmet` that names what is missing.
[Gates](/concepts/process/gates/) lists the conditions.

## Release it

At DESIGN FREEZE the agent shows you the reconciled version, its checks and its open findings, and asks whether it is ready for release.

At RELEASE, `release.prepare` gives the release gate view of the version that has the kept build you release.
The view lists each release check, the payload files of the zip, and in `waivable` and `failed` the (check, subject) pairs that need a waiver or can't be released.
For this bracket, `waivable` holds pairs such as `fea.strength` on `BKT-0001/shelf`, `fdm.min_feature`, whose wall sampling bounds nothing, `mass_target`, whose nominal solid mass is only an upper bound for a part printed below 100 % infill, and `requirements_met` for `REQ-002` and `REQ-003`.
`requirements_met` for `REQ-001` passes when `fea.stiffness` measured a displacement within its 1 mm limit.
The agent shows you the view and asks for your approval and a reason for each waivable pair.
`release.approve` records your answer, with one waiver for each pair by its check and subject, and `release.compose` writes the zip to `exports/` and tags the release.
`version.verify` on the released version then checks the tag, the zip and each of its entries.

The zip holds the product's STEP AP242 file, the bracket's STEP and print files, the bill of materials, the viewer, the report, the source of the version, and `manifest.json` and `okh.toml`.
The bought screw has no STEP file of its own in the zip.
[Versions and the freeze](/concepts/record/versions-and-freeze/#the-release) describes each release call.

## Known gaps

These hold in 0.3.0:

- The analysis needs gmsh and CalculiX: on `PATH`, or in a FreeCAD that `benchhand setup` installed. A FreeCAD that `FREECADCMD` names isn't searched for them, so without either both `fea.*` checks read unknown with `fea.solver_missing`.
- The served guides cover more than this tutorial does. The SPECIFY guide asks eight project-start questions and says where each answer goes; this tutorial asks none of them.
- `joint_sweep` reads unknown with `check.not_run` on a project with no joints, and `fdm.min_feature` reads unknown with `wall.sampled` on a printed part whose sampled walls are none of them thin, so the release asks you to waive each.
- `drift_accepted` reads unknown with `drift.baseline_unavailable` when the version before the one you release has no kept build, and the release asks you to waive it.
