<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Release

Goal: Show the user the release gate view of the version they agreed to at the design freeze, record their approval with a reason for each waiver, then compose the release and verify it.

The lead does this stage itself, and it always asks the user. The release approval is the one step that waits for the user: `release.approve` refuses an approval that doesn't cover the whole view the user saw. The release tools run at any stage.

## Steps

1. Read the freeze decision with `record.read`. Confirm that it names the version, such as `0.1.0`, that `status` and `approval.status` in its text both read `accepted`, and that its `approval.decision_sha256` equals the `decision_sha256` the read returned. An edit after the approval leaves the text saying `accepted`, but the decision reads as proposed. If any of these doesn't hold, show the user the decision, ask them again, and record their answer with `record.approve_decision` before you go on. Release only that version.
2. Call `release.prepare` with the `version`. A version with no kept build gives `release.not_built`: build it with `model.build` first. `project.stage_behind` means the flow record is behind the release: tell the user, and move the stage on to the release before you ask for the approval. A view too large for one reply comes in parts: call `result.retrieve` with the handle in the next actions until no part is left, and join each list's parts in order. A warning `release.findings_open` names each review finding of the version's decisions with no disposition that the user accepted, or with two that differ. It shows what `release.approve` will refuse: go back to the reconcile, and don't ask for the approval.
3. Read the gate view. It is of the version and the one build it keeps, named by `build_commit`, never of a later attempt that the build discarded as `kept`:
   - `checks`: one result for each release check and subject, `requirements_met` once for each `must` requirement;
   - `failed`: each (check, subject) that fails, which no waiver covers;
   - `waivable`: each (check, subject) that needs a waiver, whether it reads `warn`, `unknown` or `missing`, which is a check the build expected and has no result of;
   - `payload`: the files of the kept build and the source that the approval covers, each by its path in the zip, with its sha256 and size;
   - `missing`: the source files kept out of the zip.

   A check that reads `not_applicable` needs no waiver. The zip also holds two files that aren't in `payload`: `manifest.json` and `okh.toml`, written from the approval when the release is composed.
4. While a pair fails, the release is blocked. Fix the design, save and build a new version, and start again from the design freeze. First call `flow.loop_back` to the design freeze, or to the earlier stage the fix belongs to, then take up that stage's work.
5. Show the user the version, the gate view and the files of the zip. Present them as structured lists or tables, never as inline prose:
   - the print and make files, and the STEP files;
   - the parts to buy, with their designations or order codes, and each open identity with its reason;
   - the checks and their results;
   - each waivable pair with its status and reasons.
6. Give each file of the zip by its path in the zip, such as `step/product.step`, on its own line. The zip doesn't exist until the release is composed.
7. Ask the user to approve the release of the version, and to give a reason for each waivable pair. Show them the `approver` that `release.prepare` returned beside the view, and confirm that name with them. It is the name `release.approve` records when you leave `by` out: their `[user] name` from `benchhand.toml`, else git's user name. When there is no `approver`, ask them for their name. If the name changed after you showed it, `release.approve` is refused with `release.approver_unconfirmed` and writes nothing: call `release.prepare` again and confirm the new name.
8. Only after the user approves, call `release.approve` with the `version`, the `view_sha256` that `release.prepare` returned, the user's name as `by`, or, when they confirmed the `approver`, that `approver` echoed unchanged as `approver` and no `by`, the `channel`, their own words as the `quote`, and one waiver for each pair in `waivable`, `missing` ones included, with the user's reason. Never waive a pair in `failed`. It stores the approval as a pending release and writes no zip.
9. Call `release.compose` with the `version`. It writes the zip under `exports/` and creates the release tag, such as `release/v0.1.0`. A tag that git didn't sign comes with the warning `release.unsigned`.
10. Call `version.verify` with the `version`. Report each of its checks that isn't `pass`.

Only the user's explicit approval opens the way past this stage. Never take approval from silence, a preview, a passing check, a successful build, an agent verdict or a release file. If the question is cancelled or unanswered, that is no consent. Write the open questions and the proposed assumptions in the summary, leave the release unapproved and the stage unchanged, say that work waits for the user, and stop. Never record an assumption as an approval. Never write a waiver reason that the user didn't give.

`release.approve` writes nothing when it refuses:

- `release.stale`: the view changed since `release.prepare`. Show the user the fresh view and ask again.
- `release.view_unserved`: this session didn't read the whole view. Retrieve every part, show it, and ask again. When it still refuses, or the refusal says that a refit dropped findings, call `release.prepare` again, show the user the fresh view and ask again. A view with a part that holds `envelope.part_unshowable` can't be approved here: tell the user that the command line shows it whole, and stop.
- `release.blocked`: a pair fails, or a waivable pair has no waiver.
- `waiver.on_fail`: a waiver names a pair that fails.
- `release.released`: the version has a release tag already. A change needs a new version.

`release.not_approved` means that no approval is stored. `release.missing_output` names a file of the zip that isn't in the build as approved. When `release.compose` stops with an error, read `publication` in its reply before you report anything, and never infer that no tag exists:

- `published`: the release tag is in place and the release is issued. Check it with `version.verify`.
- `not_published`: no tag is in place and the approval stays pending. Call `release.compose` again.
- `unknown`: the tag may be in place. Call `release.compose` again once the disk reads work; it finishes the release when its tag is there and issues it when not.

After `release.sign_failed`, or a crash, call `release.compose` again: the approval stays pending until the tag is there. To drop a pending approval before it is composed, and only when the user asks, call `release.withdraw` with the `pending_commit` that `release.approve` returned.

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
- `record.approve_decision`
- `release.prepare`
- `model.build`
- `result.retrieve`
- `release.approve`
- `release.compose`
- `version.verify`
- `release.withdraw`
- `flow.loop_back`
