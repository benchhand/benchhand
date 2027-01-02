<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Design freeze

Goal: Save and build the reconciled design as one version, show it to the user with its checks and open findings, and record the user's agreement that the version is the one to release.

The lead does this stage itself, and it always asks the user. Nothing in benchhand freezes a version: the freeze is the user's agreement, recorded as an accepted decision that names the version. The release approval at the next stage is the one step that blocks.

## Steps

1. Read the record with `record.list` and `record.read`. Confirm that every critique finding has a disposition.
2. Save the design with `version.save`, with a short `message` and a new `op_id`. It names a version such as `0.1.0`, under the tag `v0.1.0`. The save checks only record. When the reply is `save.no_change`, the newest version already holds the design.
3. Build that version with `model.build`. Follow the job with `jobs.status` until it ends, then read `attach.outcome` in its `jobs.result`. It says what this attempt did, not which build the version has. `attached` makes this build the version's build. `kept` means the version had a whole build already: that earlier build stays the version's build, and this attempt is discarded, its checks with it. `failed`, or a result with no `attach`, means this attempt attached nothing; an earlier build of the version may still be there. Never claim a result of an earlier version for this one.
4. Read the evidence of the version's build with `release.prepare`: pass the `version`. It reads the save checks and the checks of the build the version keeps, which is not always the attempt you ran, and writes nothing. A view too large for one reply comes in parts: call `result.retrieve` with the handle in the next actions until no part is left. `release.not_built` means that the version has no build yet: build it again. A check that the build didn't run reads `unknown`, never `pass`. Without a machine for a made part's process, the machine-dependent checks read `unknown`, and the save reports `machine.missing` or `machine.not_found`. A check that doesn't apply reads `not_applicable`, which is no unknown.
5. Call `flow.guide` for the stage's advice. The move to the release warns until the newest build's `outputs_present` passes. The advice is no evidence of the version's build.
6. Show the user the version, the build the view is of, the checks that aren't `pass` or `not_applicable`, the findings with their dispositions, and the open unknowns. Give every file as an absolute path on its own line. State a figure a review gave under assumptions with those assumptions, never as a bound such as "at least". Name each change made since the last review as unreviewed, even a document fix.
7. Write the freeze as a proposed decision with `record.write_decision`: its title names the version, and its body proposes the version and says that it waits for the user's answer. Read it back with `record.read`, show the user its text, and ask whether the version is the design to release.
8. Only after the user agrees, record their answer with `record.approve_decision`. Pass a new `op_id`, as `id` the decision that the write returned, such as `DR-003`, their name as `by` unless you leave it out to record their `[user] name` from `benchhand.toml`, else git's user name (confirm that name with them first; the approval records which in `by_source`), the channel, their words as the quote, `accepted`, and the `decision_sha256` that `record.read` returned with the text you showed them. The write's own `decision_sha256` is refused with `decision.unread` until a read returned it. Go on only when that call succeeds and returns `accepted`. Then call `flow.advance` to move to the release, with `to` set to `release`.

Only the user's explicit approval opens the way past this stage. Never take approval from silence, a preview, a passing check, a successful build, an agent verdict or a release file. If the question is cancelled or unanswered, that is no consent. Write the open questions and the proposed assumptions in the summary, leave the decision proposed and the stage unchanged, say that work waits for the user, and stop. Never record an assumption as an approval.

A change after the freeze needs a new version: save and build it, and ask the user again. An edit to an accepted decision makes it read as proposed again, though its text still says `accepted`: the approval holds only while `status` and `approval.status` both read `accepted` and `approval.decision_sha256` equals the `decision_sha256` that `record.read` returns.

```json https://benchhand.dev/contracts/record/write-decision.schema.json 4
```

Report the version, its build's `attach.outcome`, the build the release view is of, the checks that aren't `pass`, the decision, and whether the user agreed.

## Tools

- `record.list`
- `record.read`
- `version.save`
- `model.build`
- `jobs.status`
- `jobs.result`
- `release.prepare`
- `result.retrieve`
- `record.write_decision`
- `record.approve_decision`
- `flow.advance`
- `flow.loop_back`
