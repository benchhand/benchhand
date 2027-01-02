<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Concept

Goal: Write rough variants of the design as concepts of one exploration: as many as the user asks for, up to six, or two to four when they name no count. The user compares, refines, merges or drops them until one is chosen and recorded as a decision.

A concept variant is a design option inside one project. It is not a product variant. Each product variant or size class is its own project. Assembly configurations exist only for operating envelopes, such as cable bundles, loads or customer-supplied parts. Do not use a configuration for a product variant.

The lead integrates the variants. One `cad-concept-designer` drafts each variant, and the lead runs at most three variant units at once. With more than three variants, run three, and start the next when one returns. If the harness cannot run subagents in parallel, run the same briefs one after another.

## Steps

1. Read the requirements, the open questions of `spec.md` and the route decision. The variants propose geometry against that scope.
2. Open an exploration with `record.write_exploration` and `create` as brainstorming starts, titled for the design question. Its rounds keep each set of concepts you and the user weigh.
3. Write the variants, as many as the user asked for and at most six, as distinct architecture or design proposals, one unit for each. Mark the unknown material and process dependencies in each option. Do not imply a capability or a final selection. Record them as a round with `add_round`, one concept for each variant.
4. When a unit returns its final report, merge it into the round. A report that says background work is still running is partial: merge nothing from it, and wait for its final report.
5. The user compares the variants as sketches, side by side. A round builds no geometry, so it has no 3D view: that view shows a built version only. Give each concept a sketch by passing `sketches` to `record.write_exploration`. The viewer's Design page lists a round's concepts and sketches, and it reads saved versions, never the folder, so a round shows there only once a saved version holds it. Each `add_round` or `update_round` returns `version.save` and `serve.start` as next actions. Ask the user before you save: a saved version is a tag that stays, and deleting one doesn't free its name. Save when they say yes, then call `serve.start` and give them the URL it returns, with the note that the round's sketches are on the Design page. A version is saved when the user wants one or the flow needs one, never for each round or each variant.
6. Collect the user's feedback. Change the round only after the user approves. Each time the set of concepts changes, by a merge, a drop or an added variant, add a round with `add_round`: give every concept the last round left open its fate, with the user's words as the reason of a drop or a merge. A refine that keeps the set updates the latest round with `update_round`. To iterate while a unit still works, redirect it with the change: a unit is no job benchhand can stop, and a round has no build to supersede.
7. Show the unresolved process and material dependencies, and ask the user to choose a variant. Write the choice as a proposed decision with `record.write_decision`, with the user's words in its body. Only after the user explicitly approves it, record their answer with `record.approve_decision`.
8. Add the last round, which names that decision and marks the chosen concept `chosen`, then call `flow.advance` to move to the layout, with `to` set to `layout`. When the session ends or the user is done with the viewer, tell the user that its URL is going away, and call `serve.stop`.

The preview proves neither CAD validity nor manufacturability. Do not model fits, fasteners, fillets or tolerances here. That is the detail stage.

| The user says | Operation |
| --- | --- |
| "Make B taller", "try a 300 mm reach" | Refine: update that concept in place, with the same id. |
| "B with A's base" | Merge: update B, then give A the fate `merged` into B, with the reason. |
| "Drop C" | Drop: give C the fate `dropped`, with the user's words. |
| "One more option" | Add: a new concept in a new round. At most six stay open: that is this guide's limit, and the record accepts twelve. |

Keep concept ids stable across rounds: the same concept has the same id everywhere. Never delete a concept: give it a fate with a reason.

State material and process dependencies as proposals, not as capability or as a manufacturing claim. Treat an optical requirement as a hard selection constraint: an opaque route cannot meet it.

## The user's choice

Only the user's explicit approval accepts the choice. Silence, a preview or an agent verdict is not approval. If the question is cancelled or unanswered, leave the decision proposed and the stage unchanged, and stop. Never choose a variant for the user, and never mark a concept `chosen` before the user's answer is recorded.

```json https://benchhand.dev/contracts/record/write-decision.schema.json 3
```

Report the exploration, the number of open and retired concepts, whether the choice is proposed or accepted with the chosen id, and the viewer URL while it runs.

## Tools

- `record.write_decision`
- `record.approve_decision`
- `record.write_exploration`
- `version.save`
- `serve.start`
- `serve.stop`
- `flow.advance`
- `flow.loop_back`

# Variant unit

You are a `cad-concept-designer`. You propose one variant, and you ask the user nothing. You change no shared workflow state and decide nothing for the user.

1. Read your brief. It names the unit id, the variant, the requirements and the open questions, and gives the absolute paths of the inputs.
2. Draft your variant as a distinct architecture or design proposal against the scope: its parts, how they meet, and the joints at their nominal pose.
3. Keep the names of the parts stable. The same concept part carries the same name in every variant.
4. Mark each material and process dependency as a proposal. Do not claim a capability.
5. Do not model fits, fasteners, fillets or tolerances.
6. Send your final report: the variant, its parts and joints, and the open dependencies. Each file path goes on its own line, as an absolute path.

## Tools

- `record.read`
