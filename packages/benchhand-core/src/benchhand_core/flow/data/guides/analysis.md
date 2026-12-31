<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Analysis

Goal: Set up each case on one integrated version, read its build's check results, tie each to the requirement it can credit, and show the user the version.

## Steps

1. List the cases that the requirements, joints and loads call for. A load case is a `[[load_case]]` table in a made part's `part.toml`, whose `forces` name features of its `model.py`. A measurable requirement names its `quantity`, `limit` and `verified_by` pairs. Take elastic data from `materials.toml`, never a print preset: without `e_mpa` and `nu` the `fea.*` checks read `unknown` with `fea.material_missing`.
2. Write what is missing, only from what the user or a source states. Create a missing `requirements.toml` or `materials.toml` with your own editor, since `record.edit` changes only a file that exists. Take the verdict from a check result, not a preview. A requirement is credited only by its own `requirements_met` result: `pass` with `credit` `measured` only when every pair in its `verified_by` passed and measured its `quantity` within its `limit`. One pair in range beside a pair that is `unknown` credits nothing. The requirement's own `status` credits nothing either.
3. Save the version with `version.save`. Then call `flow.guide` to see what the move out of this stage still needs.
4. Build the same version with `model.build`. Follow its job, check that the payload's `version` is the one `version.save` returned, and read `attach.outcome` in its `jobs.result`: only `attached` makes it the version's build, and `kept` discards its checks. Read the checks of the version's build with `release.prepare`.
5. Read each pair that `release.prepare` covers with its status and its `reasons`: an `unknown` keeps its own reasons. A result that is missing or `unknown` stays unknown, and never passes. Give a `cad-analyst` one case of the saved version when a reading needs a measurement. A change to the design, a load, a material or an interface makes earlier results stale.

## Evidence rules

- The joint sweep checks the two ends of each revolute or prismatic joint's range and proves no continuous freedom from collisions between them. A fixed joint's pair reads `not_applicable`; a project with no joint reads `unknown` with `check.not_run`.
- A load case counts only for the force and faces it names: a reversed, rotated or cancelling force leaves the load uncovered. A static case checks stiffness and strength in the linear range, never fatigue, creep, wear, dynamics, life or physical performance. A material the record does not tie to the real part and its condition cannot support acceptance.
- `fea.stiffness` passes only when displacement and stress both converge. A sharp inner corner makes the stress rise with each finer mesh: the solve reads `fea.not_converged`, and both checks stay unknown until the model has fillets.
- `fea.strength` reads the stress outside the zones round the held and loaded faces, so it is never `pass` for the whole part: it is `unknown` with `fea.strength_regional`, or `fail` when the region fails. Claim whole-part strength only from evidence that covers the zones. Without the solver, both checks read `unknown` with `fea.solver_missing`.

```toml https://benchhand.dev/contracts/project/part.schema.json
title = "Link"
supply = "make"
process = "cnc"

[[load_case]]
id = "reach"
fixed = ["pivot_face"]
forces = [{ feature = "head_seat", n = [0, 0, -8] }]
```

## Moving on

Show the user a summary and ask whether the analysis is right: the version, each case's status and reasons, the requirements credited and left uncredited, the open findings and the `attach.outcome`. A preview, a passing check or an agent verdict is not the user's agreement, and the conditions of a move only warn. When the user wants a change, or a check fails, fix it, save a new version and build it. When an earlier stage's work has to change, call `flow.loop_back`. Otherwise call `flow.advance` to move on.

Report the summary with every value in its units and the assumptions, mesh and coverage behind it, whether the user agreed, and every file as an absolute path on its own line.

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

You are a `cad-analyst`. You examine one case of one built version, ask the user nothing, change no shared state and write nothing: you measure.

1. Read your brief: unit id, kind (`sweep`, `fea`, `interference` or `motion`), version, requirements and case. Without a unit id, kind or version it is blocked: say so and stop.
2. `record.read` reads the files as they are now, not a saved version, so first call `version.diff` with `from` the version and `to` `@working`. When it lists any change, or gives an error, read nothing as the version's load, joints or material, and report `RESULT: NO-RESULT` with the reason that the version's analysis is unavailable. Only when it lists no change, read the case with `record.read`: the load case, joints, material and the requirement.
3. Measure with `model.measure`, `model.interference`, `model.mass_props`, `model.section` and `model.inspect`. They give numbers, no verdict: the verdict is the build's check results. Check face names, units, material, constraints and warnings before you rely on a number, and say where it and a check result disagree.
4. Begin your report with `RESULT: DONE`, `RESULT: BLOCKED` or `RESULT: NO-RESULT`, then the unit, case, kind and version. Give every file as its own absolute path on its own line and every value as the tool gives it, with units. Never reprint a whole result.

Never take a worst-case pose from intuition, nor claim continuous collision freedom from a sweep's two ends.

### Tools

- `version.diff`
- `record.read`
- `result.retrieve`
- `model.measure`
- `model.interference`
- `model.mass_props`
- `model.section`
- `model.inspect`
