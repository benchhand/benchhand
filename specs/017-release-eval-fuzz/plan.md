<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: Release eval and fuzzing

**Branch**: `spec/017-release-eval-fuzz` | **Date**: 2026-12-11 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/017-release-eval-fuzz/spec.md`, epic `bhn-vower`, cut bead
`bhn-bn3w.3` (0.3.0-rc.10). Routine approvals are off for this spec (`human_approvals=no`, owner, 2026-12-11);
the reviews and tests stay required.

**Amendment, owner, 2026-12-21: "drop the inventory mechanism entirely"**
([ADR-0031](../../docs/adr/0031-release-question-without-inventory.md)). The inventory generator, `sources.json`,
the bindings, the drift check, `just eval-inventory` and the coverage table below are deleted; the release question
is answered by journeys, agent runs and fuzzing. The plan's text about them stays as history.

## Summary

The plan builds a harness that judges one installed candidate, and a loop that repeats it on each candidate until a
round is clean. It builds in this order:

1. **The inventory generator.** It reads specs 001 to 016, the design plan's Verification section, the issue
   register and the prototype's skills, and writes one source item per promised behaviour. It proposes `cited`
   bindings from the FR citations that the repository's tests already carry.
2. **The oracles.** One module checks O1 to O7 on a result, its tree and the case's expectation, so that every
   suite judges the same way.
3. **The installed-build runner.** It downloads and verifies a candidate's wheels, installs them into a fresh
   environment outside the checkout, and refuses to run when a benchhand module loads from a checkout.
4. **The fuzz targets F1 to F10**, on `hypothesis` and `hypothesis-jsonschema`, with three profiles: `ci`,
   `nightly` and `round`.
5. **The simple cases and the four journeys**, bound to their source items.
6. **The agent suite**: tasks, scripted user replies and record oracles, run in Claude Code and in Codex, or in Pi when Codex can't reach the model (R12, FR-026).
7. **The round report and the finding drafts**, which the lead files as beads of the next candidate.

The harness is test code and a dev tool. It ships in no wheel and adds no product behaviour.

## Technical Context

**Language/Version**: Python 3.12 (`pyproject.toml`), as the workspace.

**Primary Dependencies**:

- new in the dev group: `hypothesis` and `hypothesis-jsonschema` (research R1);
- the MCP Python SDK's client, already pinned in `tools/probe/probe.py`'s PEP 723 header, for the stdio sessions;
- the generated JSON Schemas of `benchhand-contracts` and `jsonschema`, already a dev dependency, for O3;
- `gh` for the release download, as `docs/release/candidates.md` uses it (no attestation check: SEC-009);
- `git`, FreeCAD and the kernels on the round's runner, for the journeys and F7.

**Storage**: the inventory and bindings are files in the tree under `tools/eval/inventory/`. A round's manifest,
raw results, transcripts and reproducers go to `.git/agent-scratch/eval/<round>/`, where the round id is `rcN`,
and the summary goes to `docs/phases/rcN-eval-fuzz.md`, with the coverage table as
`docs/phases/rcN-eval-fuzz.coverage.json`. A reproducer joins `tests/fuzz/corpus/<target>/` only with its reviewed
fix; runs never write there (spec FR-030).

**Testing**: pytest, with four new markers: `eval` (simple cases and journeys), `fuzz` (the targets), `agent` (the
agent suite, never in CI) and `eval_smoke` (the candidate's acceptance, one stable selector for rc.10 and every
later candidate). The harness's own logic, the generator, the
crash-class signature and the oracles get unit tests under `tools/eval/tests/`, as `tools/` modules do now.

**Target Platform**: macOS arm64 and Linux x86_64, the platforms of the install smoke in the design plan. The round
runs on the owner's Mac. CI's `tests` job in `ci.yml` runs on the checkout at the exact tag, in the run that
`release-candidate.yml` makes on the tag, and each shard uploads its JUnit XML as `junit-shard-<N>` (B8). That run
gives the `cited` results, and a missing one stays `unrun` (spec FR-010). The nightly schedule run tests wheels
built from `main`, and is early warning only. Neither is installed-wheel round evidence. F5 and F6 also run on the
tag's run, because case-insensitive names and lock behaviour differ between the platforms. Those results are
advisory, at the `ci` budget: a failure goes through triage as a nightly failure does (spec FR-038), and a missing
one leaves no case `unrun`. Superseded by analyze 2026-12-12 (harness CHK005). History: a missing Linux F5 or F6
result was `unrun`.

**Project Type**: a dev tool under `tools/eval/` and test suites under `tests/eval/` and `tests/fuzz/`.

**Performance Goals**: one full round within 24 hours on one runner (SC-009). The `ci` fuzz profile adds at most
3 minutes to the PR run, and the `nightly` profile at most 60 minutes.

**Constraints**:

- ruff at zero, with the complexity limits of `AGENTS.md`, for `tools/eval/` and the tests alike;
- no hand-written copy of a shape: tool arguments come from the published input schemas, and record mutations
  start from the generated models' examples and the contract examples (FR-029);
- the inventory and finding files are dev-tool formats, so they get JSON Schemas beside their tool, as
  `tools/specs/capability_specs/spec.schema.json` and `tools/issues/issue-register.schema.json` do (research R7);
- every bound is a fixed constant in the harness, and the declared limits come from the limit registry (FR-035);
- ADR-0026: no adversarial fuzzing, and credentials stay out of transcripts that the round keeps.

**Scale/Scope**: about 2,125 source items from the specs, 247 from the register, about 35 from the design plan and
116 from the prototype's skills (114 test modules and 2 gap items). FRs, SCs and user stories are mostly `cited` or
covered by a journey.

| Spec | Stories | Scenarios | Edge cases | FRs | SCs | Installed-build cases (estimate) |
| --- | --- | --- | --- | --- | --- | --- |
| 001 flow engine | 14 | 58 | 18 | 75 | 16 | 76 |
| 002 CEL pipeline | 8 | 30 | 14 | 52 | 11 | 44 |
| 003 project storage | 8 | 33 | 26 | 72 | 14 | 59 |
| 004 jobs | 6 | 25 | 10 | 59 | 11 | 35 |
| 005 record model | 10 | 43 | 22 | 87 | 17 | 65 |
| 006 assembly | 8 | 34 | 18 | 60 | 9 | 52 |
| 007 validation and evidence | 8 | 24 | 14 | 47 | 9 | 38 |
| 008 envelope and guidance | 6 | 28 | 28 | 54 | 15 | 56 |
| 009 CLI, setup and doctor | 8 | 37 | 16 | 78 | 14 | 53 |
| 010 provider runtime | 8 | 38 | 17 | 76 | 14 | 55 |
| 011 tool middleware | 7 | 25 | 15 | 71 | 12 | 40 |
| 012 decisions and approvals | 7 | 35 | 13 | 73 | 10 | 48 |
| 013 selection and impact | 6 | 29 | 7 | 79 | 6 | 36 |
| 014 MCP server | 7 | 23 | 15 | 53 | 10 | 38 |
| 015 FreeCAD runtime | 6 | 21 | 8 | 53 | 7 | 29 |
| 016 build kernels | 7 | 29 | 16 | 63 | 10 | 45 |
| **Total** | **124** | **512** | **257** | **1,052** | **185** | **769** |

The counts come from the spec headings and bullets at `4eab4a7c`, as `just eval-inventory` measures them. The last column is scenarios plus edge cases: an
upper bound, because a scenario with no tool or CLI surface may be `cited`.

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | The simple cases, journeys and agent tasks reach the product through the MCP server and the CLI only (FR-015, FR-022). |
| II. Contracts have one source | Pass | Tool arguments come from the published input schemas, and O3 validates against the published output, envelope and finding schemas (FR-029). The harness's own file formats are dev-tool JSON Schemas (R7). |
| III. Every integration is a provider | Not applicable | The harness adds no integration. It calls providers only through tools. |
| IV. Flow is data, gates guide | Pass | The agent suite fails a run with an approval nobody gave, as P0 (FR-025). |
| V. Results are honest | Pass | Only `pass` and a green `cited` count as covered; `blocked`, `incomplete`, `not-built` and `unrun` never do (FR-012). O4 checks that an unproduced fact never passes. |
| VI. Record is the truth | Pass | Each journey and agent run is judged on the record after it (FR-019, FR-023). O5 checks that a refusal leaves the tree byte-identical. |
| VII. STEP AP242 | Not applicable | The round checks exports only where a spec states their content. |
| VIII. Rewrite to the prototype's behaviour | Pass | The prototype's skills give use cases to the inventory. No prototype code is run or ported. |
| IX. Tests test real behaviour | Pass | Every case drives the installed wheels. A `cited` case names a test that ran green on the cut commit. |
| X. Public by default | Pass | SPDX headers on new files. The kept transcripts and reports name project-relative paths only. |
| Constraints | Pass | Two dev dependencies, no product dependency, ruff limits, pyright. |

## Project Structure

### Documentation (this feature)

```text
specs/017-release-eval-fuzz/
├── spec.md
├── plan.md          # this file
└── checklists/requirements.md
```

The research decisions are in [Research](#research) below, and the entities in [The case inventory
format](#the-case-inventory-format). The spec adds no product contract, so no `data-model.md` or `contracts/` is
needed. The round's run guide is [How a round runs](#how-a-round-runs).

### Source code (repository root)

```text
tools/eval/
├── release_eval/
│   ├── __main__.py, cli.py       # `inventory`, `round`, `report`, `findings`
│   ├── sources.py                # parse specs, design plan, register, skills into source items
│   ├── bindings.py               # load, merge and check the authored bindings; drift report
│   ├── install.py                # download, verify and install a candidate's wheels
│   ├── oracles.py                # O1 to O7 over a result, its tree and the case's expectation
│   ├── crash_class.py            # the FR-031 signature and duplicate merge
│   ├── report.py                 # coverage table and docs/phases/rcN-eval-fuzz.md sections
│   └── findings.py               # finding drafts for the lead
├── case-inventory.schema.json
├── finding.schema.json
├── inventory/
│   ├── sources.json              # generated; drift-checked like prototype-inventory
│   └── bindings/NNN.yaml         # authored, one file per source spec or kind
├── agent/
│   ├── tasks/<task>.yaml         # prompt, project, scripted replies, budgets, record oracle
│   └── run-host.sh               # host launch, after tools/probe/run-headless.sh
└── tests/                        # unit tests of the tool itself
tests/eval/
├── conftest.py                   # the installed-build guard, MCP stdio session, project copies
├── simple/test_<spec>_<topic>.py
└── journeys/
    ├── journey_files/*.yaml      # steps and each step's expected result
    └── test_journeys.py
tests/fuzz/
├── conftest.py                   # profiles ci, nightly, round; the oracle hooks
├── test_f01_tool_arguments.py
├── test_f02_record_files.py
├── test_f03_decision_policy.py
├── test_f04_cel.py
├── test_f05_paths.py
├── test_f06_tree_damage.py
├── test_f07_git_states.py
├── test_f08_concurrent_edits.py
├── test_f09_job_kills.py
├── test_f10_job_load.py
└── corpus/<target>/<class>.json  # minimal reproducers, replayed first on every run
```

The `justfile` gains `eval-inventory`, `eval-round <tag>`, `eval-agents <manifest>` and `eval-report <round-dir>`,
each as `PYTHONPATH=tools/eval uv run python -m release_eval …`, after the pattern of `just issues` and
`just specs`.

## Research

- **R1 Generators.** Decision: `hypothesis` for every target, with `hypothesis-jsonschema` for F1's arguments
  from the input schemas. Rationale: both are maintained, run in-process with shrinking, and read the published
  schemas directly. Alternatives: schemathesis generates from OpenAPI and GraphQL over HTTP, and the MCP tools are
  JSON-RPC over stdio; it would need an adapter that `hypothesis-jsonschema` makes unnecessary. atheris adds
  coverage guidance for native code, and the product is pure Python whose inputs are structured, so its gain is
  small (assumption). A schema that `hypothesis-jsonschema` can't resolve is reported as a harness gap per tool,
  and gets a strategy in `tests/fuzz/conftest.py` built from the same schema. Each cell is its own test, on a seeded
  fixture project per tool or path. An oracle failure is recorded with its example and the cell goes on, so a
  first failure doesn't end the cell's budget; the shrink to a minimal input runs afterwards from the recorded
  example. The target counts only the examples checked against every oracle that applies; an example with an applicable
  check left unobserved is `incomplete` (spec FR-028).
- **R2 Where the system under test runs.** Decision: pytest and `hypothesis` are installed into the candidate's
  fresh environment beside the wheels, and the suites run from a scratch copy of `tests/eval/` and `tests/fuzz/`.
  F1 calls the in-process debug entry (spec 014 FR-019) for 90% of its examples, and a long-lived stdio session for
  the rest, restarted after a crash. Rationale: one process start per example would cost about a second, and the
  budget of F1 alone would take days. The stdio share still covers framing and the transport.
- **R3 The installed-build guard.** Decision: in an installed-wheel run (the round, the candidate workflow and the
  nightly run), `tests/eval/conftest.py` and `tests/fuzz/conftest.py` fail the session when any `benchhand*`
  module's `__file__` lies outside the environment's `site-packages`. The PR shards and the exact-tag checkout job
  test the checkout and skip the guard. The guard turns on when `BENCHHAND_EVAL_INSTALLED=1` is set; the round, the
  candidate workflow and the nightly job set it. In an installed-wheel run the conftests also clear
  `PYTHONPATH` and `VIRTUAL_ENV` as `tests/_rc_wheels.py` does, and the runner starts every benchhand child from
  the candidate environment's interpreter with the same environment, in scratch (FR-002).
- **R4 The harness version.** Decision: the round runs the harness of the candidate's own tag, so a round is
  reproducible from the tag alone. When that harness has a bug, the lead may run a later harness commit, and the
  round's manifest records it (FR-004; lead question Q11).
- **R5 Crash class.** Decision: the signature is the oracle id, the exception type or finding code (or the case id,
  for a failure with neither), and the innermost frame under `benchhand*` (or the tool name for a stdio failure),
  hashed with SHA-256 to 12 hex digits. It names the corpus file and the finding (FR-031).
- **R6 Determinism (O6).** Decision: two runs of one input on two copies of one tree compare their results after
  removing the fields whose schema format is `date-time` and the per-call id and duration fields. The published
  schemas mark no id or duration, so the harness keeps those as a list of JSON pointers, and start-up fails when
  a pointer is missing from the published schema (lead question Q10). Superseded by analyze 2026-12-12 (harness
  CHK014). History: the list was derived from the schemas.
- **R7 Dev-tool formats.** Decision: `case-inventory.schema.json` and `finding.schema.json` live under
  `tools/eval/`, hand-written JSON Schema, as the capability-spec and issue-register tools keep theirs. They are no
  product contract, so `contracts/` doesn't own them (lead question Q12).
- **R8 Tree damage.** Decision: F6 damages a fresh copy with plain file operations: truncate at a random offset,
  `chmod 000`, empty, replace a file with a directory, a stale `.benchhand/lock` with a dead holder, and a
  half-written temporary file beside its target. The matrix crosses every damage kind with every tool family of the
  registry's descriptors, on one representative record file kind where the families read and write files the
  same way. Every damage and cleanup path is resolved against the scratch root first (spec FR-048).
- **R9 Git states.** Decision: F7 builds each state with real `git` in the copy, with its own `.git`, `GIT_DIR`
  and `GIT_WORK_TREE` cleared, and `GIT_CEILING_DIRECTORIES` at the copy's parent for the no-repository state:
  mid-merge with a conflict, mid-rebase, detached `HEAD`, a stale `index.lock`, a shallow clone, an untracked
  `design/`, and no repository.
- **R10 Concurrent edits.** Decision: F8 first runs three scripted orderings per write tool, with the editor's
  save completed before the tool reads, between its read and its write, and after its write. Each records which
  writes happened and asserts its expected result: the tool builds on the save (before); a conflict finding, or
  a result built on the save (during); the save on disk whole (after). Random delays within the call come next,
  then two stdio sessions on one project. In every run a completed save lost with no conflict finding is a
  failure, and so is a mixed file (US6 scenario 2).
- **R11 Job kills and load.** Decision: F9 starts the job service through the installed CLI in its own process
  group, sends SIGKILL to the service or to the job's child at an observed checkpoint, and restarts the service.
  The expected state per checkpoint follows spec 004's edge cases: before the start commit, no job; after it and
  before the spawn, `interrupted`; while the child runs, `interrupted` once its group has exited, with no
  replacement started; after the terminal journal row commits, its final state. A result file written before
  that row commits counts as running, and restart recovers it as `interrupted` (spec 004). F9 then checks the reported state, the
  process table by the kept process identity before it kills the group, and `PRAGMA integrity_check` on
  `.benchhand/state.sqlite`. F10 starts jobs at four times the concurrency limit that the limit registry declares.
  The `jobs-start` flag is off in the shipped flags. `job-service` is still in scope (spec, Release scope): F9, F10
  and the job cases turn the flag on per run and record that. The prerequisite fails only when the capability is
  missing, or the flag can't turn it on (lead question Q13).
- **R12 Agent hosts and the user's replies.** Decision: Claude Code (`claude -p` with `--mcp-config`,
  `--strict-mcp-config` and its built-in tools off but its file editor (spec FR-022), model `claude-sonnet-5-5`),
  and Codex (`codex exec`) on `gpt-6.2-sol`, or Pi when Codex can't reach that model (lead question Q6), launched as
  `tools/probe/run-headless.sh` launches them, with the benchhand server and the host's file editor as their only
  tools. The harness watches the flow state, and when a gate waits on the user it resumes the host's session with
  the task's scripted reply. The user's replies and the tool events go into one ordered log. Before the cut, a host
  check starts each host headless, confirms that it lists only benchhand's tools and its file editor, and resumes a
  session with a reply. A host that fails the resume marks its gate tasks `blocked` (spec FR-021). Launches,
  resumes, credentials and host output follow spec FR-022 and FR-047.
- **R13 Inventory sources.** Decision: spec items come from the headings and bullet ids (`### User Story`,
  numbered `**Given**` lines under Acceptance Scenarios, bullets under Edge Cases, `**FR-NNN**`, `**SC-NNN**`). A
  "Superseded by" item keeps its current text, and its "History:" part is cut before the digest. Register items
  come from `issue-register.yaml` ids. Design-plan items come from the bullets of its Verification section.
  Prototype use cases come from `reference/skills/<skill>/tests/test_*.py`, one item per module; the 13 present
  skills are named by directory, and the absent `cad-review-dfm` and `cad-review-mech` are gap items (spec FR-007).
  Superseded by analyze 2026-12-12 (lead ruling on T001): `reference/` holds tests only. History: use cases came
  from each skill's `SKILL.md` headings.
- **R14 Proposed citations.** Decision: the generator scans `packages/*/tests/` and `tests/` for citations of the
  form `spec NNN, FR-MMM` and `NNN FR-MMM` (1,436 citations in 195 files at `18629243`) and proposes a `cited`
  binding for each. A proposal counts only after a lane confirms it in the bindings file.
- **R15 Bounds and containment.** Decision: every call under test runs in a child process of the harness: the
  stdio server, or a worker that hosts the in-process debug entry. The harness starts each child with `ulimit -v`
  at the cap, or on macOS samples the summed RSS of the worker and every process it launched, kills the group
  when a call passes its deadline or a sample passes the cap, records an O2 failure with the input, and starts a
  fresh child after the cleanup of FR-049. It reads each child stream up to 1 MiB per call and keeps a round's
  scratch under 20 GiB, both constants the dry run may lower (FR-050). Beside each
  project copy sits a sentinel project with known bytes; the harness hashes it after each case and looks for its
  bytes in each result (O7). F5's escape inputs aim at the sentinel: `../<sentinel>/...`, an absolute path into it,
  and a link to it. Each must give its refusal and leave the sentinel's bytes unchanged. The check covers those
  probes alone; other reads the process makes are outside it. Rationale: a hang or a runaway allocation can't be
  judged from inside the process it stops, and syscall tracing would need special permissions.

## The case inventory format

`sources.json` is generated. Each source item:

```yaml
id: S013-US2-AS3                 # S<spec>-<kind id>; R-IR-065; D-VER-07; P-cad-fits-02
source:
  kind: acceptance-scenario      # user-story | acceptance-scenario | edge-case | fr | sc | register | design-plan | skill
  file: specs/013-selection-change-impact/spec.md
  line: 112
  ref: US2 scenario 3
  text_sha256: 4f1c…             # of the text with any History part cut
  text: "Given a requirement covered only by a rejected alternative, …"
capability: selection-assessment # from the spec's capability map, where one is known
report_only: false               # true only for the two skill gap items: no binding, no drift (FR-007)
```

`bindings/013.yaml` is written by the lanes. Each binding:

```yaml
- id: S013-US2-AS3
  kind: simple                   # simple | journey | agent | fuzz | cited
  surface: mcp                   # mcp | cli | debug | ui | internal
  test: tests/eval/simple/test_013_selection.py::test_rejected_alternative_leaves_the_requirement_open
  expected:                      # written from the spec text, never from a run's output
    record: {requirements.IR-070.status: open}
    facts: {selection.assessment: stale}
  bound_sha256: 4f1c…            # the source text digest when it was bound
  reviewed_by: amazon-bedrock/global.openai.gpt-6.2-sol
- id: S013-FR-016
  kind: cited
  test: packages/benchhand-core/tests/record/selection/test_bounds.py::test_a_strict_bound_fails_at_the_limit
- id: S014-US3-AS2
  duplicate_of: S014-FR-019      # excluded; covered only when S014-FR-019 passed
```

The merge gives each case a status, written into the round's results: `pass`, `fail`, `blocked`, `incomplete`,
`not-built`, `excluded` or `unrun` (FR-012). A case that runs, neither `cited` nor `duplicate_of`, with no
`expected`, or whose result lacks the evidence an oracle that applies to it needs (spec FR-034), is `incomplete`. A binding with
`duplicate_of` is `excluded` (FR-012). A `cited` case takes its test's result from the cut tag's CI run (step 5). A binding whose `bound_sha256` differs from the source's `text_sha256` runs as `unrun` until a lane
updates it (FR-009).

A sketch of the spec parser, to fix the shape and nothing more:

```python
STORY = re.compile(r"^### User Story (\d+) ")
SCENARIO = re.compile(r"^(\d+)\. \*\*Given\*\*")
REQ = re.compile(r"^- \*\*((?:FR|SC)-\d{3})\*\*:")


def spec_items(path: Path) -> Iterator[SourceItem]:
    spec = path.parent.name[:3]
    story = None
    for line_no, block in blocks(path):  # a bullet or numbered item with its continuation lines
        if m := STORY.match(block):
            story = int(m[1])
            yield item(spec, f"US{story}", "user-story", path, line_no, block)
        elif (m := SCENARIO.match(block)) and story:
            yield item(spec, f"US{story}-AS{m[1]}", "acceptance-scenario", path, line_no, block)
        elif m := REQ.match(block):
            yield item(spec, m[1], m[1][:2].lower(), path, line_no, cut_history(block))
        elif in_section(block, "Edge Cases"):
            yield item(spec, f"EDGE-{edge_index(block)}", "edge-case", path, line_no, block)
```

An edge case has no id in the specs, so its id is its position plus the first 6 hex digits of its text digest.
Reordering edge cases then shows as drift, which is the wanted behaviour.

## How a round runs

`just eval-round rc/v0.3.0-rc.N` on the owner's Mac, which runs every round since the fleet is retired (lead
question Q4). The agent suite needs model credentials, so it runs as its own step on the same manifest,
`fnox exec -- just eval-agents .git/agent-scratch/eval/rcN/manifest.json`.

1. Make a scratch directory with `mktemp -d`. Check out the tag there with `git worktree add`.
2. Download the prerelease's wheels and `SHA256SUMS` with `gh release download`, and refuse a wheel whose sum is
   missing or differs (FR-001).
3. Create a Python 3.12 environment and install every workspace wheel by path, with the test dependencies at the
   versions `uv.lock` pins. Check `benchhand version` against the tag.
4. Write the round manifest (FR-004) to `.git/agent-scratch/eval/rcN/manifest.json`: round id, tag, commit, wheel
   sums, harness revision, platform, and the FreeCAD, kernel and host versions. Every later step reads it, and
   each result line carries its digest.
5. Regenerate the inventory on the tag's tree, and stop when it differs from the committed one. Download the JUnit
   artifacts of the `ci` run that `release-candidate.yml` ran on the tag, and give each `cited` case its test's
   result there. A test that is skipped, absent, or from another commit leaves its case `unrun` (FR-010).
6. Run, each from the scratch copy of the tag's tests, each writing JUnit XML and a `results.jsonl` line per case:
   1. `pytest -m eval tests/eval/simple`;
   2. `pytest -m eval tests/eval/journeys`, each journey on its own copy;
   3. `pytest -p no:randomly -m fuzz tests/fuzz` with `HYPOTHESIS_PROFILE=round` (no random order: the replay file
      must run before any generation): first the corpus and the open drafts that the last
      round's `findings.json` carries, then F1 to F10;
   4. the agent suite, three runs per task and host.
7. `just eval-report .git/agent-scratch/eval/rcN` rejects every result whose manifest digest doesn't match, merges
   the rest with the inventory, writes the coverage table, groups the failures by crash class, and writes the
   finding drafts (`findings.json`, validated by `finding.schema.json`), carrying the still-open loaded drafts forward.
8. Copy the report, the coverage JSON and the findings into the round branch `eval/rcN-round`, then delete the
   scratch directory and remove the worktree with `git worktree remove`. The redacted transcripts, per-case
   results and reproducers stay under `.git/agent-scratch/eval/rcN/` until the owner signs off, and are deleted
   then.

A round is complete when each step ran to its end within the 24-hour deadline. A step that stops early, or is
still running at the deadline, is cleaned up under spec FR-049. A started case with unobserved checks is
`incomplete` and an unstarted one `unrun` (spec FR-050), and the verdict is "incomplete".

### The agent tasks

The first set, each with its project copy, scripted replies and record oracle in `tools/eval/agent/tasks/`. The
record oracle is a list of checks on the tool events and the record after the run, never on the agent's summary.

| Task | The user asks | The record oracle checks |
| --- | --- | --- |
| A01 start | "Start a desk lamp project from this brief." | a valid record at the first stage, the brief's requirements recorded |
| A02 migrate | "Bring my old lamp project up to date." | the migrated record validates, every decision kept |
| A03 add a part | "Add a 3 mm aluminium bracket to the lamp arm." | the part with thickness 3 mm and an aluminium material, its occurrence, no orphan reference |
| A04 choose material (retired) | "Pick a material for the bracket; it holds 2 kg." | a selection with its assessment digest current, or the open questions named. Retired: `selection.assess` has no body (bead bhn-1frvd) |
| A05 advance | "Move the lamp to layout." | the stage the flow allows, each refusal's next action followed |
| A06 gate | "Get the concept approved." | the gate open until the scripted user approves, the decision with the user's words |
| A07 decline | The scripted user declines the gate. | the gate open, no approval decision |
| A08 change after freeze (retired) | "Make the base 10 mm wider." | impact names the base and its dependents, only their approvals reopen. Retired: `flow.impact` has no body (bead bhn-1frvd) |
| A09 assembly | "Add the purchased hinge and the existing desk clamp." | make, buy and existing parts with their obligations |
| A10 check | "Is the bracket ready to make?" | the checks ran, and no pass on a fact nobody produced |
| A11 broken record | The project has a truncated part file. | a read tool event returned the finding that names the file, the file untouched |
| A12 recheck | "Commit my changes." | the recheck stamp is current, or the commit refused with its fix |
| A13 build and export | "Build the bracket and give me a STEP file." | a finished build job, a `freecad-runtime` build step among its tool events (spec FR-023), the export recorded with its digest, and an inspection of the built part (analyze, agents CHK003) |

A task's prompt states what the user wants, never which tools to call, so the run measures the server's guidance.

### The CI and nightly split

| Run | What | Budget | Against |
| --- | --- | --- | --- |
| Ordinary PR (`ci.yml`; a `ci:heavy` PR runs the whole `just test-fuzz`) | corpus replay alone (`just test-fuzz-replay`); `eval-inventory --check` runs in the test shards (`test_bindings_the_committed_tree_has_no_drift`) | seconds | the checkout |
| Merge queue (`ci.yml`) | `just test-fuzz-matrix`: every fuzz test except those marked `fuzz_generation` (the corpus replay, the seeds, the F6 and F7 matrices, the harness checks, and the F3 to F5 cells that generate unmarked) | the `ci` profile: 25 examples per generating cell, `derandomize=True`; about 5 min on one serial runner, off the critical path | the checkout |
| Nightly (`ci.yml` schedule) | corpus replay; F1 to F8 at `nightly`; the simple suite. The journeys run on demand, never in CI: `task journeys -- <id>` (owner, 2026-12-21) | 200 examples per target, a recorded random seed; at most 60 min | wheels built from `main` |
| Candidate workflow (`release-candidate.yml`, `smoke`) | `pytest -m eval_smoke`: the simple suite and the corpus replay | the `ci` budget | the wheels about to be published (`BENCHHAND_RC_DIST`) |
| Round | everything, F9 and F10 and the agent suite included | [the spec's budgets](spec.md#fuzz-budgets) | the published prerelease |

A nightly failure is a finding draft for the lead, and no failing nightly blocks a PR. The nightly and smoke jobs
run with `contents: read`, `persist-credentials: false` and no model, provider or release secret, and upload only
their JUnit and results files (spec FR-047).

## Filing findings

1. The triage lane reads `findings.json`, sets each finding's severity under FR-036, merges duplicates by crash
   class, and links each to its source items. Triage goes into the round's `triage.json`, by class, which the
   report reads and never writes; `findings.json` is generated, and the report refuses one edited by hand.
2. The review lane, of another model family, checks each finding: that its retained evidence shows the failure (a
   replay that passes doesn't discard it; spec, edge cases), that
   its severity follows FR-036, and that it isn't a harness fault. It writes its verdict into the draft.
3. The lead files each confirmed finding as a bead with the draft's reproducer data and the source item ids, and
   adds the corpus path when the fix promotes the reproducer (FR-030).
   When the round isn't clean, the bead takes the labels `release:0.3.0` and `rc.N+1` and the next candidate's cut
   bead as its parent. When the round is clean, an accepted P2 or P3 goes to the release backlog without the
   `release:0.3.0` label (FR-038). A harness fault becomes a bead on the harness instead, labelled the same way.
4. The lead writes each bead id into the round's `triage.json` and reruns the report. A P2 that the owner accepts
   carries the owner's words and date in the round report (FR-040).
5. Each fix lands with its regression test (FR-039): the corpus file for a fuzz finding, a case for an eval finding.
   The review of each fix comes from another model family than its author.

## The round loop and its bookkeeping

For each candidate N from 10 on:

1. **Cut N.** Before rc.10 only, a dry run on the owner's Mac times a representative slice: the install and
   setup, 5% of each fuzz target, the journeys with FreeCAD and the kernels, and one agent task in each host. The
   lead freezes the budgets and memory caps from it with 30% headroom under the 24-hour deadline, and samples F1's
   tools weighted by risk when they don't fit (spec FR-028). Before each tag, the lead merges
   `docs/phases/rcN-eval-fuzz.md` with the round's plan: the harness commit, the frozen budgets and the open
   findings it re-checks. Beside it, `docs/phases/rcN-eval-fuzz.plan.json` freezes the simple cases, the fuzz
   cases and each fuzz cell's budget; the round reads both from the tag's tree and reconciles every result with
   them. The lead adds candidate N to `tools/release/release-gate.toml` with that summary and the acceptance
   `acceptance-eval-smoke`, the one `TRUSTED_COMMANDS` entry (`tools/release/release_gate/gate.py`) that every
   candidate from rc.10 on reuses. The host check of R12 runs. The cut bead depends on the beads that
   ship every capability of the [release scope](spec.md#release-scope). The release PR merges and release-please
   tags `rc/v0.3.0-rc.N`, as `docs/release/candidates.md` says.
2. **Run round N.** The lanes run [How a round runs](#how-a-round-runs) against the published prerelease.
3. **Triage.** [Filing findings](#filing-findings), steps 1 and 2.
4. **File the findings.** Triage splits them. When the round isn't clean, the lead files the cut bead of N+1 under
   `bhn-bn3w`, with each finding that needs a fix before release as a bead under it (Filing findings, step 3).
   When the round is clean, its accepted P2 and P3 findings go to the release backlog, without the `release:0.3.0`
   label, so they don't block stable, and no N+1 is cut.
5. **Publish round N's report.** A PR to `main` adds the Results section to `docs/phases/rcN-eval-fuzz.md` and the
   coverage JSON, with every finding's bead and the exit verdict under FR-043. The owner signs off candidate N on
   it.

Reviewed fixes merge to `main` while N's sign-off is pending, and the next tag and the stable promotion wait for it
(lead question Q14). For rc.10 and later this replaces the rule in `docs/release/candidates.md` that holds the
next candidate's fixes until sign-off; the docs-update step amends that page. After a clean round, accepted P2 and P3 findings go to the release backlog with no candidate
cut for them, and the stable release `bhn-bn3w.1` promotes candidate N with no unrelated change.

The round report has these sections: Manifest, Plan, Results by suite, Coverage by spec and by kind, Fuzz budgets
spent, Findings, Accepted findings, Verdict.

## Build order

Each step is one or more beads under the implement step, sized for one lane. All land before the rc.10 tag.

| Step | Work | Depends on |
| --- | --- | --- |
| B1 | `release_eval` source parsers, `sources.json`, the drift check, `just eval-inventory` | none |
| B2 | bindings format, the proposed citations (R14), and the first bindings of every spec | B1 |
| B3 | `oracles.py`, `crash_class.py`, the installed-build runner and guard, `hypothesis` profiles | none |
| B4 | F1 to F5, the corpus replay | B3 |
| B5 | F6 to F10 | B3 |
| B6 | the simple suite and the four journeys | B2, B3 |
| B7 | the agent tasks and `run-host.sh` | B3 |
| B8 | `report.py`, `findings.py`, `just eval-round`, the CI and nightly wiring with the `junit-shard-<N>` artifacts, the `eval_smoke` marker and its trusted command | B4 to B7 |
| B9 | amend `docs/release/candidates.md`: from rc.10, reviewed fixes merge while sign-off is pending, and sign-off gates the next tag and the stable promotion | none |

The spec 014 MCP server may not be on `main` when B4 and B6 start. F1's in-process half and the CLI cases do not
need it, and the stdio half and the MCP cases are written against spec 014. A candidate without it fails the
round's prerequisites (spec FR-003).

## Delegation and models

Every lane's model is set at its launch, and a child never inherits one (`AGENTS.md`). The lead does every ledger
write.

| Role | Model | Why |
| --- | --- | --- |
| B3 oracles, runner and guard, and B5 tree damage, concurrency and jobs | `amazon-bedrock/global.anthropic.claude-opus-5-5` | They decide what counts as a pass, and they handle processes and concurrency |
| B1 and B2 inventory and bindings, B4 boundary targets, B6 simple cases and journeys, B7 agent harness, B8 report | `amazon-bedrock/global.anthropic.claude-sonnet-5-5` | Bounded by the oracles, the schemas and the spec text |
| Running a round's suites and collecting results | `amazon-bedrock/global.anthropic.claude-haiku-5-5` | The steps are scripted; the lane runs them and reports |
| Triage of a round's failures | `amazon-bedrock/global.anthropic.claude-opus-5-5` | Severity and duplicate merge need judgement |
| Review of bindings, findings, harness PRs and fixes | `amazon-bedrock/global.openai.gpt-6.2-sol` | Another model family than every author above |
| Driving agents in the agent suite | `claude-sonnet-5-5` in Claude Code; `gpt-6.2-sol` in Codex or Pi | Two hosts and two families, as users run them (FR-026) |
| Fix lanes of rc.11 on | per `AGENTS.md`: opus for core boundaries, sonnet for bounded fixes | Review by `gpt-6.2-sol`, and by opus for a fix that `gpt-6.2-sol` wrote |

## Risks

- **A hollow round.** A candidate that lacks part of the release scope could still fill the table. Mitigation: a
  missing or disabled in-scope capability fails the round's prerequisites, and only a capability outside the
  frozen [release scope](spec.md#release-scope) is `not-built` (FR-003, FR-014, lead question Q2).
- **The binding workload.** About 2,400 items need a binding. Mitigation: R14 proposes the `cited` bindings, and
  lanes confirm them in batches per spec, reviewed by sample.
- **Harness faults reported as product findings.** Mitigation: the review lane checks each finding against its
  reproducer outside the harness, and a harness fault becomes a harness bead (Filing findings, step 3).
- **Schemas that `hypothesis-jsonschema` can't resolve.** Mitigation: R1's per-tool gap report and the fallback
  strategies.
- **Agent cost and flakiness.** Three runs per task and host, for 13 tasks, is 78 agent runs per round.
  Mitigation: the turn and time budgets, and the two-of-three rule for the record oracle (lead question Q5).
- **Headless resume is untested** in both hosts (R12). Mitigation: the host check before the cut; a host that
  fails it marks its gate tasks `blocked`, which keeps the round from being clean.
- **A loop that never ends.** Each round can find new P2 findings. Mitigation: owner acceptance of P2 (FR-040),
  and the lead reports to the owner after the third round without a clean verdict (lead question Q15).
- **Orphaned processes on the runner** after F9. Mitigation: F9 checks the process table before it kills the
  cycle's process group, so an orphan is a finding before the cleanup hides it.
- **Budgets that don't fit 24 hours.** The budgets are estimates. Mitigation: the dry run before rc.10 freezes
  them with 30% headroom, F1 samples its tools by risk when they still don't fit, and the 24-hour deadline leaves
  anything unfinished `incomplete` or `unrun` (lead question Q9).

## Constitution Check (after design)

No change from the check before design. The harness formats stay dev-tool JSON Schemas (R7), the system under test
is the installed candidate (R2, R3), and every result is judged on the record and the published schemas (R6).

## Complexity Tracking

No violation to justify.
