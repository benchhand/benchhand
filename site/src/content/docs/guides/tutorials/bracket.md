---
title: "Tutorial: a bracket"
description: A worked example that takes a bracket from its first questions to a released version.
sidebar:
  order: 1
---

This tutorial takes one printed bracket through the stages of the flow, to a released version with a STEP AP242 file.
It goes further than [A first part through to STEP](/getting-started/first-part/): it adds bought screws, a requirement that a check verifies, a static analysis and the release.
You need benchhand [installed](/getting-started/install/) and registered with your agent host.

## What you build

A shelf bracket: one printed part that screws to a wall rail and carries a shelf, and the two screws that hold it.
At the end, the project holds:

- the requirements, and the check that verifies each measurable one;
- the bracket's `part.toml` and `model.py`, and a `part.toml` for the screws;
- `assembly.toml`, which places the bracket and the screws;
- saved versions, each with a kept build and its check results;
- a release: a zip in `exports/` and a release tag.

The agent does the work through benchhand's tools.
You answer its questions, and you approve its decisions and the release.

## Say what it is for

Open a project in an empty folder and ask the agent to design the bracket.
The agent calls `flow.guide` first, and follows its next action from then on.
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

A requirement is credited only by the check it names, never by its own `status`.
The agent also writes [`interfaces.toml`](/reference/contracts/project/interfaces/): where the bracket meets the rail and the shelf, and the screws' fit in the bracket.

## Pick a concept

In CONCEPT the agent writes two to four rough variants from primitive shapes, such as a plain L with a gusset and an open truss.
It records each round of the comparison with `record.write_exploration` under `explorations/`, and `serve.start` gives you the URL of the companion page, where you can see the rounds.
[The preview UI](/concepts/clients/preview-ui/) describes that page.
You choose one, and the agent records the choice as a decision that you approve.

## Lay it out and model it

In LAYOUT the agent writes [`assembly.toml`](/reference/contracts/project/assembly/), which places the bracket once and the screw twice, and a folder under `parts/` for each part number.

In PARTS it models the bracket.
Its [`part.toml`](/reference/contracts/project/part/) says that the part is made, with its material and process, and gives its parameters and its load case:

```toml
title = "Shelf bracket"
supply = "make"
material = "petg"
process = "fdm"
model = "model.py"
mass_target_g = 40

[parameters]
arm_length = 120.0
thickness = 5.0

[[load_case]]
id = "shelf"
fixed = ["rail_face"]
forces = [{ feature = "shelf_edge", n = [0.0, 0.0, -50.0] }]
```

`model.py` builds the geometry in CadQuery or build123d, and names the faces that the load case holds and loads, `rail_face` and `shelf_edge`.
`sdk.describe` lists the functions of `benchhand-sdk` that a model can import, such as its holes and fillets.

The screws are bought parts, with `supply = "buy"`.
A bought part names no process, and is identified by its designation, such as `ISO 4762 M5x12 - 8.8`, or by its manufacturer and part number.
A bought part that has no identity yet records why in `sourcing`, and the save reports it as unknown until it has one.

## Save, build and check

The agent saves the design with `version.save`, as `0.1.0`, and builds it with `model.build`.
The save checks look at the files: their contracts and their references.
The build checks look at the built geometry:

- `mass_target` compares the bracket's mass with `mass_target_g`;
- `no_interference` checks that the bracket and the screws don't overlap;
- `fea.strength` and `fea.stiffness` solve the load case, and `fea.stiffness` verifies `REQ-001`;
- the `fdm.*` checks judge the bracket against your printer, such as whether it fits the build volume.

The `fdm.*` checks need a machine for the process.
Without one, the save warns `machine.missing`, and the checks that depend on the machine read unknown.
`machine.new` adds your printer to your machine library, and `[machines]` in `benchhand.toml` names it.
A check that doesn't apply reads `not_applicable`, which is separate from unknown: `fdm.enclosure` is `not_applicable` for PETG, which needs no enclosure.

`attach.outcome` in the build's result says whether the version now has a kept build.
[Versions and the freeze](/concepts/record/versions-and-freeze/#build-a-version) explains each outcome.

Each fix is a new version: the agent edits the files, saves `0.2.0`, and builds it.
Only the changed parts build again, and the rest are reused.

## Move through the stages

In DETAIL the bracket gets its fits and its drawing, and [Tutorial: a drawing](/guides/tutorials/drawing/) covers the drawing.
BOM, ANALYSIS, CRITIQUE and RECONCILE follow, each with its own guide.

The agent moves between stages with `flow.advance`.
A move whose conditions aren't met, such as a build check that doesn't pass, still goes ahead, with the warning `flow.condition_unmet` that names what is missing.
[Gates](/concepts/process/gates/) lists the conditions.

## Release it

At DESIGN FREEZE the agent shows you the reconciled version, its checks and its open findings, and asks whether it is ready for release.

At RELEASE, `release.prepare` gives the release gate view of that version: each release check, each result that needs a waiver, and every file of the zip.
The agent shows it to you and asks for your approval and a reason for each waiver.
`release.approve` records your answer, and `release.compose` writes the zip to `exports/` and tags the release.

The zip holds the product's STEP AP242 file, the bracket's STEP and print files, the bill of materials, the viewer, the report and the source of the version.
[Versions and the freeze](/concepts/record/versions-and-freeze/#the-release) describes each release call.
