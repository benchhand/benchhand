<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: validating the result envelope and guidance

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Data model**: [data-model.md](data-model.md)

Each scenario below names its commands and expected outcomes, not code. The test files are the ones in
[plan.md, Project Structure](plan.md#source-code-repository-root).

## Prerequisites

- The tools that `mise.toml` pins: `mise install`.
- The Python workspace: `uv sync --all-packages`.
- The TypeSpec toolchain: `pnpm --dir contracts install --frozen-lockfile`.

## 1. The finding names a file or an argument (B1; FR-007, FR-043, FR-044; SC-014)

```sh
just contracts          # compile, normalise, generate
just contracts-drift    # fails if a generated file differs from the tree
uv run pytest tests/test_finding_contract.py
```

Expected:

- `common/finding.schema.json` has `x-version` `1.1.0`, a `ProjectPath` definition, and `path` as a `$ref` to it.
- An argument finding with a `pointer` and a `schema_path` and no `path` validates.
- A finding with both `path` and `argument`, or with neither, fails.
- A finding with `line: 0`, or with `line` and no `path`, fails.
- Both `1.0.0` examples still validate.

## 2. The builder orders findings and names the first one (B2; US1; FR-008 to FR-012, FR-036; SC-001, SC-002)

```sh
uv run pytest packages/benchhand-core/tests/envelope/test_builder.py -k "order or first"
```

Expected:

- Info, warning and error findings in that order come back as error, warning, info. Two errors keep their
  producer's order.
- Warnings and info alone put the first warning first.
- The guidance names the first finding's subject and `path:line`.
- The interference fixture's first finding has the first part number as its subject, and its message names both
  part numbers and the overlap in mm³.
- The build-error fixture's first finding has the part number, the model file and the 1-based line.
- The thin-wall fixture's message names the part, the measured thickness and the limit.

## 3. Every result has the same honest shape (B2; US2; FR-002 to FR-006, FR-034; SC-003, SC-004)

```sh
uv run pytest packages/benchhand-core/tests/envelope/test_builder.py -k "warm or verdict or pending"
uv run pytest tests/test_envelope_contract.py
```

Expected:

- No provider gives `warm: true` with "no provider ran". One cold provider gives `warm: false`, with a reason
  that names it, even when another provider was warm.
- `warm: false` with no `warm_reason` fails the contract.
- Pass and not-assessed parts give `not_assessed`. One unknown part among passes gives `unknown`. A failure
  outweighs an unknown.
- A sweep that leaves out its joint pairs has an `envelope.items_left_out` finding that names them and why, and
  no `pass`.
- A `pending` result's next actions hold the job follow-up call, with the job id filled in and `needs_user` false.
- A verdict on any status other than `ok` fails the contract.

## 4. Malformed input is a finding (B2; US1 scenario 5; FR-035)

```sh
uv run pytest packages/benchhand-core/tests/envelope/test_conventions.py
```

Expected: a record file with a YAML error gives status `error` and a `record.unreadable` finding. The finding has
the file's project path, its 1-based line and the offending value in its message. Nothing raises.

## 5. The provenance part and the tool name (B3; FR-045, FR-046; SC-014)

```sh
just contracts
uv run pytest tests/test_envelope_contract.py -k "provenance or tool_name"
```

Expected: an envelope with a stamp validates. `EnvelopeNextAction.tool` is a `$ref` to `Tool.Descriptor.ToolName`,
and the envelope has `x-version` `0.3.0`.

## 6. The guides resolve and say the right things (B4; US5; FR-021 to FR-027; SC-009, SC-011)

```sh
uv run pytest packages/benchhand-core/tests/guide/test_guide_content.py
uvx slopvac <the shipped flow's folder>/guides/*.md
```

Expected:

- Every stage of the flow resolves for the lead and for each role it names, and every anchor exists.
- Each lead fragment opens with its goal.
- Every embedded example validates against the contract its fence names.
- No start question offers calibration or a test print as a way to pass a gate.
- The intent guide asks the two IR-175 questions and records both answers as requirements.
- The guides state that each variant or size class is its own project.
- slopvac exits 0.

## 7. `flow.guide` returns where the project is (B5, B7; US4; FR-014 to FR-020; SC-005 to SC-007)

```sh
uv run pytest packages/benchhand-core/tests/guide/test_guide_service.py
uv run pytest packages/benchhand-core/tests/api/test_flow_guide.py      # Phase 3
```

Expected:

- At each of the 13 stages, the lead and every role get the stage, the goal, the steps, the tools with their
  notes, the open gates and a next action.
- A role without its own fragment gets the lead's, and `fragment` shows it.
- An unknown role and an unknown unit are refused with a reason and the next action of FR-015 and FR-016.
- The part designer's call for one part lists only that part's gates, findings and next action.
- With FEA and stack-up off in the profile, neither check appears in the tools or the next actions.
- With no open project, the result is `ok`, with the steps to open one and the project-open call.
- While a job runs, the job's follow-up call is among the next actions.
- Through the chain, the guide's first next action equals the first next action of a transition result in the
  same state.

## 8. A large result is cut and fetched back (B6; US3; FR-037 to FR-042; SC-012, SC-013)

```sh
uv run pytest packages/benchhand-core/tests/envelope/test_bounded.py packages/benchhand-core/tests/envelope/test_retrieve.py
uv run pytest tests/test_bounded_payloads.py
uv run pytest packages/benchhand-core/tests/api/test_result_retrieve.py    # Phase 3
```

Expected:

- A result just under the chain's budget isn't cut and has no handle. One between the budget and 20,000 bytes is
  cut, and after every later step adds its largest finding the sent result is still at most 20,000 bytes.
- A failing check with more findings than fit has the following:
  - `truncated`, with counts by severity and the payload bytes left out;
  - the first error first, and the verdict `fail`;
  - guidance that counts the errors left out;
  - the retrieve call, with its handle, in the next actions.
- The retrieve calls return the rest in order, and the findings and payload joined by FR-039's rule, less the
  `synthetic: true` and `after_cut: true` findings, equal the whole's, also for a cut `refused` or `error` result. After a fallback,
  the leading parts return the saved guidance, reason, next actions, artifacts and stamp. Metadata larger than
  one part is split across parts that set `metadata_continues`, and joins back to the saved whole.
- Every cut result and every part validates against its payload contract, and stays under the bound.
- The same call on the `cli` surface is printed whole, with no handle.
- Kept parts over the budget give spec 011's fallback, with the original status and verdict and the fields of
  FR-053 for each status. A first finding that doesn't fit leaves an `ok`, `refused` or `pending` part shown
  without findings, and the first part starts with it; an `error` result gets the fallback and its one
  `chain.result.over_bound` finding. An item too large for an empty part gives `envelope.part_unshowable`, its
  part is `lossy`, and every retrieval ends.
- A handle from an ended session, or from another session of this project, is refused. Its next action is the
  original call and its arguments when the `read` tool and its arguments still check out. Otherwise, and
  with no row (no project, a deleted table, a row past the retention with no write since, an unavailable
  database), the next action is `flow.guide`.
- A handle that names no saved result, and a handle whose row names another project, get the same refusal,
  with no re-run call and no tool name.
- At the session limits the oldest results are dropped, their handles are refused as expired, and the other
  handles still work.
- A seeded secret-like value is absent from every finding, saved row and captured log. (Superseded by ADR-0026; see 008 FR-035 and FR-040: nothing scans or hides values, and the seeded-secret check is not built.)
- After a reconnect to the same server process, a handle still works.
- An `x-bounded` mark on a list with `minItems` or `contains`, or under a conditional, fails
  `test_bounded_payloads.py`.

## 9. The bootstrap text carries one message (B7, B9; US6; FR-029 to FR-031; SC-008)

```sh
uv run pytest packages/benchhand-core/tests/guide/test_bootstrap_text.py
```

Expected:

- The first 512 characters of `instructions.md` hold the whole message of FR-029.
- `SKILL.md` holds the same message, in at most 25 lines, with no process steps.
- A rendered profile body states its role and the call `flow.guide(role=…, unit=…)`, and nothing else.

## 10. The whole check

```sh
just check
```

Expected: it passes, including the contract drift check, `just capabilities` with `bounded-results` planned, and
the ruff complexity limits.

## Phase gate

At each phase's review gate, run the built builder and guide service against a copy of a real record, as the design
plan's Steps ask. Record the commands and their output in `docs/phases/phase-N.md`. Keep test-project data out of
the repository.
