<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: validating the tool contract and middleware

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Data model**: [data-model.md](data-model.md)

Each scenario below names its commands and expected outcomes, not code.
The test files are the ones in [plan.md, Project Structure](plan.md#source-code-repository-root).

## Prerequisites

- The tools that `mise.toml` pins: `mise install`.
- The Python workspace: `uv sync --all-packages`.
- The TypeSpec toolchain: `pnpm --dir contracts install --frozen-lockfile`.

## 1. The descriptor contract compiles and generates (B1; US1; FR-001 to FR-014)

```sh
just contracts          # compile, normalise, generate
just contracts-drift    # fails if a generated file differs from the tree
uv run pytest tests/test_tool_contracts.py tests/test_contracts_gen_tools.py
```

Expected:

- `packages/benchhand-contracts/src/benchhand_contracts/tools/registry.json` exists and validates against
  `tool/registry`.
- Each tool in it has a bundled input schema and a bundled output schema with no remote `$ref`.
- The generator test shows a descriptor `const` with an unknown access value failing to compile (`unassignable`),
  and one with an extra field failing too (`unexpected-property`).
- The published input schemas no longer carry `x-tool` or `x-tool-payload`.

## 2. The descriptor checks refuse what the spec refuses (B1; US1 scenarios 2 to 5)

```sh
uv run pytest packages/benchhand-core/tests/middleware/test_descriptors.py
```

Expected: each of these is refused with a finding that names the tool:

- a body with no descriptor;
- a read tool marked destructive;
- a read tool that isn't read-only;
- a read tool of class `release`;
- an idempotency key naming a missing input field;
- an unknown flag;
- two descriptors with one name;
- an admin descriptor offered for MCP.

A tool whose flag is off is absent from the registry's MCP view.

## 3. The catalogue agrees with the descriptors (B1; FR-015 to FR-019, FR-059; SC-003)

```sh
just capabilities
uv run pytest tests/test_capability_catalogue.py
```

Expected:

- `just capabilities` passes;
- no writing tool has `gate: unspecified`, and `job-handle` is gone;
- `policy.set` is no longer an MCP tool;
- `middleware-chain` is phase 2;
- `version.seal` and `result.retrieve` are listed;
- the test shows the check failing when a registry entry disagrees with its catalogue entry on access, class, mode,
  phase or flag.

## 4. Every call passes all six steps, in order (B2; US3; FR-020 to FR-030; SC-001)

```sh
uv run pytest packages/benchhand-core/tests/api/test_chain_wiring.py
```

Expected: for every synthetic test tool:

- a recording step shows validation, policy, audit, provenance, cache and telemetry acting inbound in that order,
  outbound in reverse, then commit;
- a refused call shows the later inbound steps and the body not running, while audit, provenance and telemetry
  still act.

After B5, the final-chain acceptance test runs the same tools through the real steps and checks the stamp and the
audit entry of each call:

```sh
uv run pytest packages/benchhand-core/tests/api/test_chain_acceptance.py
```

The chain's overhead per call, against the plan's goal, is measured by `tools/chain_run`, not by a test.

## 5. Bad input gives a named finding (B3; US2; FR-035 to FR-037; SC-002)

```sh
uv run pytest packages/benchhand-core/tests/middleware/test_validation_step.py
```

Expected:

- every invalid conformance fixture of every input contract gives status `error`, with one finding per violation,
  each carrying its pointer and schema path;
- the body never runs, and the project folder is unchanged;
- an unknown argument is a finding;
- a tool that returns a payload its contract refuses gives `error` with no payload.

This scenario needs spec 008's argument finding (plan, M1). Until then the test is marked as blocked on it, not
skipped silently.

## 6. Stamps are deterministic (B3; US5; FR-048 to FR-051; SC-005)

```sh
uv run pytest packages/benchhand-core/tests/middleware/test_provenance_step.py
```

Expected:

- two identical calls on unchanged files give equal stamps;
- changing one input file changes only that file's digest;
- changing one argument changes only `arguments_sha256`;
- a refused call carries a stamp that names no provider;
- the RFC 8785 test vectors pass in `test_digest.py`.

## 7. The audit records every call and decides nothing (B3; US6; FR-043 to FR-047; SC-006)

```sh
uv run pytest packages/benchhand-core/tests/middleware/test_audit_step.py
```

Expected:

- each call, including a refused and a failed one, writes one line to `.benchhand/logs/audit/<date>.jsonl`;
  after a rotation by size, it writes to `<date>.<n>.jsonl`, where n is 1, 2 and so on;
- every line validates against `tool/audit`;
- no line holds an argument value;
- an unwritable logs folder leaves the call's status and payload as they were and adds the warning
  `chain.audit.not_written`;
- deleting the audit folder before a sequence of gate steps, with the stand-in stage check, gives the same
  envelopes as with the folder present;
- files older than the retention setting are removed at chain start;
- after a torn tail that another process left, a fresh process's entry is whole and on its own line.

## 8. Unknown refuses at the stage check (B4; US4; FR-039 to FR-042; SC-004)

```sh
uv run pytest packages/benchhand-core/tests/middleware/test_policy_step.py
```

Expected:

- with the stand-in that follows spec 001, FR-043, at every stage of the shipped flow, class `none` is never refused
  and an out-of-stage `release` is refused with a reason and a next action;
- a synthetic `sync-or-job` release started as a job meets the same refusal, and no job runs;
- with the default `StageCheckUnavailable`, every `seal`, `freeze` and `release` call is refused with
  `chain.policy.stage_unknown`.

## 9. A failing step is named and never crashes (B2 and B3; FR-031 to FR-034, FR-061; SC-007)

```sh
uv run pytest packages/benchhand-core/tests/middleware/test_chain_failures.py
```

Expected, for each row of FR-061's table, when its step is made to raise on each kind of call in the row's
"Reached on" column. A stand-in cache gives the cache answer:

- no traceback reaches the envelope, and each finding's code names the step;
- an inbound validation or policy failure stops the body with status `error`;
- an outbound validation failure keeps the status, withholds the payload and says whether the body ran;
- an inbound cache failure runs the body as a miss, with a warning; an outbound one stores nothing;
- an audit or provenance failure after a successful write keeps `ok` and the payload, and adds a warning;
- a telemetry failure leaves the envelope unchanged and writes a line to the chain log;
- on a refused call, a warning goes after the refusal's findings.

## 10. The empty slots change nothing (B5; US7; FR-053, FR-054)

```sh
uv run pytest packages/benchhand-core/tests/api/test_chain_wiring.py -k slots
```

Expected:

- the envelopes with empty cache and telemetry slots equal those with recording stand-ins;
- a refused call never reaches the cache slot.

## 11. The Phase 2 review gate: a copy of a real record

The design plan requires running the built code against a copy of a real project record (`docs/design-plan.md`,
Steps). The run is a built-service invocation outside the test suite: the dev tool `tools/chain_run/` builds the
chain from the installed packages, runs a synthetic read tool and a synthetic write tool through it on that copy,
and writes their envelopes and audit lines to a temporary folder.

```sh
cp -R <real project> "$(mktemp -d)/record"
uv run python -m chain_run --record-copy <that copy>
```

Expected: the envelopes validate, each audit line names only digests and codes, and the copy's `hw/` is
byte-identical before and after the read tool. The phase doc records the commands and their output, never the
record's content (constitution X).

## 12. The call path, dispatch, the parser and startup hold (B2 and B3; FR-060, FR-062, FR-064, FR-067, FR-069, FR-070)

```sh
uv run pytest tests/test_call_path_imports.py tests/test_installed_registry.py \
  packages/benchhand-core/tests/middleware/test_dispatch.py packages/benchhand-core/tests/middleware/test_parse.py \
  packages/benchhand-core/tests/middleware/test_finaliser.py
```

Expected:

- an edge module that imports a tool body fails the import rule, and `record migrate` is the only exception;
- an admin descriptor called with surface `mcp` or `debug` is refused with `chain.dispatch.admin_refused`, and an
  unknown tool with `chain.dispatch.unknown_tool`;
- arguments over 1 MiB or 64 levels deep are refused before validation, and `parse_arguments` refuses a duplicate
  key and a `NaN`;
- a registry with a missing or non-local schema, or a body without an entry, refuses to load, also from installed
  wheels;
- `call.job_finaliser()` holds the starting call's context, digest and tool report; `finalise` validates, stamps
  and audits the job's result once, with the job id, and a second call returns the same bytes and writes nothing;
- a `FinishedJob` with another tool or other arguments gives `chain.job.mismatch`, and no output gives
  `chain.job.output_invalid`.

## 13. Containment, allowlists, the audit budget and the cut seam (B3; FR-063, FR-065, FR-066, FR-071)

```sh
uv run pytest packages/benchhand-core/tests/middleware/test_containment.py \
  packages/benchhand-core/tests/middleware/test_allowlists.py \
  packages/benchhand-core/tests/middleware/test_cut_seam.py
```

Expected:

- a reported input outside the project and every named root gives `chain.provenance.input_outside_roots`, and no
  digest or outside path. So does a link out of them, and a file that isn't regular;
- the digest is of the bytes the body read through `open_input`. (Superseded by ADR-0026: the check that a parent
  folder swapped for a link between the check and the open fails the open is not built; see FR-065.)
- a FIFO with no writer is refused at once, and the test can't hang, because it runs the open in a subprocess
  with a timeout;
- a file under a named root is stamped by that root and a relative path;
- an unknown tool name is recorded as `unknown_tool: true`, with no name and no hash, in the audit entry and the
  stamp, and no argument value or file content is in an audit line (FR-044, FR-066). The seeded-secret check
  (SC-009) and the audit byte budget are superseded by ADR-0026;
- in a long-lived run, audit files older than the retention are pruned, and every tool outcome stays (SC-011);
- after spec 008's B6, an oversized result validates, fits under the bound after every later step's finding, keeps
  the verdict and returns the rest through `result.retrieve` (SC-012). The fallback does the same, with its
  measured size under the bound. A handle whose save failed answers `envelope.handle_not_saved`, and one dropped
  at the session limits answers `envelope.handle_expired`.

## 14. Everything together

```sh
just check
```

Expected: exit 0, including `lint`, which enforces the ruff complexity limits, `typecheck`, `contracts-check`,
`capabilities`, `reuse` and `spell`.
