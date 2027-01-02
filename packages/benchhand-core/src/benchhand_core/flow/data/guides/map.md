<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# benchhand map

Goal: One short index of benchhand. `flow.guide` holds what to do at each stage; this map says where things are.

## Stages

{{stages}}

An arrow names the stages `flow.advance` may move to. Move on with `flow.advance`, with a `to` from the `transitions` that `flow.guide` lists for the stage the project is at. Go back to an earlier stage with `flow.loop_back`. `flow.guide` with a `stage` previews that stage's guide, and `compact` leaves out the steps and tools you have read already.

## Tool families

- `analysis`: optimise a part's shape under its load cases.
- `env`: check that the build tools and providers are ready.
- `flow`: the stage guide, and the moves between stages.
- `jobs`: follow a long build or analysis until it ends, and read its result. Where you have a shell, run `benchhand jobs watch <job_id> &` in the project folder instead of sleeping or setting a timer: it prints a JSON line for each stage and finding, and a last line when the job ends; its exit code is 0 for pass, 1 fail, 3 unknown, 4 cancelled and 5 error. The `&` only says the watch started: act on that last line, or on the watch's exit once you wait for it.
- `machine`: the user's machines, such as printers, that parts are made on.
- `model`: build a saved version, and measure, section, inspect or compare its geometry.
- `project`: open a project folder, or start a project in one.
- `record`: read and change the record: requirements, parts, interfaces, decisions and explorations.
- `release`: prepare, approve and compose a release of a frozen design.
- `result`: read the rest of a reply that came back in part.
- `sdk`: the signatures of the part SDK that a `model.py` imports.
- `serve`: the viewer and companion page the user looks at.
- `version`: save, list, compare, restore and verify versions of the project.
- `write`: finish a write that was interrupted.

## Topics

Read a topic before the task it names: call `flow.guide` with that `topic`, or run `benchhand prime <topic>` where no MCP server is connected. A stage's topic is its lead guide.

{{topics}}

## Checks that measure

Bind a requirement with `verified_by`, a `{ check, subject }` pair, only to a check whose scope covers what the requirement is about and its criterion: the `requirements` topic says how. These checks measure a quantity, on the subject shown, within the scope given:

{{checks}}

## Examples

Each stage guide shows its file shapes, made from the contracts. The parts guide for `cad-part-designer` holds a minimal `part.toml` and `model.py` that build: call `flow.guide` with `stage` `parts` and that `role`. `sdk.describe` gives the signatures of the part SDK.

## Kernels

A part builds on {{default_kernel}} unless its `part.toml` sets `kernel`, or `kernel` in the `[build]` table of `benchhand.toml` sets the default for every part. The kernels are {{kernels}}. A `model.py` imports the kernel its part builds on. A change to either key counts from the next save and build on a benchhand that reloads its settings for each call; on one that doesn't, it counts after the server restarts, so ask the user to restart it when a build still uses the old kernel.

## Build results

A build's files are in `.benchhand/tmp/job-<job_id>/`, where `job_id` is the one that `model.build` returned and its `jobs.result` repeats. Never pick the folder from a listing: `.benchhand/tmp` keeps the folders of older jobs too, and a listing gives the oldest first.

## The viewer

`serve.start` returns the URL to give the user. The viewer reads saved versions, never the folder. Its Design page shows the record of a saved version, with each exploration round's concepts and sketches side by side. Its 3D view shows a version that has a kept build, so build a saved version with `model.build` for the user to see it in 3D. Save a version with `version.save` when the user wants one or the flow needs one. A save publishes a tag that stays, so ask the user first.

## Large replies

A reply larger than the result bound comes back in part, with a `truncated` handle and a `result.retrieve` next action. Call `result.retrieve` with that handle to read the rest, and never read the package source instead.
