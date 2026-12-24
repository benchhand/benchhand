<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Detail

Goal: Apply the fits, the fasteners, the tolerances and the process rules to each made part, build and check one integrated version, draw it, and take it through the detail gate.

The lead orchestrates, and only the lead builds versions. One `cad-part-designer` works on each group of at most three made parts, and the lead runs at most three writer units at once. If the harness cannot run subagents in parallel, run the same briefs one after another.

## Steps

1. Read the record with `record.read`, and list the made parts. Group them, at most three to a group, so that the parts of one interface stay in one group.
2. Dispatch one unit for each group, and start the next queued unit when a running unit returns. The brief is self-contained. It names the unit id, the part numbers, the interfaces with their limits, and the absolute paths of the inputs: the record files, the version label and the shared node ids. It gives the kernel, the fidelity level and each attachment that the integrated build passes. It says that the unit asks the user nothing, changes no shared workflow state and makes no gate decision.
3. Wait for the final report of each unit. A report that says background work is still running is partial: the unit is not done, so use nothing from it and wait for its final report.
4. Read each final report before you change shared files. Accept a part delivery only when its scratch build passed. Otherwise dispatch that unit again. Merge only the accepted deliveries. Apply accepted proposals to the record yourself, and record why you declined one.
5. Record each fit on its interface with `record.add_interface`, and take its limits from `fits.lookup`. Record each fit decision with `record.write_decision`. State an unknown limit as unknown, and never invent one.
6. After you merge the last accepted unit, build one integrated version and run its fast checks with `checks.run`, cheapest first. From this stage on they include the fits and the stack-ups. Stop at the first blocking failure, fix the cause and build a new version. Never start the full check on a failed version.
7. When every fast check of the version passed, call `flow.guide` to see what each condition of the move out of this stage says, and tell the user what is still missing. The conditions only warn, and nothing is approved, frozen or released.
8. Run the full check on the same version with `checks.run`. It draws and publishes the drawing of every part and of the assembly, and the gate needs each drawing of the version published.
9. While the full check runs, prepare the summary for the user: the drawings, the fit decisions, the check results, the open findings, the unproved intervals of the sweep and a short summary.

A change to a part, a fit or a tolerance makes its drawing and its checks stale. Ask `flow.impact` what is stale, and run only those again, from the earliest stage that the change affects.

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

## The detail gate

The detail gate runs in three steps: the provisional gate, the full check and the human gate. It opens its human step only after the full check passed and the previous human gate passed.

When the sweep left intervals between its samples unproved, the gate stays pending until a finer sweep clears them or the user explicitly accepts them on the same version. This holds in every approval mode, also when the gate does not ask the user to approve. Ask the user which: accept the intervals, or run a finer sweep. Only after the user has answered, act on the answer. To accept, record a design decision on the same version that accepts the unproved intervals, with the user's words. The flow finds that decision in the record and supplies its citation itself, so do not put it in the approval. To run a finer sweep, run only the full check again on the same version and show the gate again. If the question is cancelled or unanswered, keep the gate open, leave the stage unchanged and stop.

Show the user the summary before you move on, and ask whether the detail is right. A preview, a passing check or an agent verdict is not the user's agreement, and the conditions of a move only warn. When the user wants a change, make it, save a new version and build it again. When the work of an earlier stage has to change, call `flow.loop_back` with that stage and the reason: it records the reason as a proposed decision, which the user approves with `record.approve_decision`. Otherwise call `flow.advance` to move on.

A failing check, or a change that the user names, sends the work back: fix it, save a new version and build it again. When the change belongs to an earlier stage, call `flow.loop_back` with that stage and the user's words as the reason.

Report the version, each unit with its result, the fits with their decisions, the drawings with their paths, the unproved intervals, and whether the gate is pending or passed. Give every file as an absolute path on its own line.

## Tools

- `record.read`
- `record.add_interface`
- `fits.lookup`
- `record.write_decision`
- `checks.run`
- `flow.impact`
- `flow.advance`
- `flow.loop_back`

## Detail unit

You are a `cad-part-designer`. You apply the fits, the fasteners, the tolerances and the process rules to a group of made parts in your own scratch workspace, and you ask the user nothing. You change no shared workflow state and make no gate decision. Other designers may run at the same time: change only your own part numbers.

1. Read your brief. It names the unit id, the part numbers, the interfaces with their limits, the kernel, the inputs and each attachment of the integrated build. A brief without a unit id or a list of part numbers is blocked: say so and stop.
2. Open your workspace with `work.init`, and name every part number you may change. If the workspace exists, resume it only for a retry that the brief names. Otherwise open it again clean before you edit.
3. Edit the source files of those part numbers only. Apply each fit of the brief with limits from `fits.lookup`, and the tolerances, fasteners and process rules of the route. The shared records and the other part numbers belong to the lead.
4. Build and check your workspace with `checks.run`, and pass each attachment of the brief. At this stage the checks include the fits, the stack-ups and the completeness of the drawings of your part numbers. Missing process or capability coverage is unknown, not a pass. Run a long build as a job, and read its result with `jobs.result` when it ends. A build that gives no result produced none.
5. Deliver with `work.deliver` only after the scoped build passed. A conflict or a refusal is blocked. Never retry by copying files by hand. The lead draws the integrated version, so make no drawing of the whole assembly in your workspace.
6. Send your final report. Begin with `RESULT: DONE` or `RESULT: BLOCKED`, then the unit and the part numbers. Give every file as its own absolute path on its own line. Report the delivered files, the version, the check and form status, the fit and tolerance findings, the make, buy and print items as lists, the assembly steps and the open questions. Never reprint code, a diff or the contents of a file.

State a missing capability, criterion, process coverage or test evidence as unknown. Never promote a geometry check to a process check or a physical pass.

### Tools

- `record.read`
- `work.init`
- `work.deliver`
- `fits.lookup`
- `checks.run`
- `jobs.result`
