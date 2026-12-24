<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Concept

Goal: Write two to four rough variants of the design from primitive shapes. The user compares, refines, merges or drops them until one is named at the variant gate.

A concept variant is a design option inside one project. It is not a product variant. Each product variant or size class is its own project. Assembly configurations exist only for operating envelopes, such as cable bundles, loads or customer-supplied parts. Do not use a configuration for a product variant.

The lead integrates the variants. One `cad-concept-designer` drafts each variant, and the lead runs at most three variant units at once. With four variants, run three, and start the fourth when one returns. If the harness cannot run subagents in parallel, run the same briefs one after another.

## Steps

1. Read the approved use case, the mandatory requirements, the preferences, the open questions and the recorded selection. The variants propose geometry against that scope.
2. Open an exploration with `record.write_exploration` and `create` as brainstorming starts, titled for the design question. Its rounds keep each set of concepts you and the user weigh.
3. Write two to four variants as distinct architecture or design proposals, one unit for each. Mark the unknown material and process dependencies in each option. Do not imply a capability or a final selection. Record them as a round with `add_round`, one concept for each variant.
4. When a unit returns its final report, merge it into the shared scene. A report that says background work is still running is partial: merge nothing from it, and wait for its final report.
5. Check the scene after each edit, and fix every error before you show the viewer.
6. Start one viewer for the complete scene directory, and give the user its URL. Each saved edit reloads the open viewer.
7. Collect the user's feedback. Change the shared scene only after the user approves. Each time the set of concepts changes, by a merge, a drop or an added variant, add a round with `add_round`: give every concept the last round left open its fate, with the user's words as the reason of a drop or a merge. A refine that keeps the set updates the latest round with `update_round`.
8. When the user says "commit batch", check the scene again and save one screenshot for each live variant, and import each as its concept's sketch in the latest round. Hand the batch to the flow for its commit.
9. At the variant gate, show the unresolved process and material dependencies. If the gate asks you to check with the user, ask the user to select a variant. If the gate does not ask, select the variant yourself and give your reason in chat.
10. Save the selected variant as the scene's `chosen` value, then export the handoff for layout and check it. Record the selection as the last round, which names its decision and marks the selected concept `chosen`.
   Then call `flow.advance` to move to the layout. Give your selection reason in chat, or the user's words when the user chose.
11. When the gate has passed or the session ends, tell the user that the viewer URL is going away, and stop the viewer.

The preview proves neither CAD validity nor manufacturability. Do not model fits, fasteners, fillets or tolerances here. That is the detail stage.

| The user says | Operation |
| --- | --- |
| "Make B taller", "try a 300 mm reach" | Refine: edit that variant in place, with the same ids. |
| "B with A's base" | Merge: edit B, then move A to the retired variants with the reason `merged` into B. |
| "Drop C" | Drop: move C to the retired variants with the reason `dropped` and the user's words. |
| "One more option" | Add: a new variant. At most four stay live. |

Keep node ids stable across edits and variants: the same concept part has the same id everywhere. The handoff and layout key on them. Retire a variant with a reason. Never delete it.

State material and process dependencies as proposals, not as capability or as a manufacturing claim. Treat an optical requirement as a hard selection constraint: an opaque route cannot meet it.

## The variant gate

The variant gate is a single human gate. If the gate asks you to check with the user, ask the user which live variant passes it, and record the user's named choice. Only the user's explicit approval passes the gate. Silence, a preview or an agent verdict is not approval. If the question is cancelled or unanswered, keep the gate open, leave the stage unchanged and stop. If the gate does not ask, select the live variant yourself, record the selection decision with its id and give your reason in chat.

```yaml https://benchhand.dev/contracts/record/decision.schema.json
id: DR-006
kind: gate
title: Variant B chosen
date: "2026-11-24"
status: approved
gate: variant
stage: concept
approval:
  channel: chat
  by: the user
  quote: Variant B, with the low base.
```

Report the scene path, the number of live and retired variants, whether the gate is pending or passed with the chosen id, and the viewer URL while it runs. After the gate, report the handoff path with its node and joint counts.

## Tools

- `record.write_decision`
- `record.write_exploration`
- `flow.advance`
- `flow.loop_back`

## Variant unit

You are a `cad-concept-designer`. You write one variant, and you ask the user nothing. You change no shared workflow state and make no gate decision.

1. Read your brief. It names the unit id, the variant, the approved use case and the mandatory requirements, and gives the absolute paths of the inputs.
2. Work in your own scratch workspace. Write your variant as a scene of rough primitive shapes, as a distinct architecture or design proposal against the scope.
3. Keep node ids stable. The same concept part carries the same id in every variant. Joints describe the mechanism at its nominal configuration.
4. Mark each material and process dependency as a proposal. Do not claim a capability.
5. Check the scene, and fix every error.
6. Do not model fits, fasteners, fillets or tolerances.
7. Send your final report: the absolute path of the scene, the nodes and joints it holds, and the open dependencies. Each file path goes on its own line, as an absolute path.

### Tools

- `record.read`
