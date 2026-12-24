# M3.8: the build facts of the advisory flow engine

Bead `bhn-ni4ib.9`. Design-v8.7 section 5 (Flow graph, Build) and section 14, M3.8. Written against `origin/main` at `2567b0d2d`.

## What was on main already

M3.8a (`bhn-ni4ib.38`, PR #1190, `docs/phases/m3-8a-advisory-flow.md`) shipped the engine: the activation over v8's facts, `flow.guide`, `flow.advance`, `flow.loop_back`, `[flow] stage`, the loop back's write plan and its kills, and the guides [C-29]. It left `build` out of the activation, so every condition that reads `build` was `unknown` with the reason "no build result of the newest version is read yet". M3.7 (`bhn-ni4ib.8`) shipped the build job, its `receipt.json` and `checks.json`, and the evidence check that `jobs.status` and `jobs.result` credit a build from.

What was left is the build facts: a condition over `build` sees M3.7's results for the newest version, and one that reads an absent build fact is `unknown`.

## What shipped

- **The reader** (`benchhand_core.tools.build_facts.build_reader`). For the newest version's commit it lists the project's job directories, `.benchhand/tmp/job-<ulid>/`, newest job id first, and takes the first build that is credited as `jobs.result` credits one. The journal records a `model/build` job that succeeded, its kept payload names that commit, and its job directory holds its receipt, its checks and the outputs the receipt lists. That build's `checks.json` gives `build.checks`, each `{check, subject, status}`.
- **`credited_checks`** (`kernel/build_evidence.py`) is `build_evidence`'s check, and it returns the results of `checks.json` once that check holds. `build_evidence` now calls it, so both read the same bytes by the same rules.
- **The activation** (`flow/advisory.py`). `read_facts` takes the reader as `builds`. `build` is left out, so a condition that reads it is `unknown` with the reason, in each of these cases:
  - the newest version isn't known: "the project's newest version isn't known, so neither is its build";
  - the run has no job service: "this run has no job journal to credit a build of the newest version 0.1.0 from";
  - no build of that commit succeeded with its evidence: "no build of the newest version 0.1.0 is credited: none succeeded with its evidence";
  - the newest succeeded build's evidence is gone, and no older build of the same commit holds: the reason quotes its `build.evidence_missing`.

  The reader takes only builds of the newest commit, so an older version's build is not read (`test_a_build_of_an_older_version_never_stands_in_for_the_newest_version_s`). A `build` that breaks `FlowBuildFacts` is made unknown, as the other facts are.
- **Wiring.** `flow.guide` and `flow.advance` get the reader over the run's job service (`tools/wiring/flow.py`). `flow.loop_back` evaluates no condition, so it reads no build.

No contract changed: `FlowBuildFacts` and `FlowCheckResult` were already in `flow/activation`.

## Verified on a copy of lamp-fdm

`packages/benchhand/tests/api/test_server_build.py::test_a_flow_condition_over_build_reads_the_build_the_server_s_own_job_service_made` runs it through `benchhand mcp`'s own edge (`build_edge(server=True)`), with nothing injected. A copy of `tests/fixtures/lamp-fdm` is opened with `init`, given `h2d`, and put at `parts`. It is saved as `0.1.0` and built with `model.build` on the fixture kernel provider. Before the build, `flow.guide`'s build condition is `unknown` with the reason "no build of the newest version 0.1.0 is credited: none succeeded with its evidence". After the job succeeded, it is `fail` with no reason, because the fixture kernel makes no report or viewer, so `outputs_present` fails.

## Decisions made without the owner, to confirm

1. **The latest succeeded build is the one with the newest job id.** A job id is a ULID, so the order is the order the jobs started. Two builds of the same commit read the same source, so either one is a build of the newest version.
2. **A newer succeeded build whose evidence is gone gives way to an older build of the same commit whose evidence holds.** Only when none holds is `build` unknown, with the first such build's `build.evidence_missing` as the reason.
3. **Until M4.3's attach, the builds are read from the job directories and the journal.** Design-v8.7 keys a build by its version commit under `<P>/builds/<version-oid>`. No build commit exists yet, so the reader credits a build exactly as `jobs.result` does. M4.3 can move the reader to the build tree.
4. **At most 1,024 job directories are looked at**, newest first.
5. **`flow.advance` reads the build under the project's store lock**, as it reads every other fact. The job service takes that lock only to move a damaged journal aside, so that one case can wait out the lock's bound during an advance. This is not tested.

## Tests

| Acceptance | Test | On `2567b0d2d` |
|---|---|---|
| A condition over `build` sees M3.7's results for the newest version | `api/test_build_facts.py::test_a_condition_over_build_sees_the_checks_of_the_newest_version_s_latest_succeeded_build` (guide and advance, and the activation equals the job's `checks.json`); through `benchhand mcp`, `packages/benchhand/tests/api/test_server_build.py::test_a_flow_condition_over_build_reads_the_build_the_server_s_own_job_service_made` | fail |
| Its latest succeeded build | `test_a_newer_failed_build_of_the_newest_version_leaves_its_latest_succeeded_build_read` | fails |
| One that reads an absent fact is `unknown`, never true | `test_a_build_of_an_older_version_never_stands_in_for_the_newest_version_s`, `test_a_succeeded_build_whose_evidence_is_gone_is_unknown_never_met`, `test_a_receipt_the_journal_records_no_succeeded_build_for_is_no_build`; `flow/test_advisory_flow.py::test_a_condition_that_reads_build_is_unknown_with_its_reason_never_met`, `::test_after_a_save_the_version_condition_reads_its_save_checks` | fail (old reason) |
| A build at `concept` runs, and no reply refuses anything for a condition | `test_a_build_at_concept_runs_and_no_reply_refuses_anything_for_a_condition` | passes: `model.build` never reads the stage |

The other acceptance lines of M3.8 shipped with M3.8a and keep its tests. `api/test_build_facts.py` runs a build through a provider process. Its first test carries a `PR-justified:` reason, and the others are listed in `tests/heavy-tests.txt`, as is the `benchhand mcp` run.
