<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Parts

Goal: Design every part of the layout in one integrated version, with its material, process, finish, mass target and source, source the purchased parts, and show that version to the user after a light mechanical and manufacturing review.

The lead orchestrates, and only the lead builds versions. One `cad-part-designer` works on each subassembly of at most four part numbers, and one `cad-sourcing-researcher` works on each purchased family. The lead runs at most three writer units at once. A sourcing researcher and a reviewer are read-only, so they run beside the writers and do not count toward that limit. Its inputs, the interfaces, stay open until the user agrees to the layout, so treat them as open until then. If the harness cannot run subagents in parallel, run the same briefs one after another.

## Steps

1. Read the record with `record.read`, and list the units from it: the subassemblies from `assembly.toml`, the purchased families from the parts whose `part.toml` has `supply = "buy"`, and the made parts.
2. Dispatch the units. When a running unit returns, start the next one in the queue. The brief is self-contained. It names the unit id, the task and the part numbers, or the family. It gives the absolute paths of the inputs: the record files, the version label, the interfaces of the layout and the shared node ids. A part unit also gets the kernel, the fidelity level and each attachment that the integrated build passes. It says that the unit asks the user nothing, changes no shared workflow state and decides nothing for the user.
3. Wait for the final report of each unit. A report that says background work is still running is partial: the unit is not done, so use nothing from it and wait for its final report.
4. Read each final report before you change shared files. Accept a part delivery only when its scratch build passed. Otherwise dispatch that unit again. Merge only the accepted deliveries. Apply accepted proposals to the record yourself, and record why you declined one. Adopt a sourcing value only with its citation. A value that no source supports stays unknown.
5. Complete each `parts/<PN>/part.toml` with `record.edit`: its `title`, `supply`, `material`, `finish` and `mass_target_g`, a `process` for a made part only, and for a bought part its `manufacturer` with its `mpn`, or a `designation`, and its `supplier` once one is chosen. Do not write a revision or a bill of materials: benchhand derives both. Record each interface's fit and clearance in `interfaces.toml`, and the steps that retain each placed part in the `retained_by` of its `place` operation in `assembly.toml`, both with `record.edit`. Check every torque path and every axial retainer.
6. After you merge the last accepted unit, save one integrated version with `version.save`, which runs its save checks, and build it with `model.build`, which runs its build checks. Stop at the first failing check, fix the cause and save a new version. Never start the full check on a failed version.
7. When every fast check of the version passed, call `flow.guide` to see what each condition of the move out of this stage says, and tell the user what is still missing. The conditions only warn, and nothing is approved, frozen or released.
8. Run the full check on the same version, and start the light review beside it. Dispatch a `cad-mech-reviewer` and a `cad-dfm-reviewer`, read-only and in parallel. The full check counts as done only after both reviews have returned. Keep each verdict and its findings as the reviewer reported them. Do not edit or merge them.
9. While the checks run, prepare the summary for the user: the renders, the fast-check and form results, the review verdicts, the decisions, the open findings, the unproved intervals of the sweep and a short summary.

A change to a part, a material or an interface makes the earlier checks stale. Save and build a new version, so its checks run again, from the earliest stage that the change affects.

The light review checks the rules that a check can miss at this stage: every torque path and every axial retainer, the anchorage of covers and mounts, and each made part's walls against its process minimum. It is not the final critique.

A complete `parts/LMP-0004/part.toml` of a made part:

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

Report the version, each unit with its result, the review verdicts, the unproved intervals of the sweep, and whether the user agreed. Give every file as an absolute path on its own line.

## Tools

- `record.read`
- `record.edit`
- `record.write_decision`
- `version.save`
- `flow.advance`
- `flow.loop_back`
