<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Layout

Goal: Turn the chosen variant into a layout of subassemblies, interfaces, joints with their limits and a skeleton of the bill of materials, and agree that layout with the user, so that the later stages build on interfaces that stay fixed.

The lead does this stage itself, as one unit, and asks no analyst or designer for it. Do not detail parts here: fits, fasteners, fillets and tolerances belong to the detail stage. The interfaces stay open until the user agrees to the layout.

## Steps

1. Read the record with `record.read`: the approved use case, the requirements, the recorded selection, the chosen variant and the interfaces.
2. Define the subassemblies, the interfaces, the joints with their limits and the skeleton of the bill of materials. Record them in the record's files with `record.edit`. Take every fact from the requirements, the concept or the user. Mark what you do not know as unknown, and do not fill it in.
3. Lay out each clearance at its required minimum plus the margin: the margin of the interface, else the margin of the project, which is 0.1 mm when the project sets none. A 0.5 mm minimum is laid out at 0.6 mm. A measured clearance at or above the minimum but inside the margin is a warning, never a failure. Below the minimum it fails.
4. List every assumption you made, and every value you changed. The user accepts or edits each assumption before the layout is agreed.
5. Save one version with `version.save`, which runs its save checks. Stop at the first failing check. Fix the cause and save a new version. Never build a version whose save checks failed.
6. When every save check of the version passed, call `flow.guide` to see what each condition of the move out of this stage says, and tell the user what is still missing. The conditions only warn, and nothing is approved, frozen or released.
7. Build the same version with `model.build`, which runs its build checks. While it runs, prepare the summary for the user: the layout with its interfaces, the skeleton of the bill of materials, the default motion render, the check results, the open findings, the assumptions and the unproved intervals of the sweep.

A change to the layout makes the earlier checks stale. Recheck from the earliest stage that the change affects.

```yaml https://benchhand.dev/contracts/record/assembly.schema.json
subassemblies:
  - id: base_sub
    title: Base subassembly, base plate and pivot boss
    parts: [LMP-0001]
  - id: arm_sub
    title: Arm subassembly, lower link, upper link and head
    parts: [LMP-0002, LMP-0003, LMP-0004]
joints:
  - id: J-001
    type: revolute
    parent: LMP-0001
    child: LMP-0002
    axis: [0, 0, 1]
    origin: [0, 0, 40]
    min: -10
    max: 80
    nominal: 0
```

## Moving on

The layout commits the approach, so only the project owner's own agreement in chat counts. Show the user the summary before you move on, and ask whether the layout is right. A preview, a passing check or an agent verdict is not the user's agreement, and the conditions of a move only warn. When the user wants a change, make it, save a new version and build it again. When the work of an earlier stage has to change, call `flow.loop_back` with that stage and the reason: it records the reason as a proposed decision, which the user approves with `record.approve_decision`. Otherwise call `flow.advance` to move on.

A failing check, or a change that the user names, sends the work back: fix it, save a new version and build it again. When the change belongs to an earlier stage, call `flow.loop_back` with that stage and the user's words as the reason.

Report the version, the interfaces and the joints with their limits, the assumptions that wait for the user, the unproved intervals of the sweep, and whether the user agreed. Give every file as an absolute path on its own line.

## Tools

- `record.read`
- `record.edit`
- `version.save`
- `record.write_decision`
- `flow.advance`
- `flow.loop_back`
