---
title: The project layout
description: The files of a benchhand project, what each one holds, and where versions, builds and releases are kept.
sidebar:
  order: 1
---

A benchhand project is a folder, which may be a subfolder of your own git repository.
Its files are plain TOML, Markdown and Python, and each TOML file has a contract.
The folder's git repository is the version store.
Each file below links to the reference page that lists its fields.

## The project's files

### The project and its brief

| File | What it holds |
|---|---|
| [`benchhand.toml`](/reference/contracts/config/benchhand/) | The project's settings, one table each. `[project]` holds its id, title and units, and `[machines]` the machine each process uses. `[build]` holds the default kernel and the files a model opens, `[source]` the extra files a version keeps, and `[git]` the branch mode and tag prefix. `[flow] stage` is the stage the project is at. |
| [`flow.toml`](/reference/contracts/project/flow/) | The checks of each save, build and release, and optionally the project's own stages and transitions. |
| `spec.md` | The brief. |
| [`requirements.toml`](/reference/contracts/project/requirements/) | The requirements, one table per `REQ-nnn` id. |
| [`decisions/DR-nnn-<slug>.md`](/reference/contracts/project/decision/) | One decision per file: TOML front matter between `+++` lines, then Markdown. |

### The design

| File | What it holds |
|---|---|
| [`assembly.toml`](/reference/contracts/project/assembly/), `assembly/<sub>.toml` | The subassemblies, the occurrences of each part, the joints, the kit lines, the assembly operations in order, and the motion cases. |
| [`parts/<PN>/part.toml`](/reference/contracts/project/part/) | One part: its title, whether it is made, bought or existing, its material, process and finish, its model and its parameters, and its process hints. |
| `parts/<PN>/model.py` | The part's geometry, a CadQuery or build123d script. An imported part has a STEP file in its folder in place of a model. |
| [`interfaces.toml`](/reference/contracts/project/interfaces/) | Each interface between two parts, `IF-nnn`, with its kind, its fit and its clearance. |
| [`materials.toml`](/reference/contracts/project/materials/) | The project's own materials. A part can also name a material that its process provides. |
| [`machines.toml`](/reference/contracts/project/machines/) | The project's overrides of machines in your machine library, `~/.config/benchhand/machines.toml`. |
| `lib/` | Shared Python files. Every part's build stages them beside its model. A version keeps them. |
| `assets/` | Files such as fonts and images. A version keeps them, but a part's build stages none by default: a model opens one only through a `[build.inputs]` entry of `benchhand.toml`, bound to one of its parameters in the `[inputs]` table of its `part.toml`. |
| `rules/<name>.cel.toml` | The project's own rule lists. |
| `docs/` | The project's documents: guides, test reports, pictures and spreadsheets. A version keeps them, and a release ships them in its zip unless `[source] no_redistribute` names them. |

A version keeps only these paths and the globs of `[source] extra` in `benchhand.toml`.
Put a document you want kept under `docs/`, or add a glob for its folder, such as `extra = ["notes/**"]`.
A save names each file that looks like a document, such as a Markdown page, a PDF or a picture, and that it leaves out, in the warning `save.documents_left_out`.

A part number is two to five capital letters, a hyphen and four digits, such as `LMP-0001`.

Some things are derived, never written: the bill of materials, each part's revision and a decision's superseded status.
A part's mass is calculated from its solid volume and its density.
A `part.toml` can also declare a measured or reported mass, in its `[mass]` table with a `value` and a `source`, and a motion case then uses that mass.

## Edit the files

The agent creates a new file with its own editor.
`record.list` lists the project's files with their sha256, and `record.read` returns one.
`record.edit` replaces the text of an existing file that has a contract: `benchhand.toml`, an assembly file, `requirements.toml`, `interfaces.toml`, `materials.toml`, `machines.toml`, `flow.toml` or a `part.toml`.
It refuses any other file, such as `spec.md`, a `model.py` or a decision, with `record.edit_unsupported`, and it writes nothing when the new text breaks the file's contract.
`record.write_decision` writes a decision, always as `proposed`, and `record.approve_decision` records your approval.

Nothing stops you or the agent from editing a file directly.
When the agent saves a version after such an edit, its save checks report what breaks a contract or a reference, as findings.
A file that can't be read as one document per id, such as a TOML parse error, refuses the save with `save.invalid`.

## Versions, builds and releases

| Where | What it holds |
|---|---|
| A git tag `<prefix><semver>`, such as `v0.1.0` with the default prefix `v` | A version that `version.save` saved: a commit of the project's source files. |
| `.benchhand/version/` | Committed with each version: its `manifest.json`, its `checks.json` and one JSON document per entity under `entities/`. |
| `refs/benchhand/<project-id>/builds/<version-commit>` | The build kept for a version. |
| `.benchhand/tmp/job-<ulid>/` | A build job's folder: the STEP, GLB, report and check results of the build. |
| `.benchhand/exports/<version>/` | The STL and 3MF files that `model.export` writes. |
| `exports/` | The handover zip of each release. The release tag is `release/<prefix><semver>`. |
| `.benchhand/recovered/` | The earlier bytes of a file that a project write, such as `project.open`, `record.write_decision` or `record.edit`, replaced or moved aside. Regenerated output, such as an export that `model.export` writes again, isn't kept there. Only you remove it. |

The first save adds `.benchhand/*`, `!.benchhand/version/` and `exports/` to the project's `.gitignore`, so everything under `.benchhand/` except `version/` stays out of git.
[Versions and the freeze](/concepts/record/versions-and-freeze/) explains how versions are saved and checked.

## Results

A check result has one status: `pass`, `fail`, `warn`, `unknown` or `not_applicable`.
A check that has no evidence reads `unknown`, never `pass`.
A check that doesn't apply, such as an enclosure check for a material that needs none, reads `not_applicable`, which is not a pass either.

## Decisions

Each decision is one Markdown file, `decisions/DR-nnn-<slug>.md`.
Its TOML front matter holds `id`, `title`, `status` and `date`, and optionally what it supersedes, what it affects and your approval.
The Markdown body after it is kept as written.

A decision's status is `proposed`, `accepted` or `rejected`.
The agent writes only `proposed`.
`accepted` and `rejected` need your approval: who gave it, the channel and your words.
