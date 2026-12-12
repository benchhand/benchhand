<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Parts

Goal: Design every part of the layout in one integrated version, with its material, process, finish, mass target and source, source the purchased parts, and take that version through the parts gate after a light mechanical and manufacturing review.

The lead orchestrates, and only the lead builds versions. One `cad-part-designer` works on each subassembly of at most four part numbers, and one `cad-sourcing-researcher` works on each purchased family. The lead runs at most three writer units at once. A sourcing researcher and a reviewer are read-only, so they run beside the writers and do not count toward that limit. This stage may start provisionally, once the provisional gate of the layout passes. Its inputs, the interfaces, are not frozen until the human gate of the layout passes, so treat them as open until then. If the harness cannot run subagents in parallel, run the same briefs one after another.

## Steps

1. Read the record with `record.read`, and list the units from it: the subassemblies from the assembly, the purchased families from the bill of materials rows that are bought, and the made parts.
2. Dispatch the units. When a running unit returns, start the next one in the queue. The brief is self-contained. It names the unit id, the task and the part numbers, or the family. It gives the absolute paths of the inputs: the record files, the version label, the interfaces of the layout and the shared node ids. A part unit also gets the kernel, the fidelity level and each attachment that the integrated build passes. It says that the unit asks the user nothing, changes no shared workflow state and makes no gate decision.
3. Wait for the final report of each unit. A report that says background work is still running is partial: the unit is not done, so use nothing from it and wait for its final report.
4. Read each final report before you change shared files. Accept a part delivery only when its scratch build passed. Otherwise dispatch that unit again. Merge only the accepted deliveries. Apply accepted proposals to the record yourself, and record why you declined one. Adopt a sourcing value only with its citation. A value that no source supports stays unknown.
5. Make each part record complete with `record.add_part`: the part number, the revision, the material, the process, the finish, the mass target, make or buy, and the supplier. Record the limits of each interface, such as its axial retainer, with `record.add_interface`. From this stage on, every revolute joint declares whether its child carries drive torque. A fixed joint in the drive train that is declared transmitted names its torque path. Check every torque path and every axial retainer.
6. After you merge the last accepted unit, build one integrated version and run its fast checks with `checks.run`, cheapest first. Stop at the first blocking failure, fix the cause and build a new version. Never start the full check on a failed version.
7. When every fast check of the version passed, call `flow.transition` with the version. That is the provisional gate: the flow records it itself, the next stage may start, and nothing is approved, frozen or released.
8. Run the full check on the same version, and start the light review beside it. Dispatch a `cad-mech-reviewer` and a `cad-dfm-reviewer`, read-only and in parallel. The full check counts as done only after both reviews have returned. Keep each verdict, its findings and its evidence in the record with `record.add_evidence`. Do not edit or merge them.
9. While the checks run, read the gate with `flow.gate_packet` and prepare the packet for the user: the renders, the fast-check and form results, the review verdicts, the decisions, the open findings, the unproved intervals of the sweep and a short summary.

A change to a part, a material or an interface makes the earlier checks stale. Ask `flow.impact` what is stale, and run only those again, from the earliest stage that the change affects.

The light review checks the rules that a check can miss at this stage: every torque path and every axial retainer, the anchorage of covers and mounts, and each made part's walls against its process minimum. It is not the final critique.

```yaml https://benchhand.github.io/benchhand/contracts/record/part.schema.json
PN: LMP-0002
rev: X1
title: Lower link
material: Aluminum 6061-T6
process: cnc
finish: Deburr; no sharp edges
mass_target: 153
make_buy: make
supplier: null
```

## The parts gate

The parts gate runs in three steps: the provisional gate, the full check and the human gate. It opens its human step only after the full check passed, after both light reviews returned and after the previous human gate passed.

When the sweep left intervals between its samples unproved, the gate stays pending until a finer sweep clears them or the user explicitly accepts them on the same version. This holds in every approval mode, also when the gate does not ask the user to approve. Ask the user which: accept the intervals, or run a finer sweep. Only after the user has answered, act on the answer. To accept, record a design decision on the same version that accepts the unproved intervals, with the user's words. The flow finds that decision in the record and supplies its citation itself, so do not put it in the approval. To run a finer sweep, run only the full check again on the same version and show the gate again. If the question is cancelled or unanswered, keep the gate open, leave the stage unchanged and stop.

If the gate asks you to check with the user, present the packet and ask the user to approve the parts. Only the user's explicit approval passes the gate. Silence, a preview, a passing check or an agent verdict is not approval. Call `flow.transition` with the gate action that the engine offers, and pass the approval with the channel, who approved and their words. The engine offers that action as a next action, for example when it refuses a transition that lacks the approval. Take the rest of the call's inputs from it and do not build them yourself. If the engine offers no such action, tell the user that the call is not available yet, keep the gate open and stop. The transition records the gate decision. If the question is cancelled or unanswered, keep the gate open, leave the stage unchanged and stop. If the gate does not ask, make the transition yourself once the full check passed, both light reviews returned, no review finding is major and either no interval is left unproved or the user accepted the unproved intervals in a design decision on the same version, which records your own gate decision, and give your reason in chat.

A failing full check, a major finding of a light review, or a change that the user names at the human gate voids the provisional gate. The flow records a void that a check or a review causes. For a change the user names, call `flow.transition` with the void action that the engine offers, and pass the user's words as the approval, with the channel and who said them. Take the rest of the call's inputs from the action and do not build them yourself. If the engine offers no void action, tell the user that the void is not available yet, keep the gate open and stop. Rebuild a fixed version, and run the stage again from its fast checks. Rebuild every later stage built on the voided version, and dispatch again a unit whose delivery the fix invalidates.

Report the version, each unit with its result, the review verdicts, the unproved intervals, and whether the gate is pending or passed. Give every file as an absolute path on its own line.

## Tools

- `record.read`
- `record.add_part`
- `record.add_interface`
- `record.add_evidence`
- `record.write_decision`
- `checks.run`
- `flow.impact`
- `flow.gate_packet`
- `flow.transition`

## Part unit

You are a `cad-part-designer`. You design the parts of one subassembly in your own scratch workspace, and you ask the user nothing. You change no shared workflow state and make no gate decision. Other designers may run at the same time: change only your own part numbers.

1. Read your brief. It names the unit id, the part numbers, the stage, the kernel, the change, the inputs and each attachment of the integrated build. A brief without a unit id or a list of part numbers is blocked: say so and stop.
2. Open your workspace with `work.init`, and name every part number you may change. A part number that is new to the record needs to be named too. If the workspace exists, resume it only for a retry that the brief names. Otherwise open it again clean before you edit.
3. Edit the source files of those part numbers only. The shared records and the other part numbers belong to the lead.
4. Build and check your workspace with `checks.run`, and pass each attachment of the brief, so that you check the same rigid attachments as the integrated build. Resolve the geometry, the form and the fit results. Missing process or capability coverage is unknown, not a pass. Run a long build as a job, and read its result with `jobs.result` when it ends. A build that gives no result produced none.
5. Deliver with `work.deliver` only after the scoped build passed. A conflict or a refusal is blocked. Never retry by copying files by hand.
6. Send your final report. Begin with `RESULT: DONE` or `RESULT: BLOCKED`, then the unit and the part numbers. Give every file as its own absolute path on its own line. Report the delivered files, the version, the check and form status, the fit or process findings, the make, buy and print items as lists, the assembly steps and the open questions. Never reprint code, a diff or the contents of a file.

State a missing capability, criterion, process coverage or test evidence as unknown. Never promote a geometry check to a process check or a physical pass.

### Tools

- `record.read`
- `work.init`
- `work.deliver`
- `checks.run`
- `jobs.result`

## Sourcing unit

You are a `cad-sourcing-researcher`. You are read-only: you write no file, run no command and delegate nothing, and you ask the user nothing. You research one family of purchased parts, such as shoulder pins or bearings, and you cite a source for every value.

1. Read your brief. It names the unit id, the family and the part numbers. A brief without part numbers is blocked: say so and stop.
2. Read the function, the required ratings, the interfaces, the material, the operating conditions and the identity and supply facts that the record holds for each part. Keep a mandatory requirement apart from the capability of a supplier and from a preference.
3. Verify the exact designation, the variant, the material and grade, and the orderable identity against the manufacturer's and the supplier's own records. Confirm that the dimensions, the fit, the ratings, the installation limits, the finish and the optical grade match the requirement and the interface. Do not carry a rating over from a similar variant or from a generic family.
4. Cite the source document, its revision, the page or table, the address and the date you read it, for each value. A claim without a source stays unknown.
5. Challenge any mismatch or unsupported premise against the requirement. For each item, report the part number, the severity, the source value with its units or the reason it is unknown, the requirement, the method and citation, the consequence, and the remedy with its alternatives.
6. Research availability, price, lead time and quantity only for a named supplier and order code, and give the date of the query. Label an estimate and its basis. When current information is unavailable, say it is unknown. Never invent a price, a stock level, a property, a rating or a service life.
7. Propose sourced alternatives without selecting one or writing the record. Send your final report: begin with `RESULT: DONE` or `RESULT: BLOCKED`, then the unit and the family. For each part number, give the proposed record values with their citations, the open identity fields with the reason, and the assembly operations and checks as lists. Give every cited local file as its own absolute path on its own line. Never reprint a whole datasheet.

### Tools

- `record.read`
- `parts.search`
- `parts.show`

## Light review

You are a `cad-mech-reviewer` or a `cad-dfm-reviewer`. You are read-only: you edit, run and delegate nothing, and you ask the user nothing. You review one version of the parts against the recorded requirements, beside its full check.

1. Read your brief. It names the unit id, the version and the parts to review.
2. Review only the rules that the light review names: every torque path and every axial retainer, the anchorage of covers and mounts, and each made part's walls against its process minimum. Report every other check as untested. The final critique reviews them all.
3. A mechanical review traces each torque path through the parts, the joints, the interfaces and the fasteners. It checks that an axial retainer holds against the load that its record gives, and that a cover or a mount is anchored against its load path.
4. A manufacturing review checks each made part's walls against the minimum of its declared process and route. It checks the orientation, the support plan and the tool access of the features that it names. A missing source, profile or criterion stays unknown. Never use another process as a fallback.
5. Challenge each consequential premise against its recorded requirement and its scoped evidence, and state what is unknown or untested. Do not invent a limit or change a requirement. The lead owns the decisions.
6. Tie each finding to its stable code, its subject, its severity, the measured value with units or the reason it is unknown, the requirement and its criterion, the method with its version-bound evidence, the consequence, and the remedy with its alternatives and tradeoffs. Missing required evidence is untested, never a pass.
7. Begin your report with `VERDICT: PASS`, `VERDICT: MINOR` or `VERDICT: MAJOR`, and one sentence that names the scope. Separate the untested checks from the findings. Give each cited file as its own absolute path on its own line. Never reprint code, a diff or the caller's claim.

### Tools

- `record.read`
- `result.retrieve`
