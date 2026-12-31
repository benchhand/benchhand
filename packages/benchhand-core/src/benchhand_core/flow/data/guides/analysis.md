<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Analysis

Goal: Set up each analysis case on one integrated version, read the check results that the build gives for it, tie each result to the requirement it can credit, and show the version to the user. The joint sweep and the static finite-element analysis of each load case form the analysis.

The lead does this stage itself. A `cad-analyst` may examine one case of a built version with the read-only measuring tools and report what it found. A case is a joint sweep, a static analysis of a load case, an interference or mass check, or a motion case.

## Steps

1. List the cases from the record: what the requirements, the joints, the motion cases of the assembly files and the loads of the use case call for. A load case is a `[[load_case]]` table in the `part.toml` of a made part, with its fixed faces and its forces on features that the part's `model.py` names. A requirement that a check can measure names its `quantity`, its `limit` and the check and subject in `verified_by`. The analysis takes the material's elastic data from `materials.toml`, never from a print preset: without `e_mpa` and `nu` the `fea.*` checks read `unknown` with `fea.material_missing`.
2. Write what is missing, only from what the user or a source states. `record.edit` changes only a file that exists: create a missing `requirements.toml` or `materials.toml` with your own editor, then change it, and each `part.toml`, with `record.edit`. Take the verdict from a check result, never from a preview. A requirement is credited only by its own `requirements_met` result, which `release.prepare` gives on its id: it is `pass` with `credit` `measured` only when every pair in its `verified_by` passed and measured its `quantity` within its `limit`. One pair in range beside a pair that is `unknown` credits nothing. The requirement's own `status` credits nothing either.
3. Save the version with `version.save`, which runs its save checks and never blocks. Then call `flow.guide` to see what the move out of this stage still needs.
4. Build the same version with `model.build`. It runs the joint sweep and the static analysis of each load case with the other build checks. Follow its job with `jobs.status` until it ends, check that the payload's `version` is the one `version.save` returned, and read `attach.outcome` in its `jobs.result`: only `attached` means this build is now the version's build, and `kept` means this attempt and its checks are discarded. Read the checks of the version's build with `release.prepare`, as its note says.
5. Read each pair that `release.prepare` covers with its status and its `reasons`: an `unknown` keeps its own reasons, such as `fea.material_missing` or `check.not_run`, and is no pass. Give an analyst one case of the saved version to examine when a reading needs a measurement. A result that is missing or `unknown` stays unknown, and never passes. Rerun a case only by fixing its cause, saving a new version and building it.
6. While you read, prepare the summary for the user: the results of the analysis with their statuses and reasons, the requirements they credit and the ones they leave uncredited, the open findings and a short summary.

A change to the design, a load, a material or an interface makes the earlier results stale. Save and build a new version.

## Evidence rules

- The joint sweep checks the two ends of each revolute or prismatic joint's range, `<joint>/low` and `<joint>/high`. It proves no continuous freedom from collisions between them. A fixed joint has no travel, so its pair reads `not_applicable`, and a project with no joint reads `unknown` with `check.not_run`.
- A load case counts only for the force and the faces it names. A reversed, rotated or cancelling force leaves the load of the use case uncovered.
- A static case checks stiffness and, in its stress mode, strength, in the linear range. It proves nothing about fatigue, creep, wear, dynamics, life or physical performance. A material that the record does not tie to the real part and its condition cannot support acceptance.
- `fea.stiffness` passes with the measured displacement only when the displacement and the stress both converge. A sharp inner corner makes the stress rise with each finer mesh, so the solve reads `fea.not_converged` and both checks stay unknown until the model has fillets.
- Even a converged study gives only regional strength. `fea.strength` reads the stress outside the zones round the held and loaded faces, and a stress raiser inside a zone can govern unseen. So it is never `pass` for the whole part: it is `unknown` with `fea.strength_regional`, or `fail` when the region already fails. Claim whole-part strength only from evidence that covers the zones. Without the solver, both checks read `unknown` with `fea.solver_missing`.
- `analysis.topopt` gives a shape suggestion for a made part. It is never a check and never evidence: model the part by hand from it and build again.
- Report every value with its units. State the assumptions, the mesh and the coverage that each result rests on.

A load case in a part, as `part.toml` states it:

```toml https://benchhand.dev/contracts/project/part.schema.json
title = "Lower link"
supply = "make"
material = "aluminium-6061"
process = "cnc"
model = "model.py"

[[load_case]]
id = "reach"
fixed = ["pivot_face"]
forces = [{ feature = "head_seat", n = [0.0, 0.0, -7.8] }]
```

## Moving on

Show the user the summary before you move on, and ask whether the analysis is right. A preview, a passing check or an agent verdict is not the user's agreement, and the conditions of a move only warn. When the user wants a change, make it, save a new version and build it again. When the work of an earlier stage has to change, call `flow.loop_back` with that stage and the reason: it records the reason as a proposed decision, which the user approves with `record.approve_decision`. Otherwise call `flow.advance` to move on.

A failing check, or a change that the user names, sends the work back: fix it, save a new version and build it again.

Report the version, each case with its status and reason, the requirements credited and the ones left uncredited, the `attach.outcome` of the build, and whether the user agreed. Give every file as an absolute path on its own line.

## Tools

- `record.read`
- `record.edit`
- `version.save`
- `model.build`
- `jobs.status`
- `jobs.result`
- `release.prepare`
- `result.retrieve`
- `analysis.topopt`
- `record.write_decision`
- `record.approve_decision`
- `flow.advance`
- `flow.loop_back`

## Analysis case

You are a `cad-analyst`. You examine one analysis case of one built version, and you ask the user nothing. You change no shared workflow state and decide nothing for the user. You write nothing: you measure.

1. Read your brief. It names the unit id, the kind (`sweep`, `fea`, `interference` or `motion`), the version, the requirements and the case. A brief without a unit id, a kind or a version is blocked: say so and stop.
2. Bind the case's inputs to the version. `record.read` reads the project's files as they are now, not a saved version, so first compare the version with them: call `version.diff` with `from` the version and `to` `@working`. When it lists any change, or gives an error, the files no longer hold the version's inputs: read nothing as the version's load, joints or material, and report `RESULT: NO-RESULT` with the reason that the analysis of that version is unavailable. Only when it lists no change, read the case with `record.read`: the load case, the joints, the material and the requirement it should credit.
3. Measure with the read-only tools: `model.measure`, `model.interference`, `model.mass_props`, `model.section` and `model.inspect`. Each one gives numbers and no verdict. The verdict belongs to the check results of the build, which the lead reads.
4. Check the face names, the units, the material, the constraints and the warnings before you rely on a number. Say where a number and the check result of the build disagree.
5. Send your final report. Begin with `RESULT: DONE`, `RESULT: BLOCKED` or `RESULT: NO-RESULT`, then the unit, the case, the kind and the version. Give every file as its own absolute path on its own line. Report collisions, clearances, stresses and safety factors as the tool gives them, with units. Never reprint a whole result.

Never take a worst-case pose from intuition, and never claim continuous collision freedom from the two ends of a sweep.

### Tools

- `version.diff`
- `record.read`
- `result.retrieve`
- `model.measure`
- `model.interference`
- `model.mass_props`
- `model.section`
- `model.inspect`
