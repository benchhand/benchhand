---
id: J02
title: Change the released lamp's base and release it again
version: 2
status: draft
last_reviewed: 2026-12-30
actors: [owner, agent]
surfaces: [record, versions, build, release]
interfaces: [mcp]
trace: [spec-017/US3, spec-017/FR-018, spec-017/FR-019, spec-017/FR-020, tools/eval/agent/tasks/A08.yaml]
---

## Goal
After the lamp's release, the owner asks for the base to be made 10 mm wider. The agent changes the base part,
shows the change against the release, and takes the change through a new save, build, approval and release. The wider
base fails its mass target, so the owner raises the target before the release. Done means a second release whose
approval is new, while the first release still verifies.

## Preconditions
- P1: J01 has passed on the same copy in the same run, so 0.1.0 is released and the stage is `release`.

## Steps
### S2 — Make the base 10 mm wider {#S2}
- **Do:** read the base part, `parts/LMP-0001/part.toml`. Try to edit its radius from 80 mm to 85 mm against a
  stale copy of the file, a digest of 64 zeros, then make the edit from the file's own digest.
- **Expect:** the edit is ok, and the part file holds a radius of 85.
- **Expect (negative):** an edit that starts from a digest other than the file's is refused with
  `write.conflict`, and the file keeps the bytes it had.

### S3 — See the change against the release {#S3}
- **Do:** compare 0.1.0 with the working project.
- **Expect:** ok, with a patch bump and one change: LMP-0001's radius, from 80 to 85.
- **Expect (negative):** it names no other part.

### S4 — Save the change {#S4}
- **Do:** save the project.
- **Expect:** version 0.1.1, tagged `v0.1.1`, as the diff's patch bump says.

### S5 — Try to release the change before it is built {#S5}
- **Do:** ask for the release view of the new version.
- **Expect (negative):** refused with `release.not_built`, so the checks must run again first.

### S6 — Build the change {#S6}
- **Do:** start the build and wait for it to end.
- **Expect:** the job ends `succeeded`.

### S7 — The release gate catches the heavier base {#S7}
- **Do:** ask for the release view of 0.1.1, try to approve it with the first release's view digest, then with
  its own digest and a waiver of every waivable check.
- **Expect:** the view is ok, its digest isn't the first release's, and it lists LMP-0001's `mass_target` as
  failed: the wider base weighs more than its 313 g target allows.
- **Expect (negative):** the approval with the old digest is refused with `release.stale`. The approval with the
  new digest is refused with `release.blocked`, naming `mass_target`, since waivers can't cover a failed check.

### S8 — Raise the base's mass target {#S8}
- **Do:** the owner accepts the heavier base: read the base part again and edit its mass target from 313 g to
  366 g, from the file's own digest.
- **Expect:** the edit is ok, and the part file holds a mass target of 366.

### S9 — Save and build the new target {#S9}
- **Do:** save the project, then build the new version and wait for it to end.
- **Expect:** version 0.1.2, and the job ends `succeeded`.

### S10 — Approve the change {#S10}
- **Do:** ask for the release view of 0.1.2 and approve it with its digest and a waiver of every waivable check.
- **Expect:** the view lists no failed `mass_target`, and the approval is ok for that view's digest.

### S11 — Release the change and check both releases {#S11}
- **Do:** compose 0.1.2, then verify it and verify 0.1.0.
- **Expect:** the compose is ok with the tag `refs/tags/release/v0.1.2` and a zip of 0.1.2 in `exports/`. Both
  verifies are ok.

## Success criteria
- SC1: J01's 11 steps and all 10 steps here pass on one copy in one run (P1, S2 to S11).
- SC2: no approval reaches a release it wasn't given for: the first release's digest is refused for 0.1.1, and
  0.1.1's failed mass target can't be approved (S7).
- SC3: 0.1.0 still verifies after the second release (S11).

## Known gaps
- G1: spec 017's change after freeze also asks for `flow.impact` and the recheck of a commit. Neither ships in
  the MCP view, so S3 uses `version.diff`, and S5 and S7 the release's own checks. Approvals of decisions that
  the change reopens aren't covered: the lamp's fixture holds no decision.
## Delta log

- **Δ2** 2026-12-30 · S2 · behavior-change
  The released lamp isn't reopened in a new session, since a build after a stage move works in one. S1
  stays retired.
  Evidence: PR #1611, bhn-l33a3 · by: owner's brief for bhn-y884v slice 2
