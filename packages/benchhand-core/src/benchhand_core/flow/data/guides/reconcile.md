<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Reconcile

Goal: Resolve every finding of the critique by a fix, a decline or an accepted risk, rebuild the version that the changes affect, and leave each finding with a recorded disposition.

The lead does this stage itself and dispatches the rework units. A rework unit is sized as a parts or a detail unit, and the lead runs at most three writer units at once.

## Steps

1. Read the findings of both reviewers with `record.read`. Group them by the part, the interface or the case they concern, and by the stage the fix belongs to.
2. Decide what each finding needs. A finding that names a defect gets a fix. A finding that names an unknown gets the missing evidence, or, at the release, the user's waiver with a reason. Never treat a finding as closed because the work moved on.
3. List what each change affects: the parts, the dependents, the cases and the checks that are now stale. Unaffected parts keep their evidence. Recheck from the earliest stage that a change affects. To iterate, stay in this stage: edit, save a new version and build it. That build supersedes the older version's running build, and the stage's conditions read the new version. When the user wants a running build stopped now, call `jobs.cancel` with its `job_id` before you edit. Call `flow.loop_back` only when an earlier stage's work changes.
4. Dispatch a rework unit for each affected part or case, with a self-contained brief that names the finding, the part numbers and the absolute paths of the inputs. A returned delivery is an unverified proposal: the unit built nothing, and a build of the version its brief named doesn't hold its edits. Apply the proposals you accept to the shared record yourself, and record why you declined a proposal. A fix is accepted only on the build of the version you save from it (step 5).
5. Save a fixed version with `version.save`, which runs its save checks, and build that version with `model.build`, which runs its build checks, the finite-element cases among them. Check that the build's `version` is the one `version.save` returned, and read `attach.outcome` in its `jobs.result`: only `attached` means this build is now the version's build, and `kept` means this attempt and its checks are discarded. Read the checks of the version's build with `release.prepare`, as its note says. While a finding has no disposition the user accepted, `release.prepare` still returns the view, with the warning `release.findings_open` that names each such finding: it shows what `release.approve` will refuse, and its checks are the evidence you need here. A fix in an earlier stage reopens that stage and every stage built on it: rebuild them on the fixed version before you go on.
6. Record a disposition for each finding as a decision with `record.write_decision`. Its body names the finding, the reviewer and the part, the status and the reason, `affects` names the parts and requirements, and `dispositions` holds each finding's id with its `disposition`. A disposition is one of these:
   - `resolved`: it names the version that holds the fix and the check result that shows it.
   - `declined`: it gives your reason. A declined finding keeps its original outcome.
   - `accepted_risk`: the user accepts the risk of a finding that stays. Ask the user first.

   A disposition counts only once the user accepts the decision that holds it. Show the user each such decision with `record.read`, ask them, and record their answer with `record.approve_decision` and the `decision_sha256` that read returned, only after they have answered. A proposed decision answers no finding, another decision's acceptance doesn't stand in for it, and an edit after the approval makes it proposed again. Give each finding one disposition: two that differ leave it open, so supersede the one you replace in a decision the user accepts. `release.approve` refuses the release until every finding is answered this way.
7. A result that reads `unknown` stays unknown, with its own reason. The user's acceptance of one is a waiver at the release, and nowhere earlier: `release.prepare` lists each such (check, subject) pair in `waivable`, and `release.approve` takes the user's reason for it. A pair that reads `fail` is never waivable. Do not write a disposition that turns a `fail` or an `unknown` into a pass.
8. When both reviews returned no findings, write one decision that says so. When they returned findings, every finding needs its disposition.
9. Once every finding has a disposition, call `flow.advance` to move to the design freeze, with `to` set to `design_freeze`. The move only warns, so the lead holds it back until then.

A decline or an accepted risk never turns a mandatory fail or unknown into a pass. The original outcome is judged together with the disposition. A decline needs your reason in the decision. An accepted risk is a choice of the user: ask the user first, and record the decision with the user's words only after the user has answered. An earlier disposition is never edited: a later decision that names it in `supersedes` replaces it.

```json https://benchhand.dev/contracts/record/write-decision.schema.json 5
```

Report the findings by disposition, the changes you made with the version that holds them, the checks you reran, and the checks you did not need to rerun, with the reason. Give every file as an absolute path on its own line.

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
