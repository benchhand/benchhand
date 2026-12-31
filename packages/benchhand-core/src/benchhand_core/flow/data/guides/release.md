<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Release

Goal: Show the user the release gate view of the version they agreed to at the design freeze, record their approval with a reason for each waiver, then compose the release and verify it.

The lead does this stage itself, and it always asks the user. The release approval is the one step that waits for the user: `release.approve` refuses an approval that doesn't cover the whole view the user saw. The release tools run at any stage.

## Steps

1. Read the freeze decision with `record.read`. Confirm that it is accepted and names the version, such as `0.1.0`. Release only that version.
2. Call `release.prepare` with the `version`. A version with no kept build gives `release.not_built`: build it with `model.build` first. A view too large for one reply comes in parts: call `result.retrieve` with the handle in the next actions until no part is left, and join each list's parts in order.
3. Read the gate view:
   - `checks`: one result for each release check and subject, `requirements_met` once for each `must` requirement;
   - `failed`: each (check, subject) that fails, which no waiver covers;
   - `waivable`: each (check, subject) that is `warn` or `unknown`, which needs a waiver;
   - `payload`: every file of the zip but `manifest.json`, with its sha256 and size;
   - `missing`: the source files kept out of the zip.

   A check that reads `not_applicable` needs no waiver.
4. While a pair fails, the release is blocked. Fix the design, save and build a new version, and start again from the design freeze. Use `flow.loop_back` when the fix belongs to an earlier stage.
5. Show the user the version, the gate view and the files of the zip. Present them as structured lists or tables, never as inline prose:
   - the print and make files, and the STEP files;
   - the parts to buy, with their designations or order codes, and each open identity with its reason;
   - the checks and their results;
   - each waivable pair with its status and reasons.
6. Give every file as an absolute path on its own line.
7. Ask the user to approve the release of the version, and to give a reason for each waivable pair.
8. Only after the user approves, call `release.approve` with the `version`, the `view_sha256` that `release.prepare` returned, the user's name as `by`, the `channel`, their own words as the `quote`, and one waiver for each waivable pair with the user's reason. It stores the approval as a pending release and writes no zip.
9. Call `release.compose` with the `version`. It writes the zip under `exports/` and creates the release tag, such as `release/v0.1.0`. A tag that git didn't sign comes with the warning `release.unsigned`.
10. Call `version.verify` with the `version`. Report each of its checks that isn't `pass`.

Only the user's explicit approval opens the way past this stage. Never take approval from silence, a preview, a passing check, a successful build, an agent verdict or a release file. If the question is cancelled or unanswered, that is no consent. Write the open questions and the proposed assumptions in the summary, leave the release unapproved and the stage unchanged, say that work waits for the user, and stop. Never record an assumption as an approval. Never write a waiver reason that the user didn't give.

`release.approve` writes nothing when it refuses:

- `release.stale`: the view changed since `release.prepare`. Show the user the fresh view and ask again.
- `release.view_unserved`: this session didn't read the whole view. Retrieve every part, show it, and ask again.
- `release.blocked`: a pair fails, or a waivable pair has no waiver.
- `waiver.on_fail`: a waiver names a pair that fails.
- `release.released`: the version has a release tag already. A change needs a new version.

`release.compose` tags nothing when it stops. `release.not_approved` means that no approval is stored. `release.missing_output` names a file of the zip that isn't in the build as approved. After `release.sign_failed`, or a crash, call `release.compose` again: the approval stays pending until the tag is there. To drop a pending approval before it is composed, and only when the user asks, call `release.withdraw` with the `pending_commit` that `release.approve` returned.

```json https://benchhand.dev/contracts/release/approve.schema.json
{
  "version": "0.1.0",
  "view_sha256": "c5194e48fd5d7a1c2d5926a8391d1ed969bbdee03cb6d823e12120ee68c3458f",
  "by": "Sam Owner",
  "channel": "chat",
  "quote": "Yes, release 0.1.0 with those waivers.",
  "waivers": [
    {
      "check": "fdm.min_feature",
      "subject": "LMP-0004",
      "reason": "The thin rib is cosmetic and carries no load."
    },
    {
      "check": "references",
      "subject": "project",
      "reason": "LMP-0010 is bought once a supplier is chosen; the first batch uses the insert on hand."
    }
  ]
}
```

Report the version, the release tag, the zip as an absolute path with its sha256, whether the tag is signed, each waiver with its reason, and the verdict of each `version.verify` check.

## Tools

- `record.read`
- `release.prepare`
- `result.retrieve`
- `release.approve`
- `release.compose`
- `version.verify`
- `release.withdraw`
- `flow.loop_back`
