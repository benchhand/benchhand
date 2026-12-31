---
title: A first part through to STEP
description: Start a project, write the record of one part, save it as a version and build its STEP file.
sidebar:
  order: 3
---

This page takes one part from a new project to a built version with a STEP AP242 file.
It shows the smallest record that `model.build` builds, so you or your agent can check the toolchain before the design work starts.
The agent does the work through benchhand's tools.
The [contract reference](/reference/contracts/) describes what each tool takes and returns, and [Tutorial: a bracket](/guides/tutorials/bracket/) goes through a whole design.

## Start the project

The agent calls `project.open` with the absolute path of an empty folder and `init` set to true.
For this example, use a folder outside any existing git repository.
A first open of a folder below a repository's root refuses until you confirm that benchhand may adopt that repository.
The call does three things:

- It creates a git repository in the folder when no repository holds it.
- It writes `benchhand.toml`, with the project's id in `[project]`.
- It writes `flow.toml`, with the check lists that each save, build and release runs.

Keep `outputs_present` in the `[release]` checks of `flow.toml`.
Without it, benchhand never attaches a build to its version.

## The files of a part

A project is the folder that holds `benchhand.toml`.
Its record is plain TOML and Python files in that folder, and each TOML file has a contract:

| File | What it holds |
|---|---|
| [`benchhand.toml`](/reference/contracts/config/benchhand/) | The project's id and units, and in `[build]` the default kernel. |
| [`flow.toml`](/reference/contracts/project/flow/) | The checks of each save, build and release. |
| [`assembly.toml`](/reference/contracts/project/assembly/) | The occurrences: each places one part, by its part number. |
| [`materials.toml`](/reference/contracts/project/materials/) | The project's own materials. A part can also name a material that its process provides. |
| [`parts/<PN>/part.toml`](/reference/contracts/project/part/) | One part: its title, whether it is made or bought, its material, process and finish, its model and its parameters. |
| `parts/<PN>/model.py` | The part's geometry, a CadQuery or build123d script. |

A part number is two to five capital letters, a hyphen and four digits, such as `CUB-0001`.

The agent creates a new file with its own editor.
After that, `record.list` lists the record's files and `record.read` returns one with its sha256.
`record.edit` changes an existing file that has a contract, such as `part.toml` or `assembly.toml`, not `model.py`.
`record.edit` checks the new text against the file's contract and writes nothing when the text breaks it.

## A small example

The example part is a 40 mm cube with a 6 mm hole through it.
It needs three files beside the two that `project.open` wrote.

`assembly.toml` places the part once:

```toml
[occurrence.cube]
pn = "CUB-0001"
```

Don't use the part number in lower case, such as `cub-0001`, as the occurrence id.
The build reserves that id for the part's implicit occurrence, and refuses it in `assembly.toml`.
A version with no assembly has no product STEP, viewer page or report, so its build isn't attached.

`parts/CUB-0001/part.toml` describes the part:

```toml
title = "Test cube"
supply = "make"
material = "petg"
process = "fdm"
model = "model.py"

[parameters]
size = 40.0
hole_diameter = 6.0
```

A made part names its process, and a bought part names none.
`petg` here is a material of the `fdm` process, so the project needs no `materials.toml`.

`parts/CUB-0001/model.py` builds the geometry:

```python
import build123d as bd


def build(params):
    size = params["size"]
    with bd.BuildPart() as part:
        bd.Box(size, size, size)
        bd.Hole(params["hole_diameter"] / 2)
    return part.part
```

The model's `build(params)` returns the part.
The kernel that runs it is the part's `kernel`, else `[build] kernel` in `benchhand.toml`, else build123d.

For this cube, `params` holds exactly the part's `[parameters]`: the TOML file is the source of the values, and the part binds no inputs.
In general, a part's `[inputs]` bindings also reach `params`.
A model that reads a name that `[parameters]` doesn't hold fails with `parameters.missing`, even through `params.get` with a default.
A parameter that the model never reads gives a `parameters.unused` warning.
`sdk.describe` lists the functions of `benchhand-sdk` that a model can import, such as its holes, fillets and fonts.

## Save a version

`version.save` captures the project folder as a named version, such as `0.1.0`, under the git tag `v0.1.0`.
The agent makes a new ULID for each save and passes it as `op_id`, so a retry after a lost reply doesn't make a second version.

The save runs the save checks that `flow.toml` lists.
They record their findings, and they never block the save.
This project has no machine for its process, so the save warns `machine.missing` and the machine-dependent checks read unknown.
A check that doesn't apply reads `not_applicable`, never unknown: for this PETG part, `fdm.enclosure` reads `not_applicable` with or without a machine, because PETG needs no enclosure.

## Build it

`model.build` with `version` set to `0.1.0` builds that saved version, never the working tree.
It runs at any stage of the flow, and returns a job: the agent follows it with `jobs.status` and reads the outcome with `jobs.result`.
The first build also builds the kernel's environment, so it takes longer than later ones.

The build writes its outputs to the job's folder, `.benchhand/tmp/job-<ulid>/`:

- `step/CUB-0001.step`, the part, and `step/product.step`, the assembly, both in STEP AP242.
- `viewer/product.glb`, for the viewer.
- `receipt.json`, and `checks.json`, with one result for each check the build expects.

A result that is missing for an applicable check reads unknown, never pass, and a check that doesn't apply reads `not_applicable`.

A part reporting `built` doesn't show that the version has a build.
Attaching also needs `outputs_present` to pass, with every planned output in the job's receipt and folder.
To see what happened, read `attach.outcome` in the finished job's result:

- `attached`: this job attached a new build, as the git ref `refs/benchhand/<project-id>/builds/<version-commit>`.
- `kept`: a valid build of the version was there already, so this one was discarded. It is a repeat, not a new attach.
- `failed`: the build was recorded under `build-failed/`, which leaves `builds/` free for a retry, and the job fails.

A build of some parts, a cancelled build and an attach that stopped carry no `attach`, so the version has no build from that job.
A missing planned output gives `failed`, never `attached`.

The result can carry warnings that don't stop the build.
On a machine without FreeCAD, for example, `fcstd.freecad_missing` says that the build made no FreeCAD document.

## Look at the result

- `model.inspect` reports each part's validity, solid count, face count and bounds. For this cube it gives one valid solid with seven faces, from −20 to 20 mm on each axis.
- `model.measure`, `model.section`, `model.mass_props` and `model.interference` measure and check the geometry of a built version.
- `model.export` writes STL and 3MF files of the version under `.benchhand/exports/<version>/`.
- `serve.start` starts the viewer and the read API on a loopback URL.

## The rest of the flow

This page skipped the questions and gates of the flow, because `model.build` runs at any stage.
For a real design, the agent calls `flow.guide`, which gives the current stage, its steps and the next action, and asks you at each gate.
[The process](/concepts/process/overview/) explains the stages and gates, and the bracket tutorial follows them for one product.
