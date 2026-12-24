<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Design freeze

Goal: Freeze one reconciled version of the design, after the user has seen the design, its analyses and its record and has approved it.

The lead does this stage itself. The design freeze always asks the user. A policy that lets other gates go ahead without asking never applies to it.

## Steps

1. Read the record with `record.read`. Confirm that the human gate of every earlier stage passed, that every critique finding has a disposition, and that the built version is the one that the fixes produced.
2. Validate the project. Every blocking finding and every required unknown stays unresolved until applicable evidence resolves it. A ledger status word is no evidence.
3. Confirm that each custom-made part has complete manufacturing outputs. Tell the user of each part with an output that is missing or stale.
4. Save the version with `version.save` and build it with `model.build`, so that its save and build checks run on it: the bill of materials, the fits and stack-ups, the full sweep, the drawings and the finite-element cases. Never freeze on a changed-only check or a smoke sweep. Never claim a result of an earlier version for this one.
5. Call `flow.guide` to see what the move to the release still needs. Present the reconciled design, the analyses, the record, the findings with their dispositions, the open unknowns and the version. Give every file as an absolute path on its own line.
6. Ask the user whether the design is ready for release. Only after the user agrees, call `flow.advance` to move to the release. Nothing is frozen: the release approval is the one step that waits for the user.

Only the user's explicit approval opens the way past this gate. Never take approval from silence, a preview, a passing check, a successful build, an agent verdict or a release file. If the question is cancelled or unanswered, that is no consent. Write the open questions and the proposed assumptions in the summary, keep the gate open, leave the stage unchanged, say that work waits for the user, and stop. Never record an assumption as an approval.

After the freeze, a change reopens only the affected parts and their dependents, and keeps the evidence of the rest. Build a new version and show it to the user again before another release.

```yaml https://benchhand.dev/contracts/record/decision.schema.json
id: DR-040
kind: gate
title: Design freeze of v3, on the manifest the user saw
date: "2026-11-27"
status: approved
gate: design_freeze
stage: design_freeze
version: v3
approval:
  channel: chat
  by: the user
  quote: Freeze v3.
  manifest_sha256: 0c4f2a9e7d3b1c5a8f6e2d4b9a7c3e1f5d8b2a6c4e9f1d3b7a5c8e2f4d6b9a1c
```

Report the version, and whether the user agreed.

## Tools

- `record.read`
- `version.save`
- `flow.advance`
- `flow.loop_back`
