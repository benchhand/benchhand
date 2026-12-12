<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Release

Goal: Show the user the frozen version, the revision letter to issue, its contents and its verification, get the user's approval, and then seal the traceable release package of that frozen version.

The lead does this stage itself. The release gate is a single human gate, and it always asks the user. It sits on no edge: the release step approves it and leaves the stage at release. The release is CAD-only: a STEP AP242 definition, the drawings, the bill of materials, the verification matrix and the documentation. A printed part's 3MF carries geometry, orientation and the material name only. Do not produce slicer, CAM or machine-tool output.

## Steps

1. Read the record with `record.read`. Confirm that the design freeze names the version, the sealed manifest and the evidence digest, and that the previous human gate passed. Release only a frozen, validated version.
2. Choose the revision letter to issue. Never reuse a revision. A different frozen manifest under a revision already issued needs a new revision.
3. Read the gate with `flow.gate_packet`. It shows the release blockers before you ask: the current freeze of the version and the evidence that the profile requires for the release. Fix each blocker, or report it to the user and keep the gate open. Do not ask the user to approve a release that the gate would refuse. Show the user the frozen version, the revision letter, the contents of the package and the verification. Present what the package holds as structured lists or tables, never as inline prose:
   - the print and make files;
   - the parts to buy, with their designations or order codes, and each open identity with its reason;
   - the assembly steps;
   - the checks and their results.
4. Give every file as an absolute path on its own line. Add the URL of a live viewer while one runs.
5. Ask the user to approve the release of the frozen version as the chosen revision. Only after the user explicitly approves, call `flow.transition` with the release action that the engine offers, for the frozen `version` from the design freeze, and pass the approval with the channel, who approved and their words. The engine offers that action as a next action, for example when it refuses the release stage check. Take the rest of the call's inputs from it and do not build them yourself. If the engine offers no release action, tell the user that the release call is not available yet, keep the gate open and stop. The transition records the gate decision itself and leaves the stage at release.
6. After the approval, run `checks.run` for the frozen version. The release iteration then builds the guides that the record derives for the frozen version and the revision, with the UTC date of the release run, and seals the release package, citing the approval. If the guide build refuses because a guide was edited since it was generated, read the edits, and replace them only when replacing them is intended. The release refuses and seals nothing while an item is missing, stale or failing, and unknown never passes. Fix the cause, and run it again.

Only the user's explicit approval opens the way past this gate. Never take approval from silence, a preview, a passing check, a successful build, an agent verdict or a release file. If the question is cancelled or unanswered, that is no consent. Write the open questions and the proposed assumptions in the summary, keep the gate open, leave the stage unchanged, say that work waits for the user, and stop. Never record an assumption as an approval.

Releasing the same revision again is a no-op when the package verifies and its frozen manifest is the current one. A stale package of the same version, approval and frozen manifest is repaired with its original release date. For another version, approval or frozen manifest, use a new revision.

Once the revision is sealed, versions older than the released one may be removed. Removal needs the user's agreement. Show the user the plan that lists what stays, with the reason for each, and what goes, and apply the plan only after the user agrees. A released, latest, frozen or change-baseline version stays, and so does a version that a decision or a surviving manifest names.

```yaml https://benchhand.github.io/benchhand/contracts/record/decision.schema.json
id: DR-041
kind: gate
title: Release of v3 as revision A
date: "2026-11-28"
status: approved
gate: release
stage: release
version: v3
approval:
  channel: chat
  by: the user
  quote: Yes, release v3 as revision A.
```

Report the revision, the version, the package path and its manifest, and what the package holds as structured lists. Give every file as an absolute path on its own line.

## Tools

- `record.read`
- `flow.gate_packet`
- `flow.transition`
- `checks.run`
