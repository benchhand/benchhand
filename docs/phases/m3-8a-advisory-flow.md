# M3.8a: the advisory flow engine, standalone of the build job

Bead `bhn-ni4ib.38`, a slice of M3.8 (`bhn-ni4ib.9`). Design-v8.7 section 5 (Flow graph) and section 14, M3.8. Written against `origin/main` at `1c6925897`.

## What was on main already

- The flow loader on TOML (M2.13): `flow/loader.py`, `HostFlowCel`, the `flow.condition` scope, the shipped `flow/data/flow.toml` and `FlowConditionActivation` in `contracts/flow/activation.tsp`.
- The `fidelity` rule list on TOML (M2.14), with its bundle.
- The write-plan engine, with `PlanKind.flow_loop_back` and the result kind `flow` in the store contracts, and the decision writer (M2.12).
- `[flow] stage` in `contracts/config/benchhand.tsp`, which `project.open` read. `flow.guide` returned the stage and one next action, `env.doctor` (`STUB(M3.8)`).

No part of the engine itself was there: no activation over v8's facts, no evaluation of a transition, and no `flow.advance` or `flow.loop_back`.

## What shipped

- **The activation** (`flow/advisory.py`). It loads the project's flow and builds one `FlowConditionActivation` from what the folder and its store hold, and writes nothing. It reads `stage` from `[flow] stage`, or takes the first stage. `record` holds the ids of `requirements.toml` and `interfaces.toml` and the part numbers. `requirements` gives each requirement with the outcome `unknown`. `decisions` gives each decision with its status as read. `version` is the newest mainline version and the save checks of its `checks.json`, and `rules.outputs.fidelity` is the shipped list's output.
  - `build` is left out, so a condition that reads it is `unknown` with the reason "it reads build, and no build result of the newest version is read yet", never met. M3.8 wires in M3.7's results.
  - A fact that can't be read is unknown, never guessed. A `requirements.toml` that doesn't load, an emptied one included, makes every condition over `record` or `requirements` unknown, with the file's finding as the reason.
- **`flow.guide`** evaluates each condition of each transition out of the stage. It returns them as `conditions`, with the stage's `fidelity`. For each one that fails or is unknown it gives a `flow.condition_unmet` warning that carries the condition's message and its `next` as the action. The next actions add the tool that the `next` names. A flow.toml that doesn't load gives its findings as warnings.
- **`flow.advance(to, op_id)`** moves `[flow] stage` along a transition out of the current stage, whatever its conditions say. It is a one-path write of `benchhand.toml` from the bytes the call read, so an editor save in between is `write.conflict`. The reply lists the transition's conditions, with the same warnings. A `to` that no transition out of the current stage names is refused with `flow.no_transition`.
- **`flow.loop_back(stage, reason, op_id)`** moves `[flow] stage` to an earlier stage and evaluates no condition. It adds a `proposed` decision titled for the move, with `affects = ["flow"]` and a body that names both stages and the reason. Both files change in one write plan, with the intent `flow.loop_back`, run as a decision retitle is. `--resume` and `--abort` finish a killed one. A retry of its `op_id` returns the stored reply. A blank reason is `flow.reason_missing`, and a stage that isn't earlier is `flow.not_earlier`.
- **Contracts.** `flow/advance` and `flow/loop-back` are new, at 0.1.0. `flow/guide` 0.5.0 adds `GuideCondition`, `conditions` and `fidelity`. `store/result` 0.3.0 gives `PlanReply` a `stage`, so a retry returns the stage without reading a commit that a later draft leaves unreachable.
- **Guides [C-29].** `tools.md` has notes for `flow.advance`, `flow.loop_back`, `record.approve_decision` and `model.build`, and none for `flow.transition` or `flow.gate_packet`. Every stage guide names the v8 tools in their place. A step that passed a gate now tells the agent to show the user the summary, move on with `flow.advance`, or go back with `flow.loop_back`. `record.read` and `record.edit` already say that the agent's own editor creates a new part's files.

## Verified on a copy of lamp-fdm

A copy of `tests/fixtures/lamp-fdm` in a new repository, at `specify` with `requirements.toml` emptied, served by `benchhand mcp` from this checkout's environment over stdio:

- `project.open` with `init` and `adopt_repository` gave `ok`.
- `flow.guide` gave `ok`, stage `specify`, fidelity `F0`, and two `flow.condition_unmet` warnings: "no requirement is written yet" with `record.edit(requirements.toml)`, and "no interface is written yet" with `record.edit(interfaces.toml)`. Both conditions read `unknown`, because `requirements.toml` doesn't load (`record.empty`).
- `flow.advance(to="concept")` gave `ok` from `specify` to `concept`, with the same two warnings, and `benchhand.toml` then held `stage = "concept"`.
- `flow.advance(to="release")` gave `refused`, `flow.no_transition`.
- After `flow.advance(to="layout")`, `flow.loop_back("specify", reason)` gave `ok`. It wrote `decisions/DR-001-loop-back-from-layout-to-specify.md` as `proposed`, with `affects = ["flow"]` and a body that names both stages and the reason, and it moved the stage to `specify`. The same call again returned the same payload. A loop back to `parts` gave `flow.not_earlier`, and one with a blank reason gave `flow.reason_missing`.

## Decisions made without the owner, to confirm

1. **The check lists aren't judged when the engine loads the flow.** `load_flow` needs the registry's check ids, and no helper on main lists them, including the process plugins'. The engine passes the entries that flow.toml itself names, so `check.unknown_id` stays the save's finding (C-01), and a guide never fails on a check list.
2. **An emptied `requirements.toml` makes the interface condition unknown too.** Both read `record`, and the activation can't mark one field of it absent. A file of comments only loads, and its condition then fails while the interface condition passes.
3. **`flow.advance` stores no result.** A retry after the move landed reads the new stage and is `flow.no_transition`. The design asks for a retry by `op_id` only of the loop back.
4. **The moves live in `project/stage_moves.py`**, beside the decision writer whose site and lock they use. The flow catalogue's lint allows only its own codes in `flow/`.
5. **The guides' gate prose is trimmed to the v8 tools.** Each step names `flow.guide`, `flow.advance` or `flow.loop_back`, but the gate sections (provisional and human steps, unproved intervals, "if the gate asks") still describe v4's gates. Their tests that asserted the gate action and void action retired, and the others now assert the v8 wording.

## Tests

| Acceptance | Test | On `origin/main` |
|---|---|---|
| At `specify` with `requirements.toml` emptied, `flow.guide` returns `flow.condition_unmet` with the message and `next` | `flow/test_advisory_flow.py::test_the_guide_at_specify_with_requirements_emptied_warns_with_the_condition_s_message_and_next` | fails |
| `flow.advance(to="concept")` moves the stage anyway, with the same warning | `test_advance_to_concept_moves_the_stage_anyway_with_the_same_warning`, `test_advance_keeps_every_other_byte_of_benchhand_toml`, `test_advance_from_a_project_with_no_stage_adds_flow_stage` | fail |
| No reply refuses anything for a condition; a save runs at any stage | `test_a_save_runs_at_any_stage_and_refuses_nothing_for_a_condition` (ground, specify) | passes: saves never read the stage |
| A condition over `build` is `unknown` with its reason, never true | `test_a_condition_that_reads_build_is_unknown_with_its_reason_never_met`, `test_after_a_save_the_version_condition_reads_its_save_checks` | fail |
| At `parts`, `flow.guide` reports `F2` from `fidelity` | `test_at_parts_the_guide_reports_f2_from_the_fidelity_list` | fails |
| The loop back writes a `proposed` DR-nnn naming both stages and the reason, and moves the stage | `test_loop_back_from_layout_writes_a_proposed_decision_naming_both_stages_and_moves_the_stage` | fails |
| A blank reason gives `flow.reason_missing`, a later stage `flow.not_earlier` | `test_a_blank_reason_is_reason_missing_and_nothing_is_written`, `test_a_stage_that_isnt_earlier_is_not_earlier_and_nothing_is_written` | fail |
| Killed after each path, `--resume` and `--abort` each leave both files at one side | `flow/test_loop_back_kills.py::test_a_loop_back_killed_after_each_path_ends_with_both_files_at_one_side` | fails |
| A retry with the `op_id` returns the first reply | `test_a_retry_of_a_loop_back_s_op_id_returns_the_first_reply_and_writes_nothing` | fails |
| `flow.advance` to a stage with no transition gives `flow.no_transition` | `test_advance_to_a_stage_no_transition_from_the_current_one_names_is_no_transition` | fails |
| The guides name the v8 flow tools [C-29] | `guide/test_guide_content.py::test_no_guide_names_a_retired_flow_tool`, `test_the_flow_notes_name_the_advisory_moves_and_the_proposed_decision` | fail |

The three tests that run a named save or a forked server take 1.3 s to 1.7 s and are listed in `tests/heavy-tests.txt`.

## Not done

- The build facts: a condition over `build` sees M3.7's results for the newest version. M3.8 keeps that wiring and its acceptance line.
- "A build at `concept` runs": a build is M3.7's job, which no condition gates; this slice adds no build test.
- The project's own rule lists (`[rules.<name>]`) aren't read into `rules.outputs`; a condition that reads one is unknown.
- The start questions of `record/profile/` at the first stage aren't returned by `flow.guide`.
- The v8 rewrite of the guides' gate sections (decision 5).
