---
id: J01
title: Take the lamp from ground to a verified release
version: 1
status: draft
last_reviewed: 2026-12-30
actors: [owner, agent]
surfaces: [project, flow, machines, versions, build, release, record]
interfaces: [mcp]
trace: [spec-017/US3, spec-017/FR-018, spec-017/FR-019, spec-017/FR-020, design-plan/D-VER-03, tools/eval/journeys.yaml#D-VER-03]
---

## Goal
The owner's agent takes the lamp, a copy of `lamp-fdm` in a new git repository, from the ground stage to a release
through MCP tools alone. Done means a released 0.1.0: a release tag, a zip in `exports/`, `version.verify`
passing, and the project's stage at `release`.

## Preconditions
- P1: the lamp's record files, copied from `tests/fixtures/lamp-fdm`, sit in their own folder in a new, empty git
  repository, with no `.benchhand/` yet.
- P2: the host can build the lamp's kernel environment. FreeCAD isn't needed (G1).

## Steps
### S1 — Open the lamp's folder in the user's repository {#S1}
- **Do:** open the folder and set it up as a project, then let benchhand adopt the enclosing repository it names.
- **Expect:** the first open is refused with `git.enclosing_repo`. The open with the adoption is ok and names the
  folder as the project's root, and `benchhand.toml` keeps the title "Lamp arm".
- **Expect (negative):** the refused open leaves `benchhand.toml` byte for byte as it was.

### S2 — Ask where the flow stands {#S2}
- **Do:** ask for the flow's guidance.
- **Expect:** the stage is `ground`.

### S3 — Add the printer the project lacks {#S3}
- **Do:** list the machines, try to add the missing one with no fields, then add it with the owner's values.
- **Expect:** the list reports `machine.not_found`. The empty attempt is refused with `machine.field_missing`,
  and the attempt with the values is ok.

### S4 — Walk the flow to the design freeze {#S4}
- **Do:** try to jump from ground straight to release, then move one stage at a time from ground to
  `design_freeze`.
- **Expect:** the jump is refused with `flow.no_transition`. Each move is ok and names the stage it reached, and
  `benchhand.toml` holds `design_freeze` at the end.
- **Expect (negative):** the refused jump leaves `benchhand.toml` byte for byte as it was.

### S5 — Come back in a new session {#S5}
- **Do:** restart the host, which starts a new server, and open the project again.
- **Expect:** the open is ok, and the flow's guidance names the stage `design_freeze`, so the stage outlives the
  session.

### S6 — Save version 0.1.0 {#S6}
- **Do:** save the project.
- **Expect:** version 0.1.0, tagged `v0.1.0`.

### S7 — Try to release before the build {#S7}
- **Do:** ask for the release view of 0.1.0.
- **Expect (negative):** refused with `release.not_built`. Nothing reaches a release unbuilt.

### S8 — Build 0.1.0 {#S8}
- **Do:** start the build and wait for it to end.
- **Expect:** the build starts as a pending job, and the job ends `succeeded`.

### S9 — Move to the release stage {#S9}
- **Do:** move from `design_freeze` to `release`.
- **Expect:** the move is ok, and `benchhand.toml` holds `release`.

### S10 — Approve the release with the owner's waivers {#S10}
- **Do:** ask for the release view, then approve it with a waiver of every check the view lists as waivable.
- **Expect:** the view is ok and lists waivable checks. The approval is ok for version 0.1.0 and the view's
  digest.

### S11 — Compose the release {#S11}
- **Do:** compose 0.1.0.
- **Expect:** ok, with the tag `refs/tags/release/v0.1.0` and a zip that exists in `exports/`. It is unsigned
  (`release.unsigned`).

### S12 — Verify the released version {#S12}
- **Do:** verify 0.1.0.
- **Expect:** ok.

## Success criteria
- SC1: all 12 steps pass on one fresh copy, through the relay, in one run (S1 to S12).
- SC2: the project ends at stage `release` with one zip of 0.1.0 in `exports/` (S9, S11).
- SC3: the three refusals (S1's open, S4's jump, S7's unbuilt release) give their code and leave `benchhand.toml`
  as it was (S1, S4, S7).

## Known gaps
- G1: on a host without FreeCAD the build makes no FreeCAD document, and the scripted owner waives
  `cad.document` with the other checks the view lists. Which checks are waivable depends on the host.
- G2: FR-019 asks for the record to be validated after every step. The shipped MCP view has no `record.validate`,
  so only the save checks of S6 and the release checks of S10 read the whole record.
- G3: the run uses the checkout's `benchhand mcp` and a wheelhouse built from it, not the published wheels of a
  candidate.

- G4: a build in the session that moved the stage fails with `infra.provider.manifest_changed`: `flow.advance`
  writes `benchhand.toml`, and provider discovery then refuses every call until a restart. S5 restarts the
  session before the build, as that refusal asks. A build in the same session as a stage move isn't covered
  until that is fixed.

## Delta log
