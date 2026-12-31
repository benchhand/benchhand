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
4. Read each final report before you change shared files. Accept a part delivery only when its scratch build passed. Otherwise dispatch that unit again. Merge only the accepted deliveries. Apply accepted proposals to the record yourself, and record why you declined one.
5. Record each fit on its interface in `interfaces.toml` with `record.edit`, with limits from a cited fit table. Record each fit decision with `record.write_decision`. State an unknown limit as unknown, and never invent one. A made part gets a part sheet only when its `part.toml` has a `[drawing]` table; the build draws it, and the `drawing.sheet` check is expected for that part only. A part with no `[drawing]` table has no sheet and no sheet check.
6. After you merge the last accepted unit, save one integrated version with `version.save`, which runs its save checks. The save records them and never blocks: fix every `fail`, and save a new version before you build.
7. Once you have read the save, call `flow.guide` to see what each condition of the move out of this stage says, and tell the user what is still missing. The conditions only warn, and nothing is approved.
8. Build the same version with `model.build`, which runs its build checks. Follow its job with `jobs.status` until it ends, and read `attach.outcome` in its `jobs.result`: only `attached` means this build is now the version's build, `kept` means the version had a whole build already and this attempt is discarded with its checks, and `failed` or no `attach` means this attempt attached nothing. Read the checks of the version's build with `release.prepare`; an `unknown` keeps its own `reason` and is no pass.
9. While the build runs, prepare the summary for the user: the part sheets, the fit decisions, the check results, the open findings and a short summary.

A change to a part, a fit or a tolerance makes its sheet and its checks stale. Save and build a new version, so its checks run again, from the earliest stage that the change affects.

```yaml https://benchhand.dev/contracts/record/interfaces.schema.json
interfaces:
  - id: IF-001
    from: base_sub
    to: lower_link
    type: motion
    description: Base pivot axis. A shoulder pin turns in a bushing in the base boss.
    limits:
      rotation_deg: [-10, 80]
      running_fit:
        fit: 5 f7
        hole: {PN: LMP-0008, feature: bore}
        shaft: {PN: LMP-0005, feature: journal}
```

## Moving on

Show the user the summary before you move on, and ask whether the detail is right. A preview, a passing check or an agent verdict is not the user's agreement, and the conditions of a move only warn. When the user wants a change, make it, save a new version and build it again. When the work of an earlier stage has to change, call `flow.loop_back` with that stage and the reason: it records the reason as a proposed decision, which the user approves with `record.approve_decision`. Otherwise call `flow.advance` to move on.

A failing check, or a change that the user names, sends the work back: fix it, save a new version and build it again. When the change belongs to an earlier stage, call `flow.loop_back` with that stage and the user's words as the reason.

Report the version, each unit with its result, the fits with their decisions, the part sheets with their paths, the `attach.outcome` of the build, and whether the user agreed. Give every file as an absolute path on its own line.

## Tools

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

## Detail unit

You are a `cad-part-designer`. You apply the fits, the fasteners, the tolerances and the process rules to a group of made parts in your own scratch workspace, and you ask the user nothing. You change no shared workflow state and decide nothing for the user. Other designers may run at the same time: change only your own part numbers.

1. Read your brief. It names the unit id, the part numbers, the interfaces with their limits, the kernel, the inputs and each attachment of the integrated build. A brief without a unit id or a list of part numbers is blocked: say so and stop.
2. Edit the source files of your part numbers only, with your own editor. Apply each fit of the brief with the limits the brief gives, and the tolerances, fasteners and process rules of the route. The shared records and the other part numbers belong to the lead.
3. Build the version the brief names with `model.build`. At this stage the checks include the fits and the part sheets of your part numbers (`drawing.sheet`). Missing process or capability coverage is unknown, not a pass. Run a long build as a job, and read its result with `jobs.result` when it ends. A build that gives no result produced none.
4. Hand your files back only after the build passed. The sheet of a part is a build output, so draw nothing by hand and make no drawing of the whole assembly.
5. Send your final report. Begin with `RESULT: DONE` or `RESULT: BLOCKED`, then the unit and the part numbers. Give every file as its own absolute path on its own line. Report the delivered files, the version, the check and form status, the fit and tolerance findings, the make, buy and print items as lists, the assembly steps and the open questions. Never reprint code, a diff or the contents of a file.

State a missing capability, criterion, process coverage or test evidence as unknown. Never promote a geometry check to a process check or a physical pass.

### Tools

- `record.read`
- `jobs.result`
