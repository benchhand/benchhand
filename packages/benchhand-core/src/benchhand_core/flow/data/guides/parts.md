<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Parts

Goal: Design every part of the layout in one integrated version, with its material, process, finish, mass target and source, source the purchased parts, and show that version to the user after a light mechanical and manufacturing review.

The lead orchestrates, and only the lead builds versions. One `cad-part-designer` works on each subassembly of at most four part numbers, and one `cad-sourcing-researcher` works on each purchased family. The lead runs at most three writer units at once. A sourcing researcher and a reviewer are read-only, so they run beside the writers and do not count toward that limit. Its inputs, the interfaces, stay open until the user agrees to the layout, so treat them as open until then. If the harness cannot run subagents in parallel, run the same briefs one after another.

## Steps

1. List the project's files with `record.list`, and read them with `record.read`. List the units from them: the subassemblies from `assembly.toml` and from each `assembly/<sub>.toml`, since a subassembly can live in either, the purchased families from the parts whose `part.toml` has `supply = "buy"`, and the made parts.
2. Dispatch the units. When a running unit returns, start the next one in the queue. The brief is self-contained. It names the unit id, the task and the part numbers, or the family. It gives the absolute paths of the inputs: the record files, the version label, the interfaces of the layout and the occurrence ids. A part unit also gets the kernel. It says that the unit asks the user nothing, changes no shared workflow state and decides nothing for the user.
3. Wait for the final report of each unit. A report that says background work is still running is partial: the unit is not done, so use nothing from it and wait for its final report.
4. Read each final report before you change shared files. A delivery is an unverified proposal: the unit built nothing, and a build of the version its brief named doesn't hold its edits, so that build is no evidence for them. Merge the deliveries you accept as proposals, and dispatch a unit again when its report is incomplete. Apply accepted proposals to the record yourself, and record why you declined one. Adopt a sourcing value only with its citation. A value that no source supports stays unknown.
5. Complete each `parts/<PN>/part.toml` with `record.edit`: its `title`, `supply`, `material`, `finish` and `mass_target_g`, and a `process` for a made part only. For a bought part, give its `manufacturer` with its `mpn`, or a `designation`, and its `supplier` once one is chosen. A bought part ordered against its own drawing takes `sourcing = { status = "to_drawing" }` and a `[drawing]` table in place of the manufacturer, `mpn` or designation. Do not write a revision or a bill of materials: benchhand derives both. Record each interface's fit and clearance in `interfaces.toml`, and the steps that retain each placed part in the `retained_by` of its `place` operation, both with `record.edit`. A `place` operation lives in `assembly.toml` or in an `assembly/<sub>.toml`, so read the assembly files and edit the one that holds it. Check every torque path and every axial retainer.
6. After you merge the last proposal, save one integrated version with `version.save`, which runs its save checks and never blocks, and build that version with `model.build`, which runs its build checks. Follow the build's job with `jobs.status` until it ends, and read its result with `jobs.result`. Check that the payload's `version` is the one `version.save` returned, and read `attach.outcome`: `attached` makes this build the version's build, `kept` means the version had a whole build already, so this attempt and its checks are discarded and the kept build stands, and `failed` or no `attach` means this attempt attached nothing. A part that built, or a job that finished, is not enough: `failed` means a part didn't build or an output the build needs is missing, and the build log names it. Read the checks of the version's build with `release.prepare`, as its note says: a covered `fail` names a defect, and a covered `unknown` keeps its `reasons` and is no pass. A delivery is accepted only when the version that holds it has a build, this attempt `attached` or an earlier build of the same version `kept`, and the checks of that build show no defect in the unit's parts. Fix the cause of a `fail` or a failed attach, or dispatch the unit again, and save a new version. Never review a version that has no build.
7. When the build of the version attached, call `flow.guide` to see what each condition of the move out of this stage says, and tell the user what is still missing. The conditions only warn, and nothing is approved.
8. Start the light review on the same version. Dispatch a `cad-mech-reviewer` and a `cad-dfm-reviewer`, read-only and in parallel. The version counts as checked only after both reviews have returned. Keep each verdict and its findings as the reviewer reported them. Do not edit or merge them.
9. While the reviews run, prepare the summary for the user: the renders, the check results with their reasons, the review verdicts, the decisions, the open findings and a short summary.

A change to a part, a material or an interface makes the earlier checks stale. Save and build a new version, so its checks run again, from the earliest stage that the change affects.

The light review checks the rules that a check can miss at this stage: every torque path and every axial retainer, the anchorage of covers and mounts, and each made part's walls against its process minimum. It is not the final critique.

A shortened `parts/LMP-0004/part.toml` of a made part, to show its fields. The real file lists, in `[parameters]`, every parameter that its `model.py` reads, and a build of a part that leaves one out fails with `parameters.missing`:

```toml https://benchhand.dev/contracts/project/part.schema.json
title = "Lamp head housing"
supply = "make"
material = "petg"
process = "fdm"
finish = "Deburr; no sharp edges"
mass_target_g = 62
model = "model.py"

[parameters]
knuckle_r = 9.0
```

## Moving on

Show the user the summary before you move on, and ask whether the parts are right. A preview, a passing check or an agent verdict is not the user's agreement, and the conditions of a move only warn. When the user wants a change, make it, save a new version and build it again. When the work of an earlier stage has to change, call `flow.loop_back` with that stage and the reason: it records the reason as a proposed decision, which the user approves with `record.approve_decision`. Otherwise call `flow.advance` to move on.

A failing check, or a change that the user names, sends the work back: fix it, save a new version and build it again. When the change belongs to an earlier stage, call `flow.loop_back` with that stage and the user's words as the reason.

Report the version, each unit with its result, the review verdicts, the `attach.outcome` of the build, and whether the user agreed. Give every file as an absolute path on its own line.

## Tools

- `record.list`
- `record.read`
- `record.edit`
- `record.write_decision`
- `version.save`
- `model.build`
- `jobs.status`
- `jobs.result`
- `release.prepare`
- `result.retrieve`
- `record.approve_decision`
- `flow.advance`
- `flow.loop_back`
