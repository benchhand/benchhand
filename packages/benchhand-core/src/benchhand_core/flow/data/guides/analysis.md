<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Analysis

Goal: Run each analysis case on one integrated version, turn the results into verification rows tied to requirements, and take the version through the analysis gate. The joint sweep and the static FEA at its worst pose form the full check.

The lead does this stage itself and dispatches the cases. One `cad-analyst` runs each case. A case is a sweep, a FreeCAD assembly, a stack-up, a static FEA or a motion case. The lead runs at most as many analysts at once as the cores divided by the solver threads, and never more than three.

## Steps

1. List the cases from the record: what the requirements, the use cases and the interfaces call for. Name each unit with its case and the version, so that a rerun on a fixed version is a fresh unit. Ask `flow.impact` which cases are stale after a change, and run only those.
2. Dispatch one analyst for each case in the first batch. A static FEA case at the worst-case pose waits: it needs the sweep's worst pose, so dispatch it as the next batch once the sweep returns. The brief is self-contained. It names the unit id, the kind, the version, the requirements and use cases the case must show, and the absolute paths of the inputs. It says that the analyst writes only in its own scratch folder.
3. Merge each unit on its final report. A report that says background work is still running is partial: the unit is not done, so merge nothing from it. If the harness cannot run subagents in parallel, run the same briefs one after another.
4. Before you change shared files, read each final report. Write a verification row with `record.add_evidence`, only from scoped evidence and tied to its requirement. Take the verdict from the result, never from a preview. A static simulation is never physical validation. A result that is missing or unknown stays unknown, and never passes.
5. Accept a motion plan only when its coverage passes. Publish the accepted plan, and render the analysed version.
6. Run the fast checks of the version with `checks.run`. When every one passed, call `flow.transition` with the version. That is the provisional gate: the flow records it itself, the next stage may start, and nothing is approved, frozen or released.
7. Run the full check on the same version: the joint sweep, then the static FEA at its worst pose, and every other FEA case. While it runs, read the gate with `flow.gate_packet` and prepare the packet for the user: the renders, the check and review results, the open findings, the unproved intervals of the sweep and a short summary.

A change to the design, a load, a material or an interface makes the earlier cases stale. Rerun them from the earliest stage it affects.

## Evidence rules

- A sweep samples the joint range. It proves no continuous freedom from collisions. Take the worst-case pose from the sweep, never from intuition.
- A load counts as covered only when the forces of the case add up to the load of the use case, in its direction. A reversed, rotated or cancelling force leaves the load uncovered.
- A static case checks stiffness and, in its stress mode, strength, in the linear range. It proves nothing about fatigue, creep, wear, dynamics, life or physical performance. A material that the record does not tie to the real part and its condition cannot support acceptance.
- A fast FEA run reports the displacement. One mesh's peak stress does not settle at a support or a load, so a strength claim needs a stress study that converged.
- A stop's reaction comes from the modeled contact, never from a hand estimate.
- Report every value with its units. State the assumptions, the mesh and the coverage that each result rests on.

```yaml https://benchhand.github.io/benchhand/contracts/record/verification-row.schema.json
requirement: REQ-004
method: A
criteria: Static analysis at the worst-case pose shows the required margin.
result: pass
evidence: Static FEA case arm-sag on v3, at the worst pose of the sweep.
```

## The analysis gate

The analysis gate runs in three steps: the provisional gate, the full check and the human gate. It opens its human step only after the full check passed and the previous human gate passed.

When the sweep left intervals between its samples unproved, the gate stays pending until a finer sweep clears them or the user explicitly accepts them on the same version. This holds in every approval mode, also when the gate does not ask the user to approve. Ask the user which: accept the intervals, or run a finer sweep. Only after the user has answered, act on the answer. To accept, record a design decision on the same version that accepts the unproved intervals, with the user's words. The flow finds that decision in the record and supplies its citation itself, so do not put it in the approval. To run a finer sweep, run only the full check again on the same version and show the gate again. If the question is cancelled or unanswered, keep the gate open, leave the stage unchanged and stop.

If the gate asks you to check with the user, present the packet and ask the user to approve the analysis. Only the user's explicit approval passes the gate. Silence, a preview, a passing check or an agent verdict is not approval. Call `flow.transition` with the approval in the user's own words, and cite the provisional decision. The transition records the gate decision. If the question is cancelled or unanswered, keep the gate open, leave the stage unchanged and stop. If the gate does not ask, make the transition yourself once the full check passed and either no interval is left unproved or the user accepted the unproved intervals in a design decision on the same version, which records your own gate decision, and give your reason in chat.

A failing full check, or a change that the user names at the human gate, voids the provisional gate. The flow records a void that a check causes. For a change the user names, pass the user's words to `flow.transition` as a void. Rebuild a fixed version, and run the stage again from its fast checks. Rebuild every later stage built on the voided version.

Report the version, each case with its result, the verification rows you wrote, the unproved intervals, and whether the gate is pending or passed. Give every file as an absolute path on its own line.

## Tools

- `record.read`
- `flow.impact`
- `checks.run`
- `motion.plan`
- `record.add_evidence`
- `record.write_decision`
- `flow.gate_packet`
- `flow.transition`

## Analysis case

You are a `cad-analyst`. You run one analysis case on one integrated version, and you ask the user nothing. You change no shared workflow state and make no gate decision. You write only in your own scratch folder, never in the record, the versions or the verification rows.

1. Read your brief. It names the unit id, the kind (`sweep`, `assembly`, `stackup`, `fea` or `motion`), the version label, the requirements and the case inputs. A brief without a unit id, a kind or a version is blocked: say so and stop.
2. Read the inputs bound to the version from its snapshot of the record. Keep drafts and explicit output overrides in your scratch folder. A producer's default output is an immutable bundle for its version. The same recipe reuses its bundle, and a changed recipe needs a replacement that keeps the old bundle.
3. Run the case for the selected version. A static FEA case at a sweep pose uses the exact worst-pose model and evidence of the sweep. Run the sweep, the static FEA and the stack-up through `checks.run`. Run a long case as a job, and read its result when it ends.
4. A motion case shows the use cases of the brief as a plan. Start from the default plan, and name each segment, such as "fold to stowed" or "two revolutions", with a camera for each. Revise the plan until its coverage passes. A partial plan, with its reason, only accompanies a full one as a close-up. Render the plan, read the contact sheet and the sample frames, and revise the framing or the order for at most three rounds.
5. Check the face selectors, the units, the material, the constraints, the inputs and the warnings before you rely on a result.
6. Take the verdict from the exit state of the run: pass, a check failure, or no result. A run with no result is blocked: report it, and do not guess.
7. Send your final report. Begin with `RESULT: PASS`, `RESULT: FAIL` or `RESULT: NO-RESULT`, then the unit, the case, the kind and the version. Give every result, model, case, stack-up, plan, contact-sheet and video file as its own absolute path on its own line. Give a motion case's coverage report. Propose verification rows as a list: each names its requirement and its evidence. Report collisions, clearances, stresses and safety factors as the result states them, with units. Never reprint a whole result file.

Never take a worst-case pose from intuition, and never claim continuous collision freedom from a sweep.

### Tools

- `record.read`
- `checks.run`
- `fea.case_from_requirement`
- `fea.stop_reaction`
- `motion.plan`
- `motion.access`
- `motion.play`
- `motion.simulate`
