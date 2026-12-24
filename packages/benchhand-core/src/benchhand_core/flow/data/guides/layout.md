<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Layout

Goal: Turn the chosen variant into a layout of subassemblies, interfaces, joints with their limits and a skeleton of the bill of materials, and take that layout through the layout freeze, so that the later stages build on interfaces that stay fixed.

The lead does this stage itself, as one unit, and asks no analyst or designer for it. Do not detail parts here: fits, fasteners, fillets and tolerances belong to the detail stage. The parts stage may start provisionally, once the provisional gate passes. Its inputs, the interfaces, are not frozen until the human gate passes, so treat them as open until then.

## Steps

1. Read the record with `record.read`: the approved use case, the requirements, the recorded selection, the chosen variant and the interfaces.
2. Call `layout.from_concept` once, with the chosen variant named. It builds the layout skeleton from the checked handoff, and it does not work before the variant gate has passed. Each value it infers is a bounded assumption. The skeleton can never be frozen as it is.
3. Define the subassemblies, the interfaces, the joints with their limits and the skeleton of the bill of materials. Record each part with `record.add_part`, each interface with `record.add_interface` and each row with `record.add_bom_row`. Take every fact from the requirements, the concept or the user. Mark what you do not know as unknown, and do not fill it in.
4. Lay out each clearance at its required minimum plus the margin: the margin of the interface, else the margin of the project, which is 0.1 mm when the project sets none. A 0.5 mm minimum is laid out at 0.6 mm. A measured clearance at or above the minimum but inside the margin is a warning, never a failure. Below the minimum it fails.
5. List every assumption that `layout.from_concept` wrote, and every value you changed. The user accepts or edits each assumption at the layout freeze.
6. Build one version and run its fast checks with `checks.run`, cheapest first: the validation, the build, the form check, the static check of the changed pairs, the renders and, once a joint moves, the default motion render. Stop at the first blocking failure. Fix the cause and build a new version. Never start the full check on a failed version.
7. When every fast check of the version passed, call `flow.guide` to see what each condition of the move out of this stage says, and tell the user what is still missing. The conditions only warn, and nothing is approved, frozen or released.
8. Build the same version with `model.build`. While it runs, prepare the summary for the user: the layout with its interfaces, the skeleton of the bill of materials, the default motion render, the check results, the open findings, the assumptions and the unproved intervals of the sweep.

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

## The layout freeze gate

The layout freeze gate runs in three steps: the provisional gate, the full check and the human gate. It commits the approach, so its human step always asks the user, in every approval mode. It opens its human step only after the full check passed and the previous human gate passed.

When the sweep left intervals between its samples unproved, the gate stays pending until a finer sweep clears them or the user explicitly accepts them on the same version. Ask the user which: accept the intervals, or run a finer sweep. Only after the user has answered, act on the answer. To accept, record a design decision on the same version that accepts the unproved intervals, with the user's words. The flow finds that decision in the record and supplies its citation itself, so do not put it in the approval. To run a finer sweep, run only the full check again on the same version and show the gate again. If the question is cancelled or unanswered, keep the gate open, leave the stage unchanged and stop.

The layout commits the approach, so only the project owner's own agreement in chat counts. Show the user the summary before you move on, and ask whether the layout is right. A preview, a passing check or an agent verdict is not the user's agreement, and the conditions of a move only warn. When the user wants a change, make it, save a new version and build it again. When the work of an earlier stage has to change, call `flow.loop_back` with that stage and the reason: it records the reason as a proposed decision, which the user approves with `record.approve_decision`. Otherwise call `flow.advance` to move on.

A failing check, or a change that the user names, sends the work back: fix it, save a new version and build it again. When the change belongs to an earlier stage, call `flow.loop_back` with that stage and the user's words as the reason.

Report the version, the interfaces and the joints with their limits, the assumptions that wait for the user, the unproved intervals, and whether the gate is pending or passed. Give every file as an absolute path on its own line.

## Tools

- `record.read`
- `layout.from_concept`
- `record.add_part`
- `record.add_interface`
- `record.add_bom_row`
- `checks.run`
- `record.write_decision`
- `flow.advance`
- `flow.loop_back`
