# M3.8: the build facts of the advisory flow engine

Bead `bhn-ni4ib.9`. Design-v8.7 section 5 (Flow graph, Build) and section 14, M3.8. Written against `origin/main` at `2567b0d2d`.

## What was on main already

M3.8a (`bhn-ni4ib.38`, PR #1190, `docs/phases/m3-8a-advisory-flow.md`) shipped the engine: the activation over v8's facts, `flow.guide`, `flow.advance`, `flow.loop_back`, `[flow] stage`, the loop back's write plan and its kills, and the guides [C-29]. It left `build` out of the activation, so every condition that reads `build` was `unknown` with the reason "no build result of the newest version is read yet". M3.7 (`bhn-ni4ib.8`) shipped the build job, its `receipt.json` and `checks.json`, and the evidence check that `jobs.status` and `jobs.result` credit a build from.

What was left is the build facts: a condition over `build` sees M3.7's results for the newest version, and one that reads an absent build fact is `unknown`.

## What shipped

- **The reader** (`benchhand_core.tools.build_facts.build_reader`). The build fact is the newest version's most recent `model.build` attempt, chosen from the job journal before any job directory is looked at: the committed `model/build` row with the highest job id whose call named that version (`JobService.newest_attempts`, over `JobJournal.newest_committed`). The reader reads committed rows only, never the service's memory or its queued writes, and writes nothing. The fact is that attempt's `checks.json`, each `{check, subject, status}`, only when all of these hold:
  - its committed row says it succeeded;
  - its kept result, read from that row alone (`JobService.kept_of`), names the newest version's commit;
  - its job directory holds its receipt, its checks and the outputs the receipt lists, by `jobs.result`'s own check.

  An older attempt never stands in for it.
- **`credited_checks`** (`kernel/build_evidence.py`) is `build_evidence`'s check, and it returns the results of `checks.json` once that check holds. `build_evidence` now calls it, so both read the same bytes by the same rules.
- **The activation** (`flow/advisory.py`). `read_facts` takes the reader as `builds`. `build` is left out, so a condition that reads it is `unknown` with the reason, in each of these cases:
  - the newest version isn't known: "the project's newest version isn't known, so neither is its build";
  - the run has no job service: "this run has no job journal to credit a build of the newest version 0.1.0 from";
  - the run's job service is another folder's, or its journal is off or can't be read;
  - the journal holds no committed `model.build` of the version, or the newest row can't be verified;
  - the two newest attempts started in the same millisecond, so neither is the newest. A job id is a ULID: its first 48 bits are the millisecond it was made in, and its other 80 bits are random;
  - an attempt this session holds may be newer and isn't committed yet, as a journal busy at its start leaves one;
  - the newest attempt failed, is queued or running, or was cancelled or interrupted;
  - its kept result is gone, can't be read or names another commit, or its evidence doesn't hold. The reason quotes its `build.evidence_missing`;
  - the newest version was saved with the project at another place than where it is now, so its journal and job directories came from there (`tag.folder` against the project's path).

  Every one of these reads `unknown` with a `flow.condition_unmet` warning, and `flow.advance` still moves the stage.
  The reader takes only builds of the newest commit, so an older version's build is not read (`test_a_build_of_an_older_version_never_stands_in_for_the_newest_version_s`). A `build` that breaks `FlowBuildFacts` is made unknown, as the other facts are.
- **The shared evidence check** (`kernel/build_evidence.py`), which `jobs.status` and `jobs.result` use too, now also refuses outputs that never stood together. Once every output is measured, each must still be the file measured (`checks.outputs.changed_since`). A project folder gone at the evidence read is missing evidence, and a kept result nested too deep to decode is unreadable, so neither raises.
- **Wiring.** `flow.guide` and `flow.advance` get the reader over the run's job service (`tools/wiring/flow.py`). `flow.advance` starts the job service before the move takes the store lock, because the service's start may take that lock to remove a stale job directory. `flow.loop_back` evaluates no condition, so it reads no build.

No contract changed: `FlowBuildFacts` and `FlowCheckResult` were already in `flow/activation`.

## Verified on a copy of lamp-fdm

`packages/benchhand/tests/api/test_server_build.py::test_a_flow_condition_over_build_reads_the_build_the_server_s_own_job_service_made` runs it through `benchhand mcp`'s own edge (`build_edge(server=True)`), with nothing injected. A copy of `tests/fixtures/lamp-fdm` is opened with `init`, given `h2d`, and put at `parts`. It is saved as `0.1.0` and built with `model.build` on the fixture kernel provider. Before the build, `flow.guide`'s build condition is `unknown` with the reason "no build of the newest version 0.1.0 is credited: the job journal holds no model.build of it". After the job succeeded, it is `fail` with no reason, because the fixture kernel makes no report or viewer, so `outputs_present` fails.

## Decisions made without the owner, to confirm

1. **The build fact is the newest version's most recent `model.build` attempt** (the lead's ruling on review r1, which replaces "the latest succeeded build"). An attempt that isn't credited makes `build` unknown. No older attempt stands in, because that would be stale credit.
2. **Two attempts started in the same millisecond have no order**, so `build` is unknown until a newer one is made.
3. **Until M4.3's attach, the builds are read from the job directories and the journal.** Design-v8.7 keys a build by its version commit under `<P>/builds/<version-oid>`. No build commit exists yet, so the reader credits a build exactly as `jobs.result` does. M4.3 can move the reader to the build tree.
4. **No job directory is listed.** The journal query reads the two newest matching rows, so neither its size nor a linked `.benchhand/tmp` affects the read.
5. **A row pruned from the journal is no attempt.** The prune deletes the oldest finished rows first, so the newest attempt's row goes only after the older ones'.

## Tests

| Acceptance | Test | On the base |
|---|---|---|
| A condition over `build` sees M3.7's results for the newest version | `api/test_build_facts.py::test_a_condition_over_build_sees_the_checks_of_the_newest_version_s_latest_succeeded_build` (guide and advance, and the activation equals the job's `checks.json`); through `benchhand mcp`, `packages/benchhand/tests/api/test_server_build.py::test_a_flow_condition_over_build_reads_the_build_the_server_s_own_job_service_made` | fail |
| Its most recent attempt, with no fallback (r1 P1 1) | `test_a_newer_attempt_that_isn_t_credited_never_falls_back_to_an_older_credited_build`: a newer failed build, a newer build whose output is gone, and one whose job directory is gone, each through guide and advance | fails |
| Credit needs a committed success row (r1 P1 2) | `test_a_build_whose_committed_success_row_is_gone_is_unknown_on_a_live_service`, `test_a_build_a_service_with_an_unreadable_journal_ran_is_unknown` | fails |
| A moved project (r1 P1 3) | `test_a_project_moved_since_its_version_was_saved_reads_no_build_from_before_the_move` | fails |
| Same-millisecond ids (r1 P1 4) | `test_two_builds_started_in_the_same_millisecond_give_no_credit_to_either` | fails |
| Outputs that never stood together (r1 P1 5) | `test_outputs_that_never_stood_together_give_no_credit` (`jobs.result` and `flow.guide`) | fails |
| Unreadable evidence is unknown, never an error (r1 P1 6) | `test_a_kept_result_nested_past_the_decoder_s_limit_is_unknown_never_an_error`, `test_a_project_folder_gone_at_the_evidence_read_is_unknown_never_an_error` | fails: a tool error |
| No wait on the store lock (r1 P2 7) | `test_flow_advance_starts_the_job_service_before_it_takes_the_store_lock` | fails |
| One that reads an absent fact is `unknown`, never true | `test_a_build_of_an_older_version_never_stands_in_for_the_newest_version_s`, `test_a_succeeded_build_whose_evidence_is_gone_is_unknown_never_met`, `test_a_receipt_the_journal_records_no_succeeded_build_for_is_no_build`, each with a passing control first; `flow/test_advisory_flow.py::test_a_condition_that_reads_build_is_unknown_with_its_reason_never_met`, `::test_after_a_save_the_version_condition_reads_its_save_checks` | pass: guardrails |
| A build at `concept` runs, and no reply refuses anything for a condition | `test_a_build_at_concept_runs_and_no_reply_refuses_anything_for_a_condition` | passes: `model.build` never reads the stage |

The fix round's "fails" column is measured at `ef64d40b`, the first round's at `2567b0d2d`. Each negative case asserts the condition's structured result and its `flow.condition_unmet` warning (severity, action, subject), not the reason text. The other acceptance lines of M3.8 shipped with M3.8a and keep its tests. `api/test_build_facts.py` runs a build through a provider process. Its first test carries a `PR-justified:` reason, and the others are listed in `tests/heavy-tests.txt`, as is the `benchhand mcp` run.
