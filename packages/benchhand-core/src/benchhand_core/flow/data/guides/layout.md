<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Layout

Goal: Turn the chosen variant into a layout of subassemblies, placed parts, joints with their limits and interfaces, and agree that layout with the user, so that the later stages build on interfaces that stay fixed.

The lead does this stage itself, as one unit, and asks no analyst or designer for it. Do not detail parts here: fits, fasteners, fillets and tolerances belong to the detail stage. The interfaces stay open until the user agrees to the layout.

## Steps

1. Read the record with `record.read`: the brief `spec.md`, the requirements, the route decision, the exploration with the chosen variant and the interfaces.
2. Write the layout in the record's files. `assembly.toml` places each part once as an occurrence, groups them in subassemblies and gives each joint its type, axis, origin, nominal and range. Each part gets a folder `parts/<PN>/` with its `part.toml`. Create a file that doesn't exist yet with your own editor, since `record.edit` changes only a file that exists, and change the others with `record.edit`. Take every fact from the requirements, the concept or the user. Mark what you do not know as unknown, and do not fill it in.
3. Record each interface in `interfaces.toml` with its two ends, and its intended `clearance_mm` when it has one. A fit and a clearance are declared and no save check assesses them, so write a minimum clearance that matters as a requirement with its criteria.
4. List every assumption you made, and every value you changed. The user accepts or edits each assumption before the layout is agreed.
5. Save one version with `version.save`, which runs its save checks. A `fail` refuses the save with `save.checks_failed` and names the defect to fix; read each check of a saved version too: an `unknown` keeps its own `reason`, such as `part.sourcing_unresolved`, and a pair that reads `unknown` is not a pass.
6. Once you have read the save, call `flow.guide` to see what each condition of the move out of this stage says, and tell the user what is still missing. The conditions only warn, and nothing is approved.
7. Build the same version with `model.build`. Follow its job with `jobs.status` until it ends, then read `attach.outcome` in its `jobs.result`: only `attached` means this build is now the version's build, `kept` means the version had a whole build already and this attempt is discarded with its checks, and `failed` means this attempt attached nothing. Read the checks of the version's build with `release.prepare`. While the build runs, prepare the summary for the user: the layout with its interfaces and joints, the check results with their reasons, the open findings and the assumptions.

A change to the layout makes the earlier checks stale. Save and build a new version, so its checks run again. To iterate, stay in this stage: edit, save a new version and build it. That build supersedes the older version's running build, and the stage's conditions read the new version. When the user wants a running build stopped now, call `jobs.cancel` with its `job_id` before you edit. Call `flow.loop_back` only when an earlier stage's work changes.

```toml https://benchhand.dev/contracts/project/assembly.schema.json
```

## Moving on

The layout commits the approach, so only the project owner's own agreement in chat counts. Show the user the summary before you move on, and ask whether the layout is right. A preview, a passing check or an agent verdict is not the user's agreement, and the conditions of a move only warn. When the user wants a change, make it, save a new version and build it again. When the work of an earlier stage has to change, call `flow.loop_back` with that stage and the reason: it records the reason as a proposed decision, which the user approves with `record.approve_decision`. Otherwise call `flow.advance` to move on, with `to` set to `parts`.

A failing check, or a change that the user names, sends the work back: fix it, save a new version and build it again.

Report the version, the interfaces and the joints with their limits, the assumptions that wait for the user, the `attach.outcome` of the build, and whether the user agreed. Give every file as an absolute path on its own line.

## Tools

- `record.read`
- `record.edit`
- `version.save`
- `model.build`
- `jobs.cancel`
- `jobs.status`
- `jobs.result`
- `release.prepare`
- `result.retrieve`
- `record.write_decision`
- `record.approve_decision`
- `flow.advance`
- `flow.loop_back`
