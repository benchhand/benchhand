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
  - A fact that can't be read is unknown, never guessed. A `requirements.toml` that doesn't load, an emptied one included, makes every condition over `record` or `requirements` unknown, with the file's finding as the reason. So do a `parts/` or `decisions/` that can't be listed, a newer save whose manifest can't be read, and a flow.toml that names rule lists of its own.
- **`flow.guide`** evaluates each condition of each transition out of the stage. It returns them as `conditions`, with the stage's `fidelity`. For each one that fails or is unknown it gives a `flow.condition_unmet` warning that carries the condition's message and its `next` as the action. The next actions add the tool that the `next` names. A flow.toml that doesn't load gives its findings as warnings.
- **`flow.advance(to, op_id)`** moves `[flow] stage` along a transition out of the current stage, whatever its conditions say. It is a one-path write of `benchhand.toml` from the bytes the call read, so an editor save in between is `write.conflict`. The reply lists the transition's conditions, with the same warnings. A `to` that no transition out of the current stage names is refused with `flow.no_transition`.
- **`flow.loop_back(stage, reason, op_id)`** moves `[flow] stage` to an earlier stage and evaluates no condition. It adds a `proposed` decision titled for the move, with `affects = ["flow"]` and a body that names both stages and the reason. Both files change in one write plan, with the intent `flow.loop_back`, run as a decision retitle is. `--resume` and `--abort` finish a killed one. A retry of its `op_id` returns the stored reply. A blank reason is `flow.reason_missing`, and a stage that isn't earlier is `flow.not_earlier`.
- **Contracts.** `flow/advance` and `flow/loop-back` are new, at 0.1.0. `flow/guide` 0.5.0 adds `GuideCondition`, `conditions` and `fidelity`. `store/result` 0.3.0 gives `PlanReply` a `stage`, so a retry returns the stage without reading a commit that a later draft leaves unreachable.
- **Guides [C-29].** `tools.md` has notes for `flow.advance`, `flow.loop_back`, `record.approve_decision` and `model.build`, and none for `flow.transition` or `flow.gate_packet`. Each Tools list of the 14 stage guides names only tools of the generated registry's v8 view (`v8_tool_names`), as `test_every_tools_list_of_a_guide_names_only_tools_a_v8_session_offers` checks (bead `bhn-sixqf`). A step that passed a gate now tells the agent to show the user the summary, move on with `flow.advance`, or go back with `flow.loop_back`. `record.read` and `record.edit` already say that the agent's own editor creates a new part's files.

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
5. **The guides' gate prose is trimmed to the v8 tools.** Each step names `flow.guide`, `flow.advance` or `flow.loop_back`. The sections that said a gate stays pending, or that a provisional gate lets the next stage start, are gone, since the conditions only warn. The consent rules (ask the user, wait for the answer) still speak of the intent, variant, freeze and release gates. Their tests that asserted the gate action, the void action, the interval acceptance and the seal retired, and the others now assert the v8 wording.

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

## Review round 1 (PR #1180, r1)

Each fix has a regression test that fails on `6090056a`, run in a scratch worktree of that commit.

| Finding | Fix | Test |
|---|---|---|
| P1 1: a moved project read another project's save checks | `_save_checks` reads `checks.json` in the folder the version's tag records, `tag.folder` | `project/test_named_save_renamed.py::test_the_guide_reads_a_versions_save_checks_where_its_tag_found_it_never_another_projects` |
| P1 2: a loop back's resume could add a second decision of the id an editor gave another file | `plan._own_decision_paths` covers `flow.loop_back`, so the shared id check that `replay` and `replay_directions` make refuses the resume | `flow/test_loop_back_kills.py::test_a_loop_back_killed_before_its_paths_never_resumes_over_a_decision_an_editor_gave_its_id` |
| P1 3: `flow.advance` could write into a worktree added at the moved one's path | both moves run `recheck_handle` under the lock before any recovery or write, as `write.replay` does | `test_advance_on_a_handle_whose_worktree_was_replaced_while_it_waited_for_the_lock_is_stale_open` |
| P1 4: a stage id longer than a title gave a decision that doesn't load | the title cuts each id to 200 characters, the body names both in full, and the decision is judged by `parse_decision` before the plan starts; the fidelity list isn't asked about a stage that is no record stage | `test_a_loop_back_from_a_stage_whose_id_is_longer_than_a_title_adds_a_decision_that_loads` |
| P1 5: a move could write a `benchhand.toml` past its 4 MiB cap | both moves check the edited bytes against the cap before any write: `record.too_large` | `test_a_move_whose_benchhand_toml_would_pass_its_cap_is_too_large_and_writes_nothing` (advance, loop back) |
| P1 6: a `next` that names no tool made the guide `guide.fragment_invalid` | a `next` becomes a next action only for a tool of the v8 view with a tool note; otherwise it stays the warning's action | `test_a_condition_whose_next_names_no_tool_the_guide_can_give_stays_a_warning` |
| P1 7: the guide evaluated the first shipped stage, the advance the flow's own first | the guide evaluates the stage the project's own flow is at, as the advance does; only the fragment falls back to the first shipped stage | `test_guide_and_advance_read_the_stage_of_the_projects_own_flow_when_benchhand_toml_names_none` |
| P1 8: a folder under `parts/` with no loadable `part.toml` counted as a part | a part counts only with a `part.toml` that loads; one that doesn't makes `record` unknown | `test_a_folder_under_parts_without_a_part_toml_that_loads_is_no_part` |
| P2: an unreadable fact stopped the guide | a decision counts only when it loads, and each fact that breaks its model is unknown with a reason and stops nothing else | `test_a_decision_that_parses_but_breaks_its_contract_makes_only_decisions_unknown`, `test_a_save_check_row_that_breaks_its_contract_makes_only_version_unknown` |
| P2: the stage guides named tools a v8 session lacks | see below | `guide/test_guide_content.py::test_every_tools_list_of_a_guide_names_only_tools_a_v8_session_offers` |

The CI failures at `6090056a` are fixed too: `contracts/flow/advance.tsp` is formatted, the guide descriptor test reads the version from the generated schema, the two new test modules have inventory rows, and the guide contract test pins 0.5.0. The F6, F7 and F8 fuzz tables now give the two moves their result on the prototype's layout, `flow.migration.no_project`; those 23 merge-queue failures were there at `6090056a` too.

### Tools dropped from the stage guides (`bhn-sixqf`)

`record.add_*` became `record.edit`, and `checks.run` became `version.save`'s save checks or `model.build`'s build checks (the guide adds `model.build` itself where the rule list selects it). These have no v8 tool and are gone, with the prose that relied on them:

- ground: `record.add_requirement`.
- intent: `record.add_requirement`, `selection.assess` (and its assessment step).
- specify: `project.questions`, `project.record_profile`, `project.check_profile`, `record.add_requirement`, `record.add_part`, `record.add_interface`, `record.add_evidence`.
- concept: `concept.add_variant`, `concept.set_primitive`, `concept.check`, `concept.snapshot`, `preview.serve`, `preview.stop`. The variant unit lists `record.read`.
- layout: `layout.from_concept`, `record.add_part`, `record.add_interface`, `record.add_bom_row`, `checks.run`.
- parts: `record.add_part`, `record.add_interface`, `record.add_evidence`, `checks.run`, `flow.impact`, `work.init`, `work.deliver`, `parts.search`, `parts.show`.
- detail: `record.add_interface`, `fits.lookup`, `checks.run`, `flow.impact`, `work.init`, `work.deliver`.
- bom: `record.add_bom_row`, `checks.run`, `flow.impact`, `bom.rollup`.
- analysis: `flow.impact`, `checks.run`, `motion.plan`, `motion.access`, `motion.play`, `motion.simulate`, `record.add_evidence`, `fea.case_from_requirement`, `fea.stop_reaction`.
- critique: `record.add_evidence`.
- reconcile: `flow.impact`, `checks.run`, `record.add_evidence`, `recheck.verify` (and the recheck stamp step).
- design freeze: `checks.run`, `version.seal`, `evidence.digest` (and the seal and digest steps).
- release: `checks.run` (and the release-check step after the approval).

## Review round 2 (PR #1180, r2)

Each fix has the review's regression test, which fails on `0e7cf115`, run in a scratch worktree of that commit.

| Finding | Fix | Test |
|---|---|---|
| P0 1: a worktree replaced before the call took the flow tools' writes and credit | the moves, `record.write_decision` and `record.approve_decision` check the session's binding (`stale_binding`) when they resolve the site, and the guide checks it before it reads any fact; the post-lock recheck stays | `test_every_flow_tool_on_a_session_whose_worktree_was_replaced_before_the_call_is_stale_open` |
| P0 2: a resume could install a second file of the id an editor gave another file after its check | the resume checks the id again right after it installs its own decision file; another file there stops it before the stage moves, its own unchanged file is taken back by the abort steps for that path, and the plan stays for `--abort` | `flow/test_loop_back_kills.py::test_a_resume_that_meets_a_decision_an_editor_gave_its_id_after_its_check_takes_its_own_back` |
| P0 3: a custom stage's conditions were shown as `ground`'s live guidance | the live-or-reference choice reads the project's own stage id, and the live payload names it as `flow_stage` (guide contract 0.5.0); the shipped stage only picks the fragment | `test_a_stage_of_the_projects_own_flow_that_the_shipped_flow_lacks_is_never_live_guidance_for_a_shipped_one` |
| P0 4: a `parts/` or `decisions/` that can't be listed read as empty | `load_project` names a folder that exists and can't be listed, a link to nowhere included, in `unlisted`, and the engine makes `record` or `decisions` unknown | `flow/test_advisory_unknown_facts.py::test_a_folder_that_cant_be_listed_makes_its_fact_unknown_never_empty` (both folders), `test_a_decisions_folder_that_is_a_link_to_nowhere_is_unknown_never_absent` |
| P0 5: an unreadable newer save lent its place to an older one's checks | a tag naming the project whose version holds no manifest, of a newer mainline version or of none to compare, makes `version` unknown | `flow/test_advisory_unknown_facts.py::test_a_newer_save_whose_manifest_cant_be_read_never_lends_its_checks_from_an_older_one` |
| P0 6: the shipped fidelity stood in for the project's own `[rules.fidelity]` | a flow.toml that names rule lists of its own makes `rules` unknown, and the guide names no fidelity | `flow/test_advisory_unknown_facts.py::test_a_project_s_own_fidelity_list_is_unknown_never_the_shipped_list_s_output` |

The audit of the other fact builders found three more read failures that became a value, each fixed the same way with a test that fails on `0e7cf115`:

- A stage the shipped fidelity list can't be asked about left `rules.outputs` empty, so `!has(rules.outputs.fidelity)` passed: `rules` is unknown (`test_a_stage_the_shipped_fidelity_list_gives_no_output_makes_rules_unknown_never_absent`).
- A flow.toml that is a link to nowhere read as absent, so the shipped flow's conditions were credited: only a flow.toml that isn't there takes the shipped flow (`test_a_flow_toml_that_is_a_link_to_nowhere_is_its_finding_never_the_shipped_flow`).
- A `[flow] stage` an editor made no name between the open and the move read as the first stage, and the move overwrote the edit: it is `write.conflict` (`test_a_stage_an_editor_made_no_name_before_the_move_is_a_conflict_never_the_first_stage`).

## Not done

- The build facts: a condition over `build` sees M3.7's results for the newest version. M3.8 keeps that wiring and its acceptance line.
- "A build at `concept` runs": a build is M3.7's job, which no condition gates; this slice adds no build test.
- The project's own rule lists (`[rules.<name>]`) aren't read into `rules.outputs`; while flow.toml names one, a condition that reads `rules` is unknown, the shipped fidelity's included.
- `record.edit`, `version.save` and `model.build` don't check the session's binding yet, as the flow tools now do; each rechecks its handle against the folder only.
- The start questions of `record/profile/` at the first stage aren't returned by `flow.guide`.
- The v8 rewrite of the guides' gate sections (decision 5), beyond the Tools lists and the lines that said a gate blocks the move. `tools.md` keeps its notes for the dropped tools.
