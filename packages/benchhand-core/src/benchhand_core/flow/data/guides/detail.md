<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Detail

Goal: Apply the fits, the fasteners, the tolerances and the process rules to each made part, build and check one integrated version with the part sheets it plans, and show it to the user.

The lead orchestrates, and only the lead builds versions. One `cad-part-designer` works on each group of at most three made parts, and the lead runs at most three writer units at once. If the harness cannot run subagents in parallel, run the same briefs one after another.

## Steps

1. Read the record with `record.read`, and list the made parts. Group them, at most three to a group, so that the parts of one interface stay in one group.
2. Dispatch one unit for each group, and start the next queued unit when a running unit returns. The brief is self-contained. It names the unit id, the part numbers, the interfaces with their limits, and the absolute paths of the inputs: the record files, the version label and the shared node ids. It gives the kernel. It says that the unit asks the user nothing, changes no shared workflow state and decides nothing for the user.
3. Wait for the final report of each unit. A report that says background work is still running is partial: the unit is not done, so use nothing from it and wait for its final report.
4. Read each final report before you change shared files. A delivery is an unverified proposal: the unit built nothing, and a build of the version its brief named doesn't hold its edits, so that build is no evidence for them. Merge the deliveries you accept as proposals, and dispatch a unit again when its report is incomplete. Apply accepted proposals to the record yourself, and record why you declined one.
5. Record each fit on its interface in `interfaces.toml` with `record.edit`, with limits from a cited fit table. Record each fit decision with `record.write_decision`. State an unknown limit as unknown, and never invent one. A `[drawing]` table in a made part's `part.toml` requests a part sheet, and only such a part can get a sheet or a `drawing.sheet` check. A request isn't a sheet: without the project's part-sheet defaults, the `[drawing]` table of `benchhand.toml`, the build plans no sheet and the part's `drawing.sheet` reads `unknown` with `drawing.unsupported`. Read whether a part got its sheet from its `drawing.sheet` result, never from its table. A part with no `[drawing]` table has no sheet and no sheet check.
6. After you merge the last proposal, save one integrated version with `version.save`, which runs its save checks. A `fail` refuses the save with `save.checks_failed` and its findings: fix each one and save again before you build.
7. Once you have read the save, call `flow.guide` to see what each condition of the move out of this stage says, and tell the user what is still missing. The conditions only warn, and nothing is approved.
8. Build the same version with `model.build`, which runs its build checks. Follow its job with `jobs.status` until it ends, check that the payload's `version` is the one `version.save` returned, and read `attach.outcome` in its `jobs.result`: only `attached` means this build is now the version's build, `kept` means the version had a whole build already and this attempt is discarded with its checks, and `failed` or no `attach` means this attempt attached nothing. Read the checks of the version's build with `release.prepare`, as its note says: a covered `unknown` keeps its `reasons` and is no pass. A delivery is accepted only when the version that holds it has a build, attached now or kept, whose checks show no defect in the unit's parts; otherwise fix the cause or dispatch the unit again, and save a new version.
9. While the build runs, prepare the summary for the user: the part sheets the build planned, the fit decisions, the check results, the open findings and a short summary.

A change to a part, a fit or a tolerance makes its sheet and its checks stale. Save and build a new version, so its checks run again, from the earliest stage that the change affects. To iterate, stay in this stage: edit, save a new version and build it. That build supersedes the older version's running build, and the stage's conditions read the new version. When the user wants a running build stopped now, call `jobs.cancel` with its `job_id` before you edit. Call `flow.loop_back` only when an earlier stage's work changes.

```toml https://benchhand.dev/contracts/project/interfaces.schema.json
```

## Moving on

Show the user the summary before you move on, and ask whether the detail is right. A preview, a passing check or an agent verdict is not the user's agreement, and the conditions of a move only warn. When the user wants a change, make it, save a new version and build it again. When the work of an earlier stage has to change, call `flow.loop_back` with that stage and the reason: it records the reason as a proposed decision, which the user approves with `record.approve_decision`. Otherwise call `flow.advance` to move on, with `to` set to `bom`.

A failing check, or a change that the user names, sends the work back: fix it, save a new version and build it again. When the change belongs to an earlier stage, call `flow.loop_back` with that stage and the user's words as the reason.

Report the version, each unit with its result, the fits with their decisions, the part sheets with their paths, the `attach.outcome` of the build, and whether the user agreed. Give every file as an absolute path on its own line.

## Tools

- `record.read`
- `record.edit`
- `record.write_decision`
- `version.save`
- `model.build`
- `jobs.cancel`
- `jobs.status`
- `jobs.result`
- `release.prepare`
- `result.retrieve`
- `record.approve_decision`
- `flow.advance`
- `flow.loop_back`

# Detail unit

You are a `cad-part-designer`. You apply the fits, the fasteners, the tolerances and the process rules to a group of made parts in your own scratch workspace, and you ask the user nothing. You change no shared workflow state and decide nothing for the user. Other designers may run at the same time: change only your own part numbers.

1. Read your brief. It names the unit id, the part numbers, the interfaces with their limits, the kernel, the inputs and each attachment of the integrated build. A brief without a unit id or a list of part numbers is blocked: say so and stop.
2. Edit the source files of your part numbers only, with your own editor. Apply each fit of the brief with the limits the brief gives, and the tolerances, fasteners and process rules of the route. The shared records and the other part numbers belong to the lead.
3. Your files are a proposal that no saved version holds yet. `model.build` builds a saved version from its commit, never the files as they are now, so no build you could run shows your edits, their fits or their part sheets. Build nothing, and claim no build, check result, sheet or `attach.outcome` for them. The lead saves the integrated version, builds it and judges your proposal on that build. The sheet of a part is a build output, so draw nothing by hand and make no drawing of the whole assembly.
4. Send your final report. Begin with `RESULT: DONE` or `RESULT: BLOCKED`, then the unit and the part numbers. Give every file as its own absolute path on its own line. Report the files as an unverified proposal, the version the brief named as your starting point, what you checked yourself and how, the fit and tolerance findings, the make, buy and print items as lists, the assembly steps and the open questions. Never reprint code, a diff or the contents of a file.

State a missing capability, criterion, process coverage or test evidence as unknown. Never promote a geometry check to a process check or a physical pass.

## Tools

- `record.read`
