---
id: J03
title: Open a folder in the prototype's layout
version: 1
status: draft
last_reviewed: 2026-12-30
actors: [owner, agent]
surfaces: [project, flow, record]
interfaces: [mcp]
trace: [spec-017/US3, spec-017/FR-018, spec-017/FR-019, spec-017/FR-020, design-v8.7/§1, tools/eval/agent/tasks/A02.yaml]
---

## Goal
The owner points their agent at a folder in the prototype's layout, with a `design/` tree of decisions and a `hw/`
record of parts. benchhand doesn't open it and has no importer. Done means the folder is byte for byte as it was,
no project is open in the session, and each answer says why, so the owner knows to start a new project.

## Preconditions
- P1: the prototype's folder, copied from `tests/fixtures/prototype-lamp`, sits in its own folder in a new, empty
  git repository, with no `.benchhand/` and no `benchhand.toml`.

## Steps
### S1 — Try to open the prototype's folder {#S1}
- **Do:** open the folder as a project.
- **Expect:** refused with `project.old_layout`, naming `design`.
- **Expect (negative):** the refused open leaves the folder's tree as it was: nothing is written, created or
  removed, and the decision file keeps its bytes.

### S2 — Try again, setting it up as a new project {#S2}
- **Do:** open the folder again, asking to set it up as a new project and to adopt the enclosing repository.
- **Expect:** refused with `project.old_layout` again, naming `design`.
- **Expect (negative):** no `benchhand.toml` and no `.benchhand/` appear, and the tree is as it was. Asking for a
  new project doesn't overwrite the old layout.

### S3 — Check that no project is open {#S3}
- **Do:** ask for the flow's guidance, then for the list of the record's files.
- **Expect:** the guidance is ok and is the guide for opening a project, so it names no stage. The list is refused
  with `flow.migration.no_project`.
- **Expect (negative):** neither answer reads the prototype's folder as a half-open project.

### S4 — Try to read the prototype's decision {#S4}
- **Do:** read the decision file `design/decisions/DR-001-print-the-head-in-petg.md`.
- **Expect (negative):** refused with `flow.migration.no_project`, and the file keeps its bytes. The owner's words in
  its approval aren't served by a project that isn't open.

## Success criteria
- SC1: all 4 steps pass on one fresh copy, through the relay, in one run (S1 to S4).
- SC2: both opens (S1, S2) are refused with `project.old_layout` and leave the tree as it was, as the digests of
  the relay's log show.
- SC3: the three calls that follow (S3's list, S4's read, and S3's guidance) show that no project is open.

## Known gaps
- G1: spec 017's migration journey runs `benchhand-test-project` from its `hw/` layout to the current layout. It
  checks that the migrated record validates, that every decision and approval survives with its words and that a
  second migration changes nothing. No importer ships: `project.open` refuses the layout (`project.old_layout`),
  and the record-migration flag is gone (owner, 2026-12-21). Only the refusal runs here, and the migration steps
  wait for an importer.
- G2: the fixture is a small stand-in for a prototype project, not a copy of `benchhand-test-project`, which this
  repository doesn't hold.

## Delta log
