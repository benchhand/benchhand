<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Design freeze

Goal: Freeze one reconciled, sealed version of the design with the evidence digest it rests on, after the user has seen the design, its analyses and its record and has approved it.

The lead does this stage itself. The design freeze is a single human gate, and it always asks the user. It binds the exact bytes of the sealed version and of its evidence. A policy that lets other gates go ahead without asking never applies to it.

## Steps

1. Read the record with `record.read`. Confirm that the human gate of every earlier stage passed, that every critique finding has a disposition, and that the built version is the one that the fixes produced.
2. Validate the project. Every blocking finding and every required unknown stays unresolved until applicable evidence resolves it. A ledger status word is no evidence. An unknown material or process selection blocks the freeze, as does any other blocking unknown.
3. Confirm that each custom-made part has complete manufacturing outputs. A part with an output that is missing or stale blocks the freeze.
4. Run again the checks whose results are stale, with `checks.run`: the bill of materials, the fits and stack-ups, the full sweep, the drawings and the finite-element cases. Never freeze on a changed-only check, a smoke sweep or a provisional gate. Never claim a result of an earlier version for this one.
5. Seal the version with `version.seal`. Seal before you digest: the evidence digest refuses a version that is not sealed, and without a named version it takes the latest seal, which may be another one. The sealed manifest is what the user approves, and the approval carries its hash.
6. Bind the required evidence to that exact seal. Run the evidence check and the recheck stamp with `checks.run`, naming the sealed version, and accept all the required evidence. A refusal of the evidence assessment refuses the freeze.
7. Compute the evidence digest with `evidence.digest`, naming the same sealed version, and never leave the version out. The freeze records the digest beside the hash of the sealed manifest.
8. Read the gate with `flow.gate_packet`. Present the reconciled design, the analyses, the record, the findings with their dispositions, the open unknowns and the sealed manifest. Give every file as an absolute path on its own line. The gate lists the migrated decisions that the user's approval confirms, and it refuses the freeze until they are confirmed.
9. Ask the user to approve the freeze of the sealed version. Only after the user explicitly approves, call `flow.transition` with the approval: the channel, who approved and their words. The transition records the gate decision and the freeze itself.

Only the user's explicit approval opens the way past this gate. Never take approval from silence, a preview, a passing check, a successful build, an agent verdict or a release file. If the question is cancelled or unanswered, that is no consent. Write the open questions and the proposed assumptions in the summary, keep the gate open, leave the stage unchanged, say that work waits for the user, and stop. Never record an assumption as an approval.

After the freeze, a change reopens only the affected parts and their dependents, and keeps the evidence of the rest. Build a new version and freeze its sealed manifest again before another release.

```yaml https://benchhand.github.io/benchhand/contracts/record/decision.schema.json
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

Report the version, the digest, the sealed manifest, and whether the gate is pending or passed.

## Tools

- `record.read`
- `checks.run`
- `evidence.digest`
- `version.seal`
- `flow.gate_packet`
- `flow.transition`
