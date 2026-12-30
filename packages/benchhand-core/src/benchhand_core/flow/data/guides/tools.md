<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Tool notes

Each heading below is a tool name, and the text under it says when to use that tool. A tool's descriptor says what the tool does and what it needs first. A guide that lists a tool shows its note here.

## flow.guide

Call it before you start work, when you join a project, and after every stage change. It names the stage, the conditions of each move out of it with their results, and the next action. A condition that fails or is unknown only warns: it says what is still missing, and it never blocks a move, a save or a build. Call it again when you are unsure what comes next.

## flow.advance

Use it to move the project to the next stage, with `to`, a stage that a move out of the current one leads to, and a new `op_id`. It moves the stage whatever the conditions say, and the reply lists each condition with its result, so tell the user what is still missing before you move on. Saves, builds and releases run at any stage. The release approval is the one step that waits for the user.

## flow.loop_back

Use it to go back to an earlier stage when the work there needs to change, such as a requirement that the layout showed is wrong. Pass the `stage`, a one-line `reason` and a new `op_id`. It writes the reason as a proposed decision with the stage change, so ask the user to approve that decision with `record.approve_decision`.

## project.open

Call it first in a session that has no project. With no arguments it reports the project the session is bound to. To bind the session, pass the absolute path of a folder that holds a project record. If it refuses because the folder holds no project, follow the create action when the response offers one. When it offers none, tell the user that creating a project is not available yet.

## project.questions

Use it at the specify stage to get the project-start questions with their defaults, so that you ask the user each one.

## project.record_profile

Use it after the user has answered the project-start questions, to record the answers in the project's profile. Never fill in an answer for the user.

## project.check_profile

Use it to check that the profile is settled before a build, and when validation reports a missing or unapproved profile.

## record.list

Use it when you have no tool of your own to list the project folder. It names every file a `version.save` would keep now, in path order, each with the `sha256` of its bytes. It lists a binary asset too, with its digest, though `record.read` gives text only. A file or folder it leaves out, such as a link or one past its size limit, comes with a warning that names it, and `complete` is then false: the list is partial. Then read the files you need with `record.read`, `benchhand.toml` first.

## record.read

It reads one file at a time, by its path in the project folder, so list the folder with your own tools first, or with `record.list`: `spec.md`, `benchhand.toml`, `requirements.toml`, `assembly.toml`, `interfaces.toml`, `materials.toml`, a part's `parts/<PN>/part.toml` and `model.py`, and a decision under `decisions/`. Read before you write, so that you add to what is there and don't repeat it. To create a file the project doesn't have yet, such as a new part's `part.toml`, write it with your own editor: `record.edit` changes only a file that exists.

## record.edit

Use it to change a project file that exists and has a contract: `benchhand.toml`, `requirements.toml`, `assembly.toml`, `interfaces.toml`, `materials.toml`, `machines.toml`, `flow.toml` or a part's `parts/<PN>/part.toml`. Read the file with `record.read` first, and pass the `sha256` it returned as `start`, with the whole new text. Pass the `sha256` the edit returns as the next edit's `start`. When it gives `write.conflict`, someone saved the file after your read: read it again and make your change on what it holds now. Your own editor creates a new file, such as a new part's `part.toml`, since `record.edit` changes only a file that exists. Your editor also changes `spec.md` and a part's `model.py`, and `record.write_decision` writes a decision.

## version.save

Use it when the user wants to keep the project as it is now, after a change worth naming: pass a short `message` that says what changed, and a new `op_id`, a ULID you make for this save. Leave `version` out to take the suggested one, unless the user asks for another. When the reply is lost, call it again with the same `op_id`: it returns the first reply and makes no second version. On an error with a payload, read its `published`: `false` means no version was made, and `true` means the version is saved and its settlement waits, so call it again with the same `op_id` to finish it. Read the `suggestion`'s reasons: one that is `ambiguous` is a change to confirm with the user. `save.no_change` means nothing changed since the last version. Create a machine with `machine.new` first when the reply says `machine.missing`.

## version.list

Use it to find the saved versions before you compare or restore one, and to see which version the next save follows.

## version.diff

Use it to show the user what changed between two saved versions, or between a saved version and the project as it is now (name that side `@working`), such as before a save or a restore: each change with the old and new value and the reason for its bump. `@working` reads the files without saving them or changing the project or its repository; while an interrupted restore is unfinished it is refused with `write.interrupted`.

## version.restore

Use it only when the user asks to go back to a saved version: it replaces the project's files with that version's. Benchhand drafts the files first, so nothing is lost. Pass a new `op_id`, made now; a retry with the same one returns the first reply, and `restore.aborted` means that restore was gone back on. When it gives `write.conflict` or `write.interrupted`, the restore stopped partway and its write plan blocks every benchhand write in this worktree: finish it with `write.replay`, as its note says, and tell the user which files it names and that `benchhand recovered list` shows the files it moved aside.

## write.replay

Use it when a call gives `write.interrupted`, or a restore stopped with `write.conflict`: it finishes the interrupted write plan, and every benchhand write waits until then. Always pass `direction`. Pass `resume` by default, which finishes the write the interrupted call meant to make. Pass `abort` only when the user asked to go back on that write, or when `resume` is refused: `write.checkout_changed` says git switched branches since, and a `write.conflict` you can't clear names a file an editor changed. Leave `folder` out. On `write.conflict`, tell the user which file it names and ask them to move it aside or make it equal the start or the goal, then call again. `write.result_recorded` means the plan already stored its reply in the other direction, such as the user's abort: call again with the direction its message names, and never try to reverse it.

## record.validate

Use it after you change the record, and before you ask for a gate, to find every error and fix it.

## record.add_requirement

Use it to record one requirement, with its criteria, its source and its verification method. Record a requirement only from what the user or a source states.

## record.add_part

Use it to record a part with its function, its material or an unknown, its service scope and its route.

## record.add_interface

Use it to record an interface between two parts, with its fit, its datums, its dimension states and how it is verified.

## record.add_bom_row

Use it to record one row of the bill of materials: the part number, its revision, its quantity, make or buy, its material, its process, its supplier and its mass. Take each value from the part record. Leave a value that no source gives empty, and never invent a part number, a price, a rating or a source.

## record.add_evidence

Use it to record evidence bound to a requirement, a subject and a condition. Record only what a check or test showed. An unknown stays unknown.

## record.write_decision

Use it for a design decision, such as the route or the variant you choose. Record it with your reason, or with the user's words when the user chose. It writes the decision as proposed: only the user's approval, through `record.approve_decision`, accepts or rejects it. A move back to an earlier stage is `flow.loop_back`, which writes its own decision.

## record.write_exploration

Use it to record how the concepts change while you brainstorm. Open an exploration with `create` when brainstorming starts, and call `add_round` each time the set of concepts changes: give a fate to every concept the last round left open, and import a render as a concept's sketch. `update_round` corrects only the latest round; an earlier round is history. Set `chosen` only on a round that names a decision: it reads as recommended until the user approves that decision.

## record.approve_decision

Use it only to record the user's own answer to a proposed decision: who answered, the channel, their words as a quote, and `accepted` or `rejected`, with the `decision_sha256` that `record.read` gave for the decision they read. Never approve a decision for the user.

## model.build

Use it to build a saved version: pass the `version`. The build runs as a job, so follow it with `jobs.status` until it ends, then read its checks with `jobs.result`.

## analysis.topopt

Use it to get a shape suggestion for a made part that has load cases: pass the `version`, the `build_job` of its build and the `part`. The run's load cases and material come from that saved version. It runs as a job, so follow it with `jobs.status`, then read the field's path, its record and the next action with `jobs.result`. The field is a suggestion, never a check: model the part by hand from it in its `model.py`, keeping the held and loaded features, save a version and build it with `model.build`, whose `fea.strength` and `fea.stiffness` judge the part. Never cite the field as evidence, and never put `topopt` in a requirement's `verified_by`.

## env.doctor

Use it before the first build and when a tool fails on the environment. It reports what is missing and the warm-up that `project.open` starts.

## jobs.status

Use it to follow a job that a tool started, with the job id of its handle, until the job ends. It only reads, and it never needs the user. Poll it while the job is queued or running. When the job has ended, read its result.

## selection.assess

Use it at the intent stage on the recorded alternatives, before you recommend a route. It only reports. Run it again when its inputs change.

## concept.add_variant

Use it to add a variant to the concept scene. Keep at most four live.

## concept.set_primitive

Use it to add or change the primitive shapes of a variant. Keep node ids stable across variants.

## concept.check

Use it after every edit of the scene, and fix every error before you show the user.

## concept.snapshot

Use it to save an image of a live variant, for the user to compare.

## layout.from_concept

Use it once, after the variant gate has passed and the chosen variant is named. It does not work before that.

## preview.serve

Use it to start one viewer for the scene directory, and give the user its URL. Each saved edit reloads the open viewer.

## preview.stop

Use it to stop the viewer when the gate has passed or the session ends. Tell the user first that the URL is going away.

## flow.impact

Use it after a change, to see which parts, dependents, cases and checks the change makes stale. Run only the stale ones again, and recheck from the earliest stage the change affects.

## checks.run

Use it to run the checks that the flow selects for a version, in their fail-fast order, and to read their results. Run it after you build a version, before a provisional gate, for the full check, and again for any result that has gone stale. A changed-only check or a smoke sweep is not a full check.

## result.retrieve

Use it to read the rest of a result that a tool returned in part, with the handle that result gave. It only reads.

## jobs.result

Use it to read the kept result of a job that has ended, with the job id of its handle. A job that is still queued or running, or was interrupted, has no result yet, and the call refuses it. A build that gives no result produced none. It only reads.

## fea.case_from_requirement

Use it to write a finite-element case from a requirement: the part, the supports, the loads and the mesh, with the load of the use case. Check the face selectors and the units before you run the case.

## fea.stop_reaction

Use it for the reaction of a hard stop that a load path depends on. It reads the modeled contact, never a hand estimate. Run it before a finite-element case that names the stop's reaction.

## motion.plan

Use it to write a motion plan from the use cases, with named segments and a camera for each, and to check that the plan covers them. Revise the plan until its coverage passes.

## motion.access

Use it to check that an assembly step has its insertion path and its tool access. Nominal motion and a seated final geometry do not prove either.

## motion.play

Use it to check the play and the clearance of a joint or an interface against its criterion.

## motion.simulate

Use it to simulate a mechanism in the assembly solver. In limit mode it refuses an assembly with coupled joints, because it would drive them independently. In cross-check mode it checks the coupled joints against the frames of the plan that you supply. Joint values that you drive, or that the plan supplies, are not independent evidence. Only what the solver solved counts.

## recheck.verify

Use it before you commit a change to the record, to check that the stamp of the last full recheck still matches the record. A refusal names the reason. Fix it, and verify again.

## evidence.digest

Use it at the design freeze, after you sealed the version and its required evidence is accepted. Name the sealed version: without one it takes the latest seal, and it refuses a version that is not sealed. The freeze records the digest beside the hash of the sealed manifest.

## version.seal

Use it at the design freeze, before the evidence digest, to snapshot the record and the latest build outputs of a version. The user approves the sealed manifest, and the approval carries its hash.

## docset.build

Use it at the release, after the user approved the release gate; the release iteration of `checks.run` runs it. It builds the guides that the record derives for the frozen version and the revision, with the UTC date of the release run. It states only what the record states, and infers no tool or process setting.

## release.package

Use it at the release stage, after the user has approved the release gate; the release iteration of `checks.run` runs it. It seals the package of the frozen version for a revision, and it refuses and seals nothing while an item is missing, stale or failing. Never reuse a revision.

## work.init

Use it to open the scratch workspace of one unit of work, and name every part number the unit may change. The unit writes only there, and the shared record stays untouched. If the workspace exists, resume it only for a retry that the brief names. Otherwise open it again clean.

## work.deliver

Use it when the scratch build of the unit passed, to hand the unit's own part directories to the lead. It accepts only the source files of the part numbers that the workspace named, and it refuses and writes nothing when a conflict exists. Never retry a refusal by copying files by hand: report the unit as blocked.

## fits.lookup

Use it to read the limits and the deviations of a fit, such as 5 H7/p6, and the clearance or the interference that it gives, before you record the fit on an interface. It only reads. The stack-up check runs through `checks.run`.

## parts.search

Use it to search the parts data for a purchased part. A hit gives a lead. Verify the identity, the rating and the interface against the record of the manufacturer or the supplier, and cite that source.

## parts.show

Use it to read one part that a search found, with its source. Cite the source, never the search.

## bom.rollup

Use it in a scratch workspace to draw up the rows of the bill of materials from the assembly and the part records. It writes its rows under the scratch folder, never over the record's bill of materials. The lead applies the rows.
