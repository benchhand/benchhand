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

## record.list

Use it when you have no tool of your own to list the project folder. It names every file a `version.save` would keep now, in path order, each with the `sha256` of its bytes. A file it leaves out is named by a warning, and `complete` is then false. While `next_cursor` is present, call again with `cursor` set to it. `complete` is true only for a reply that is the whole list; read `inventory_complete` for the list's own health. Read files with `record.read`.

## record.read

It reads one file at a time, as it is now in the project folder, never as a saved version holds it, so list the folder with your own tools first, or with `record.list`. Read before you write, so that you add to what is there and don't repeat it. Write a new file, such as a new part's `part.toml`, with your own editor. A large file comes in pages: call it again with `offset` set to `next_offset` until that is absent, and join the texts. When a page's `sha256` differs from the first's, the file changed: read it again from `offset` 0.

## record.edit

Use it to change a project file that exists and has a contract: `benchhand.toml`, `requirements.toml`, `assembly.toml`, `interfaces.toml`, `materials.toml`, `machines.toml`, `flow.toml` or a part's `parts/<PN>/part.toml`. Read the whole file with `record.read` first, and pass the `sha256` it returned as `start`, with the whole new text. Pass the `sha256` the edit returns as the next edit's `start`. When it gives `write.conflict`, someone saved the file after your read: read it again and make your change on what it holds now. Your own editor creates a new file, such as a new part's `part.toml`, since `record.edit` changes only a file that exists. Your editor also changes `spec.md` and a part's `model.py`, and `record.write_decision` writes a decision.

## version.save

Use it when the user wants to keep the project as it is now, after a change worth naming: pass a short `message` that says what changed, and a new `op_id`, a ULID you make for this save. Leave `version` out to take the suggested one, unless the user asks for another. When the reply is lost, call it again with the same `op_id`: it makes no second version. On an error with a payload, read its `published`: `false` means no version was made, and `true` means the version is saved and its settlement waits, so call it again with the same `op_id` to finish it. Read the `suggestion`'s reasons: one that is `ambiguous` is a change to confirm with the user. `save.no_change` means nothing changed since the last version. `save.checks_failed`: fix what its findings name, then save again. Create a machine with `machine.new` first when the reply says `machine.missing`.

## version.list

Use it to find the saved versions before you compare or restore one, and to see which version the next save follows.

## version.diff

Use it to show the user what changed between two saved versions, or between a saved version and the project as it is now (name that side `@working`), such as before a save or a restore: each change with the old and new value and the reason for its bump. `@working` reads the files without saving them or changing the project or its repository; while an interrupted restore is unfinished it is refused with `write.interrupted`.

## version.restore

Use it only when the user asks to go back to a saved version: it replaces the project's files with that version's. Benchhand drafts the files first, so nothing is lost. Pass a new `op_id`, made now; a retry with the same one returns the first reply, and `restore.aborted` means that restore was gone back on. When it gives `write.conflict` or `write.interrupted`, the restore stopped partway and its write plan blocks every benchhand write in this worktree: finish it with `write.replay`, as its note says, and tell the user which files it names and that `benchhand recovered list` shows the files it moved aside.

## write.replay

Use it when a call gives `write.interrupted`, or a restore stopped with `write.conflict`: it finishes the interrupted write plan, and every benchhand write waits until then. Always pass `direction`. Pass `resume` by default, which finishes the write the interrupted call meant to make. Pass `abort` only when the user asked to go back on that write, or when `resume` is refused: `write.checkout_changed` says git switched branches since, and a `write.conflict` you can't clear names a file an editor changed. Leave `folder` out. On `write.conflict`, tell the user which file it names and ask them to move it aside or make it equal the start or the goal, then call again. `write.result_recorded` means the plan already stored its reply in the other direction, such as the user's abort: call again with the direction its message names, and never try to reverse it.

## record.write_decision

Use it for a design decision, such as the route or the variant you choose. Record it with your reason, or with the user's words when the user chose. It writes the decision as proposed: only the user's approval, through `record.approve_decision`, accepts or rejects it. A move back to an earlier stage is `flow.loop_back`, which writes its own decision.

## record.write_exploration

Use it to record how the concepts change while you brainstorm. Open an exploration with `create` when brainstorming starts, and call `add_round` each time the set of concepts changes: give a fate to every concept the last round left open, and import a render as a concept's sketch. `update_round` corrects only the latest round; an earlier round is history. Set `chosen` only on a round that names a decision: it reads as recommended until the user approves that decision.

## record.approve_decision

Use it only to record the user's own answer to a proposed decision: who answered, the channel (`app` only for benchhand's own app form, `chat` for their words anywhere else, such as another tool's inbox), their words as a quote, and `accepted` or `rejected`, with the `decision_sha256` that `record.read` gave for the decision they read. Never approve a decision for the user.

## model.build

Use it to build a saved version: pass the `version`. The build runs as a job, so follow it with `jobs.status` until it ends, then read its result with `jobs.result`. Its `attach.outcome` says whether this attempt became the version's build; `release.prepare` reads the checks of the build that the version keeps.

## analysis.topopt

Use it to get a shape suggestion for a made part that has load cases: pass the `version`, the `build_job` of its build and the `part`. The run's load cases and material come from that saved version. It runs as a job, so follow it with `jobs.status`, then read the field's path, its record and the next action with `jobs.result`. The field is a suggestion, never a check: model the part by hand from it in its `model.py`, keeping the held and loaded features, save a version and build it with `model.build`, whose `fea.strength` and `fea.stiffness` judge the part. Never cite the field as evidence, and never put `topopt` in a requirement's `verified_by`.

## env.doctor

Use it before the first build and when a tool fails on the environment. It reports what is missing and the warm-up that `project.open` starts.

## jobs.status

Use it to follow a job that a tool started, with the job id of its handle, until the job ends. It only reads, and it never needs the user. While the job is queued or running, call it again at once with `wait_s` 50: each call answers as the job's stage changes or it ends, so never sleep or schedule a wake between calls. A build takes minutes. During a build, `provisional` lists what each ended stage found: if `fails` is true the build will fail, and `stages_left` names the stages to run: tell the user and fix the cause meanwhile. It credits nothing. With a shell, `benchhand jobs watch <job_id> &` follows it instead: act on its last line or its exit code (0 on pass), never on the launch. When the job has ended, read its result, the outcome.

## result.retrieve

Use it to read the rest of a result that a tool returned in part, with the handle that result gave. It only reads.

## jobs.result

Use it to read the kept result of a job that has ended, with the job id of its handle. A job that is still queued or running, or was interrupted, has no result yet, and the call refuses it. A build that gives no result produced none. It only reads.

## release.prepare

Use it to show the user what a release of a version holds before you ask for their approval: pass the `version`. It reads the version and its kept build and writes nothing. It is also how you read the checks of a build, as a summary, not each result. Its `save_checks` and `build_checks` results list in `covers` only the pairs that aren't `pass` or `not_applicable`, each with its status and its `reasons`; a pair that passed or doesn't apply is left out. A pair the build expected and didn't run is covered as `missing`. Each `must` requirement gets its own `requirements_met` result on its id, whose status and `credit` say whether measurement credits it. Show the whole view, every part of it that `result.retrieve` gives, and keep its `view_sha256` for `release.approve`. Confirm its `approver` with the user.

## release.approve

Use it only to record the user's own approval of the release gate view that they read. Pass their name as `by`, or, once they confirm the `approver` of `release.prepare`, no `by` and that `approver` echoed as `approver`, the `channel`, their words as the `quote`, and one waiver for each waivable pair with the user's reason. Pass the `view_sha256` of that view. Never approve a release for the user.

## release.compose

Use it after `release.approve` to write the release zip and its release tag: pass the `version`. When it stops with an error, read `publication` in its reply: `published` means the release is issued, and after `not_published` or `unknown` call it again. Call it again after `release.sign_failed` or a crash too: it finishes the stored approval.

## release.withdraw

Use it only when the user asks to drop an approval that `release.compose` hasn't issued: pass the `version` and the `pending_commit` that `release.approve` returned.

## version.verify

Use it after `release.compose`, and whenever the user asks whether a version or its release still holds: pass the `version`. It only reads. Report each check whose verdict isn't `pass`.


## serve.start

Use it to give the user the viewer: it returns the URL of the index of the kept builds and the explorations of the saved versions. The page reads a saved version, never the folder as it is now, so save a version first when the user should see a change.

## serve.stop

Use it to stop the viewer when the user is done with it. Tell the user first that the URL is going away.

## machine.list

Use it to see the machines of the user's library and of the project's `machines.toml`, and which machine each process of the project uses. A made part with a process and no machine gives `machine.missing`, with `machine.new` as the next action.

## machine.new

Use it to add the user's printer or press brake to their machine library, with the values the user gave. When a required field is missing it names each one and writes nothing: ask the user, then call it again. Never invent a value.

## model.measure

Use it to measure the exact distance between two references of a built version. It measures only and gives no verdict.

## model.interference

Use it to read the overlap volume of each pair of placed occurrences of a built version. It measures only: the interference verdict belongs to the `no_interference` check.

## model.mass_props

Use it to read each part's volume, centre of mass and mass in a built version. A part whose record names no material gets no mass. It gives no verdict.

## model.section

Use it to cut a built version by a plane and read the section's area and perimeter, with its drawing. It gives no verdict.

## model.inspect

Use it to inspect the validity, solids, faces and bounds of the parts of a built version. It is a report, never a check.
