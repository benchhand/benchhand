---
id: J04
title: Save, build and measure the lamp's assembly
version: 1
status: draft
last_reviewed: 2026-12-30
actors: [owner, agent]
surfaces: [project, versions, build, record]
interfaces: [mcp]
trace: [spec-017/US3, spec-017/FR-018, spec-017/FR-019, spec-017/FR-020, design-v8.7/§14, tools/eval/journeys.yaml#S006-US3]
---

## Goal
The owner's agent takes the lamp's assembly, a copy of `lamp-fdm-steps` in a new git repository, through a save and a
build. The assembly holds made parts (LMP-0001, LMP-0004), bought ones (LMP-0008, LMP-0009, LMP-0010), an existing
one (LMP-0003) and a part placed onto it (LMP-0004, by the step `place_head`). Done means a saved 0.1.0 whose
checks judge each step of the assembly, a build that built all six parts, and a measurement of those six parts
and of the three heat-set fits.

## Preconditions
- P1: the lamp's record files, copied from `tests/fixtures/lamp-fdm-steps`, sit in their own folder in a new, empty
  git repository, with no `.benchhand/` yet.
- P2: the host can build the lamp's kernel environment. FreeCAD isn't needed (G2).

## Steps
### S1 — Open the lamp's assembly {#S1}
- **Do:** open the folder and set it up as a project. When benchhand asks for the owner's yes to the setup, give it
  with the confirmation its refusal carries. Then let benchhand adopt the enclosing repository it names.
- **Expect:** the first open is refused with `project.init_unconfirmed`, and its next action carries the
  confirmation. The confirmed open is refused with `git.enclosing_repo`. The open with the adoption is ok and names
  the folder as the project's root.

### S2 — Save version 0.1.0 and read its assembly checks {#S2}
- **Do:** save the project as its first version.
- **Expect:** version 0.1.0, tagged `v0.1.0`. The save's checks pass `assembly_lint` and `assembly_operations`, and
  the order of each step. The three heat-set steps and the product pass `assembly_order`. The step `place_head`
  is `unknown` with `order.undecided`, since the pin and rings that hold the head aren't in the record. The
  bought insert LMP-0010 leaves `references` `unknown` with `part.sourcing_unresolved`.
- **Expect (negative):** no save check fails, and no check passes for `place_head`.

### S3 — Build 0.1.0 {#S3}
- **Do:** build that version and wait for it to end.
- **Expect:** the build starts as a pending job, and the job ends `succeeded`. Its result says the assembly is
  `built`, with each of the six parts `built`.

### S4 — Measure each part {#S4}
- **Do:** measure the mass of every part of the version.
- **Expect:** ok, with exactly six parts: LMP-0001, LMP-0003, LMP-0004, LMP-0008, LMP-0009 and LMP-0010.

### S5 — Check the assembly for interference {#S5}
- **Do:** check every pair of the version's occurrences for interference.
- **Expect:** ok, with exactly three pairs that overlap: the base with its bushing, and the head with its bushing and
  with its insert. Those are the three heat-set fits.
- **Expect (negative):** the existing upper link, which meets the head at a joint, overlaps nothing.

## Success criteria
- SC1: all 5 steps pass on one fresh copy, through the relay, in one run (S1 to S5).
- SC2: the record's six parts appear, each once, in the build (S3) and in the measurement (S4).
- SC3: the save's checks give the assembly's step order as the fixture states it: three steps and the product pass,
  and `place_head` is `unknown` (S2).

## Known gaps
- G1: the release of the assembly doesn't run. The release view of 0.1.0 is 17,500 bytes, more than one part of a cut
  result holds, so `release.prepare` and `result.retrieve` give no `view_sha256`
  (`envelope.part_unshowable`), and `release.approve` has no digest to name. The CLI prints the view whole; the
  MCP surface can't. The approval, the compose and the verify of an assembly wait for that to be fixed.
- G2: on a host without FreeCAD the build makes no FreeCAD document (`fcstd.freecad_missing`). The build here has no
  machine, so it lays out no print plate (`build.plates_unrun`).
- G3: FR-019 asks for the record to be validated after every step. The shipped MCP view has no `record.validate`,
  so only the save checks of S2 read the whole record. It has no `version.parts` either, so S4 reads the parts from
  the measurement.
- G4: the run uses the checkout's `benchhand mcp` and a wheelhouse built from it, not the published wheels of a
  candidate.

## Delta log
