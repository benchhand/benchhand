<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: Tool contract and middleware

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

Each entry states the decision, why, and what else was weighed. Facts carry a pointer. An entry marked
"untested" has not been run here.

## R1. Where the chain lives

- **Decision**: package `benchhand-core`, module `benchhand_core.middleware`. The chain imports neither the MCP
  SDK nor Typer. The MCP server (spec 24) and the CLI (spec 009) call it through one entry point,
  `Chain.call(tool_name, raw_arguments, context)`, which takes the request's argument bytes and returns an
  envelope.
- **Rationale**: the design plan puts the middleware in core (`docs/design-plan.md:65`, `:81`). FR-055 needs
  the chain to run without the server in Phase 2. The CLI, `debug call` and the server must share one path
  (FR-022), and only core sits under all three.
- **Alternatives**: the `benchhand` package, beside the future server. That was rejected because Phase 2 has
  no server, and read-only commands would then import the server.

## R2. How a tool declares its descriptor in TypeSpec

- **Decision**:
  - `contracts/tool/descriptor.tsp` declares the `ToolDescriptor` model.
  - The spec that owns a tool writes the descriptor as a TypeSpec `const` typed by that model, in the same file
    as the tool's input and payload models.
  - Two extensions on the input model point at it: `@extension("x-tool", <const>)` and
    `@extension("x-tool-payload", <payload model>)`.
  - The normaliser lifts both out of the published schemas into a generated tool registry.
- **Rationale**: a spike against the pinned TypeSpec 1.18.0 (`contracts/package.json`), run in a scratch
  directory, showed:
  - the checker rejects a const that breaks the model: an unknown union member gave `unassignable`, and an extra
    property gave `unexpected-property`;
  - `getExtensions` returns the const's value as plain JSON, and `contracts/scripts/declarations.mjs` already
    reads extensions this way;
  - the JSON Schema emitter writes `x-tool` into the input model's schema as an object, and `x-tool-payload` as
    a `$ref` to the payload model.

  So a descriptor gets its type check from the compiler, and its contract references stay references. There
  is still one source, and no hand-written copy (ADR-0017, FR-003).
- **Alternatives**:
  - A YAML registry of descriptors beside the contracts. That is a second source of the same facts, so it was
    rejected under ADR-0017.
  - A custom TypeSpec decorator library. It works, but it adds a JavaScript library to maintain, and the
    `const` gives the same check.
  - Enumerating `const` declarations through the compiler API. The 1.18 declaration files (`program.d.ts`,
    `checker.d.ts`) expose no lookup of consts by namespace, so a tool would have no anchor.

## R3. What is generated from the descriptors

- **Decision**: `tools/gen/contracts_gen` gains a tools target that writes, under
  `packages/benchhand-contracts/src/benchhand_contracts/tools/`:
  - `registry.json`, validated against the published `tool/registry` contract;
  - for each tool, a bundled input schema and a bundled output schema, with every `$ref` inlined into local
    `$defs`, so that a host can read them without fetching anything.

  The output schema is the envelope with `payload` narrowed to the payload contract, and `payload` stays optional,
  because a refused or failed result carries none (FR-010, ledger 008-M8). The new directory joins the drift check
  and the ruff excludes, as the other generated directories do (`pyproject.toml:32`).
- **Two tasks** (analyze C7): registry generation and schema bundling are separate. The bundler resolves every
  `$ref` locally, checks that the result holds no remote reference, and is tested against accepted and refused
  instances of each tool.
- **Rationale**: ADR-0017 lists MCP tool schemas as generated from the published JSON Schema. Hosts register
  `inputSchema` and `outputSchema` as given, and remote `$ref`s don't resolve in them (assumption).
- **Alternatives**: building the schemas at server start. That was rejected because the drift check couldn't see
  them, and a contract change would reach hosts unreviewed.

## R4. Validation without coercion

- **Decision**:
  - The chain provides the one strict parser, `benchhand_core.middleware.parse.parse_arguments(raw: bytes)`, which
    refuses duplicate keys and constants such as `NaN` (`json.loads` with `object_pairs_hook` and
    `parse_constant`). Every edge, spec 24's server and spec 009's command line, calls it once per request, and
    the tests build their fixtures with it too (FR-067).
  - The parsed value is plain `dict` and `list`, as `json.loads` builds it, and is the one representation
    through dispatch: validation checks it, the policy step reads the same object, and the digest is of its
    RFC 8785 bytes. No step may change it after validation. A test recomputes the digest after the body returns
    and finds it equal.
  - Dispatch refuses arguments over 1 MiB or 64 levels deep (FR-069).
  - The validation step first checks the I-JSON domain (RFC 7493): integers within ±2^53 and valid Unicode
    strings. A value outside it gives `chain.validation.argument_not_json`, with the pointer and the input
    contract's `$id` as its schema path (FR-067, ledger 008-M7).
  - The validation step then calls `benchhand_contracts.validation.violations(schema_id, arguments)` on that
    value before anything else reads it.
  - Each `ContractViolation` becomes one finding with `pointer` and `schema_path`.
  - The tool body gets the validated arguments as the generated pydantic model, built with
    `model_validate_json(rfc8785.dumps(arguments), strict=True)` from the whole validated object, the
    idempotency key field included. The digest is of a different serialisation: the RFC 8785 bytes of the
    object less that field (R5, FR-049). Both come from the one validated object, so they can't disagree on any
    other field. A test gives a call an idempotency key and checks the body's model holds it. It checks that two
    calls differing only in the key have equal digests. Strict JSON mode takes an enum's string, and refuses a coercion such
    as `"false"` for a boolean.
  - The outbound pass validates the whole envelope against the tool's bundled output schema.
- **Rationale**: `violations()` already returns every violation, each with its JSON Pointer and its schema path
  after following `$ref` (`packages/benchhand-contracts/src/benchhand_contracts/validation.py:59`). It treats
  NaN and Infinity as the only violation (`:64`). Objects are sealed (`contracts/main.tsp:14`), so an unknown
  argument is already a violation (spec, US2 scenario 3). Strict mode stops pydantic from coercing a value
  that the schema would have refused. The schema has already refused it, but strict mode keeps that true if
  the two ever disagree.
- **Probe** (verify 2026-11-28, read-only, run with `uv run --no-sync python probe.py` in the worktree; pydantic
  2.14.4, jsonschema 4.26.0). The envelope contract and its generated model stood in for an input contract:

  | Representation | `violations()` | `model_validate(strict=True)` | `model_validate_json(strict=True)` |
  | --- | --- | --- | --- |
  | plain `dict` and `list` from the strict parser | 0 violations | refused: an enum field wants an `Enum` instance, not `"ok"` | accepted |
  | `MappingProxyType` and `tuple` (frozen) | 1 violation at `/`: not an object | refused: not a dictionary | refused: not JSON-serialisable |
  | plain, with `needs_user: "false"` | 1 violation | lax mode coerces it to `False` | refused |

  The strict parser refused `{"a": 1, "a": 2}` (duplicate key) and `{"a": NaN}`. So plain values pass the
  validator, and only strict JSON mode builds the model without coercion. `rfc8785` isn't installed until B1
  adds it, so the probe used `json.dumps` bytes. Strict JSON mode parses any valid JSON text, so canonical bytes
  behave the same (assumption, retested in T013).
- **Alternatives**:
  - letting the SDK or pydantic validate. That breaks FR-036. See R13 for the SDK's default;
  - frozen mappings with a custom type checker for the validator. The probe shows the model path refuses them
    too, so that would need a second adapter;
  - `model_validate(value, strict=True)` on the plain value. The probe shows it refuses every enum field.

## R5. The arguments digest

- **Decision**: the digest is the sha256 of the validated arguments, less the descriptor's idempotency key field,
  serialised as RFC 8785 (JCS) canonical JSON (FR-049, ledger 004-Q5). `digest.py` lands in B1, so that specs 003
  and 004 reuse it without waiting on spec 008 (ledger 004-M4, 003-M10). Spec 007's evidence digest
  (`fingerprints.digest`, once `canonical_sha` in `record/evidence/digest.py`, merged by bhn-aebo) is sorted-key
  JSON, not JCS, and that is spec 007's item.
- **Package**: the `rfc8785` package from PyPI, which is pure Python and Apache-2.0 licensed. That is a fact
  from memory, untested here, and the implementation task checks the licence and pins the package. A test checks
  the RFC 8785 test vectors.
- **Rationale**: the design plan already makes JCS normative for the CEL profile manifest
  (`docs/design-plan.md:165`, `:554`), and spec 002 needs the same function. One helper,
  `benchhand_core.middleware.digest`, serves both.
- **Alternatives**:
  - `json.dumps(sort_keys=True, separators=...)`. It differs from JCS for floats and for non-ASCII text, so two
    hosts could digest the same arguments differently.
  - Our own JCS. The number formatting is the hard part, and a maintained package exists.

## R6. The step interface and the fixed order

- **Decision**:
  - The step is a Python `Protocol` with three methods:
    - `inbound(call)` returns `None` to continue, or an envelope to refuse;
    - `outbound(call)` adds to the envelope through the call object;
    - `commit(call)` records the final result, as described below.
  - `call` is one `CallState` object. It holds the descriptor, the `CallContext`, the `ToolReport` of input files
    and providers, and, after the tool, the envelope. It holds no raw arguments (analyze C8, FR-024). The chain
    keeps the raw value outside `CallState` and hands it to the validation step alone, through its
    `check(raw, call)` method, which the chain calls in place of validation's `inbound`. `CallState.arguments` is
    set only when validation passed. On a refusal, `CallState.refusal` holds the codes and pointers, with no
    values.
  - The chain holds the six steps as a fixed tuple. Only the three slots can be filled: the policy step's stage
    check, the cache and the telemetry. They are filled through one `ChainSlots` value, and nothing can reorder
    them (FR-030).
- **Rationale**: one state object keeps every step function within ruff's `PLR0913` default of 5 arguments, and
  keeps each step's body under `C901` 10 (`pyproject.toml:43`, `:48`). A tool never touches the chain, so a
  tool author writes no chain code (SC-008).
- **The commit phase**: in reverse order, validation checks the final envelope last (FR-037), after audit and
  telemetry have acted. If the audit wrote its entry during the outbound pass, it could record `ok` for a
  result that validation then turns into `error`. So the step interface has a third method, `commit(call)`.
  The chain calls it on audit, cache and telemetry, in that order, after the whole outbound pass:
  - the audit writes its line with the final status;
  - the cache stores the final stamped envelope, only on a miss whose final status is `ok`. A hit stores nothing,
    and a refused call or an `error` result never reaches a store. The stored envelope keeps that call's chain
    warnings (FR-050);
  - telemetry sees the final envelope.

  If the audit write fails, the chain adds the `chain.audit.not_written` warning, and if the cache store fails,
  the `chain.cache.failed` warning with nothing stored. Each is built from the generated `Finding` model and is
  added after the outbound validation check, so the chain validates the envelope once more. The order of FR-021 holds for `inbound` and
  `outbound`, and `commit` only records what that order produced. Spec review checks this reading.
- **Failure isolation**: the chain wraps each step call. An exception gives the outcome in FR-061's table, by
  step and pass. Validation and policy on the way in give status `error` with `chain.<step>.failed`. An outbound
  validation failure keeps the status and withholds the payload, because the body ran. Audit, provenance and
  cache add a warning and keep the outcome. Telemetry changes nothing and writes a line to the chain log. A
  warning on a refused call goes after the refusal's findings (analyze C2). No traceback
  reaches the envelope. The prototype case `reference/skills/cad-model/tests/test_cad_model.py:2859` ("refuses
  the part with a named finding and no traceback") is ported as the step-failure test.

## R7. Finding codes and finding order

- **Decision**: the chain's stable codes are:
  - `chain.dispatch.unknown_tool` and `chain.dispatch.admin_refused` (FR-064);
  - `chain.validation.argument_invalid`, `chain.validation.argument_not_json` and
    `chain.validation.arguments_too_large`;
  - `chain.validation.result_invalid`;
  - `chain.result.over_bound` (FR-063);
  - `chain.provenance.input_outside_roots` (FR-065);
  - `chain.policy.stage_unknown`;
  - `chain.audit.not_written`;
  - `chain.provenance.not_stamped`;
  - `chain.job.mismatch`, `chain.job.output_invalid` and `chain.job.not_succeeded` (FR-062);
  - `chain.<step>.failed`.

  Each matches the finding code pattern (`contracts/common/finding.tsp:18`). Steps add their findings through the
  ordering function of spec 008's envelope builder: errors first, the producer's order kept within a severity
  (spec 008, FR-008). Until that builder lands, the chain applies the same stable severity sort, and the swap
  removes it. A finding added after the cut, or on the command line after `refresh_guidance()`, is appended
  after the part shown in step order, and nothing re-sorts it; outbound validation's error goes first (FR-028).
- **Rationale**: FR-028 and FR-029. A stable sort by severity keeps the first actionable finding first and drops
  nothing.

## R8. The policy slot and its stub

- **Decision**:
  - The slot takes a `StageCheck` with one method, `check(context, stage_gate_class)`. It returns either allowed,
    or refused with a reason and next actions in the shape of spec 001, FR-010.
  - Class `none` never calls it (FR-040).
  - Until spec 001's stage check lands, the default is `StageCheckUnavailable`. It refuses every `seal`, `freeze`
    and `release` call with status `refused`, the finding `chain.policy.stage_unknown` and the next action
    `flow.guide`.
  - Tests use a stand-in that follows spec 001, FR-043. The stand-in lives in the tests only.
- **Rationale**: FR-032 and constitution V: unknown never counts as pass. A stub that allowed everything would
  ship an open stage check, and this stub can't.
- **Swap point**: `ChainSlots.stage_check`. Spec 001's tasks replace the default with the engine's stage check,
  and the policy-step tests rerun against it.

## R9. The audit

*Superseded in part by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-043, FR-066, FR-068 and FR-071. The 1 s lock wait and its skipped write, the 0700 and 0600 modes, the 64 MiB byte budget and the SHA-256 of an unknown tool name are gone: an unknown name is recorded as `unknown_tool: true`, with no name and no hash. Current rule (FR-068): the step takes the lock with `LOCK_EX | LOCK_NB`, so it never waits. On contention it writes no entry and adds `chain.audit.not_written`. The bullets below state the current rule.*

- **Decision**:
  - The audit is JSON Lines, one file per UTC day, under `.benchhand/logs/audit/`, with one `AuditEntry` per call.
  - Each entry is the generated `AuditEntry` model's JSON, one line with control characters escaped, written with
    one `write()` on a file opened with `O_APPEND`. A failed or partial write adds
    `chain.audit.not_written` (FR-068).
  - A short write leaves a partial line, and the next append can come from another process or after a restart.
    So no process keeps a memory of it. Before each append, the step takes `fcntl.flock(fd, LOCK_EX | LOCK_NB)` on the
    file, without waiting, and reads the file's last byte with `os.pread`. When the file is not empty and
    doesn't end in `\n`, the append writes `\n` first. The partial line then stays one unreadable line and the
    next entry is whole. The lock is released after the one write, and a process that dies releases it. A lock
    that another process holds skips the write and adds `chain.audit.not_written`. A reader such as `tail` or a
    person skips a line that doesn't parse. Tests run two processes appending at once, and check that every
    line that parses is a whole entry. They leave a torn tail from one process and append from a fresh one, and
    check that the new entry is whole and on its own line.
  - The folder and files are made with the process's own umask and no mode is set (ADR-0026).
  - At chain start and at each rotation, files older than the retention setting are removed. The default is 30
    days, the same estimate as spec 004's journal (spec 004, A-4). A file that can't be removed is left for the
    next time.
  - A file is rotated at 8 MiB or the UTC day. There is no byte budget (FR-071, ADR-0026).
  - The day's first file is `<YYYY-MM-DD>.jsonl`, and each rotation by size starts `<YYYY-MM-DD>.<n>.jsonl`,
    where n is 1, 2 and so on. A writer picks n as the day's highest n plus 1, with n as a number, never as the
    name's text (lead, PR 141).
  - The entry's fields come from an allowlist: codes and digests, and a `reason_code` in place of the free-text
    reason (FR-066, analyze S3).
- **What the audit is** (owner, 2026-11-28, analyze S5): best-effort local history that isn't tamper-evident.
  The phase doc and `docs/contract/tool-descriptor.md` say so. Retention and deletion are deliberate gaps.
  - Nothing reads the audit except people and `tail` (FR-046).
- **Rationale**: ADR-0023 §6 keeps logs as files that stream. Spec 003, FR-044 puts the audit under
  `.benchhand/logs/`. Several servers can share a project, one per harness session, and one append per line
  keeps lines whole on a local file system (assumption; a sync folder or a network mount may not keep them
  whole).
- **No project** (lead, 2026-11-28): a call with no project writes to `logs/audit/` under the user state
  directory, `BENCHHAND_STATE_DIR` when set or else the platform's user state folder (spec FR-045). The default
  is `platformdirs.user_state_path("benchhand")`: on Linux `$XDG_STATE_HOME/benchhand` or
  `~/.local/state/benchhand`, and on macOS `~/Library/Application Support/benchhand` (ledger 003-M11, shared with
  spec 003). `platformdirs` is in `uv.lock` only as a dependency of the dev tool `black`, so the audit task adds
  it to core and checks its licence, as with `rfc8785`.

## R10. The provenance stamp

- **Decision**:
  - A tool reports what it used through `CallState.report`. `open_input(path)` runs the containment check of R18
    and returns a read-only binary handle. The body reads the file through it, and the handle hashes the bytes as
    they are read. `provider(name)` records a provider by its registered name.
  - A policy contribution file that the flow engine applied is a provider, by its provider name and version, and
    never an input (ledger 001-M10).
  - The stamp's fields come from an allowlist. A provider's name and version come from the manifest that spec
    010's host registered, never from the provider's own reply. Each field must match its contract pattern and
    length, or it is left out with `chain.provenance.field_invalid` (FR-066).
  - The stamp lists the inputs sorted by path and the providers sorted by name. It holds no time and no call id.
  - In Phase 2 every input is hashed from its bytes. No fingerprint memo exists yet, and a seal, freeze or release
    must hash bytes anyway (FR-051, ADR-0023 §5).
- **Rationale**: FR-049 to FR-051. Two prototype cases are ported as behaviour:
  - a timing is never a key input (`reference/skills/cad-record/tests/test_store.py:87`), which becomes "time
    and call id never enter the stamp";
  - code digests name explicit files (`:90`), which becomes "the stamp names only the inputs the tool
    reported".
- **Phase 4**: spec 010's host reports the providers and their code digests (spec 010, FR-029 and FR-066). Until
  then the stamp's provider list is empty, because no Phase 2 tool calls a provider.

## R11. Jobs through the chain

- **Decision**:
  - A tool with execution mode `sync-or-job` or `job` starts its job from its own body. That body runs inside the
    chain, after the inbound steps have passed with the tool's own descriptor (FR-023).
  - The seam is spec 004's protocol, `ResultFinaliser.finalise(finished: FinishedJob) -> bytes` (spec 004,
    research R10 and data model; FR-062). `FinishedJob` holds the job id, the tool name, the validated call
    arguments, the final status and the worker's output, or none.
  - The tool body gets its finaliser from `CallState.job_finaliser()`, which binds the starting call's
    `CallContext`, descriptor, arguments digest and `ToolReport`. The body passes it in `JobStart`. The job
    service passes only the finished job, so nothing has to cross the seam twice.
  - When the job is reaped, spec 004's service calls `finalise` once. The finaliser checks the tool name and the
    arguments digest against the ones it holds, builds the envelope from the worker's output with spec 008's
    builder, runs the outbound steps and commit with the held context and descriptor, and returns RFC 8785 bytes.
    The envelope is validated against that tool's output schema, stamped, and audited with the job id. A second
    call returns the same bytes and runs nothing. The job service keeps the bytes.
  - `jobs.result` is its own call: it passes the chain with its own descriptor, stamp and audit entry, and its
    payload nests the finalised envelope unchanged.
  - A pending result gets its own audit entry and stamp (FR-048).
  - A job that a restart interrupted was never finalised, so no completion entry exists, and spec 004 answers
    `interrupted`.
- **Rationale**: spec 010, FR-047 states the same: "The job's start MUST pass the spec 011 chain with the
  descriptor of the tool that runs it".
- **Direct `jobs.start`** (lead, 2026-11-28): `jobs.start` refuses seal, freeze and release kinds, so only the
  tool of that class starts such a job (spec FR-023). Spec 004 adds the refusal.

## R12. The catalogue check

- **Decision**: `tools/catalogue/capability_catalogue` reads the generated `registry.json` and fails on:
  - a built tool with no descriptor;
  - a descriptor with no catalogue entry;
  - a disagreement on access, stage-gate class, execution mode, phase or flag (FR-015).

  `capabilities.schema.json` takes its access, class and mode values by `$ref` to the published
  `tool/descriptor` schema, so the two vocabularies can't drift. An admin descriptor matches the catalogue `cli`
  entry of the same words: the name `policy.set` matches `policy set`.
- **Rationale**: FR-015 and FR-016. Bead `bhn-9rf` is the classification half and is enrolled at the tasks step.
- **Alternatives**: generating the catalogue from the descriptors. FR-015 rules that out: the catalogue also
  plans tools that aren't built.

## R13. The MCP SDK's own validation, a note for spec 24

- **Fact**: in `mcp` 1.30.0, the low-level server's `call_tool` decorator defaults to `validate_input=True`
  (`mcp/server/lowlevel/server.py:498` in the local uv cache). That returns an SDK error result, not an
  envelope. FastMCP's tool decorator builds pydantic argument models from the function signature, which can
  coerce (assumption, from the SDK's design).
- **Consequence**: spec 24 must register benchhand tools with the generated schemas and `validate_input=False`,
  and must not use FastMCP's decorated tools for them (FR-036). The design plan names SDK v2
  (`docs/design-plan.md:356`), so spec 24 rechecks this there. The chain doesn't depend on it.

## R14. The cache and telemetry slots

- **Decision**: both are pass-through steps that add nothing. The cache slot's interface already carries the
  stamp's `cached` flag and runs after policy (FR-053). At commit, the telemetry step gets one record built from
  the allowlist of FR-066, not the envelope (data-model.md, "Telemetry"; FR-054). The record holds the tool name,
  access, class, status, finding codes, duration and `cached`, and no paths or digests.
  No OpenTelemetry dependency lands now.
- **Rationale**: the step list must be fixed now so that the later steps fit without changing any tool (US7).

## R15. Flags

- **Decision**: this spec adds no flag. The registry takes the set of enabled flags from the edge, the CLI or the
  server, which evaluates them once per run. The registry drops tools whose flag is off (FR-013). The descriptor
  check fails on a flag name that isn't in `packages/benchhand/src/benchhand/flags.yaml`.
- **Rationale**: the constitution's flag rule lets only the edge evaluate a flag. Nothing here is reachable by a
  user until spec 24 registers tools.

## R16. The audit retention setting

- **Decision**: the contract `tool/audit` defines `AuditSettings` with `retention_days`. The chain takes the value
  from its configuration, and defaults to 30.
- **Home**: spec 009 owns `benchhand.toml` (lead, 2026-11-28) and composes `AuditSettings` into it. Until it
  does, the chain uses the default. The plan lists this as cross-spec mismatch M9.

## R17. The call site of spec 008's cut

- **Decision** (lead, 2026-11-28, ledger 008-Q2): on the MCP surface, `bounding.py` calls spec 008's `bound()`
  after the outbound provenance step, and before the outbound audit, policy and validation steps and the commit
  (FR-063).
- **The reserve**: the budget is spec 008's bound less `CHAIN_RESERVE_BYTES`. The reserve holds one finding from
  each step after the cut, at its longest serialised size: the outbound audit warning, the outbound policy warning,
  the outbound validation finding, and the commit's `chain.audit.not_written` and `chain.cache.failed`. The chain's messages are fixed
  strings in `findings.py`, so a test computes the reserve from them, and the constant must be at least that.
- **The fallback**: the chain sends it when the parts spec 008 keeps whole don't fit the budget, or when an
  `error` result's first finding doesn't fit beside them. It holds the status, the verdict, `warm` and
  `warm_reason`, `truncated`, the handle and its retrieve next action, and the stamp. Its one
  `chain.result.over_bound` finding has `synthetic: true` and counts the left-out findings by severity. It is an
  error when a left-out finding is one. Everything else stays in the saved result, in order, so FR-029 holds.
- **Fields the status requires** (verify 2026-11-28; `contracts/envelope/envelope.tsp:25-34`):
  - `refused` needs `reason` and at least one next action. The retrieve action is the next action. The tool's
    reason stays when its serialised size is at most `FALLBACK_REASON_BYTES`, an estimate of 1 KiB. A longer
    reason stays in the saved result, and the fallback carries the fixed `FALLBACK_REASON` from `findings.py`;
  - `pending` needs `job`, kept whole, and keeps the job follow-up call among its next actions (spec 008
    FR-006). Its largest schema-valid form must fit `JOB_HANDLE_MAX_BYTES`, an
    estimate of 11 KiB. Today it has no largest form: a re-verify built a schema-valid pending envelope of
    20,288 bytes against the 20,000-byte bound, because `Timestamp` (`contracts/jobs/job.tsp:62`) accepts any
    number of fractional digits. The bound needs the contract change of plan A8 (spec 004's contract):
    timestamps in UTC with `Z` and at most three fractional digits, and a maximum length on every string.
    With A8's proposed limits, the largest handle is about 10.6 KB: 3,000 bytes each for `progress.message` and
    `error`, whose control characters escape to 6 bytes, 2,048 bytes each for the two paths, and about 500 for
    the rest (estimate; T025 measures it);
  - `error` needs one finding, and `chain.result.over_bound` is it.
- **The reserve's size**: `CHAIN_RESERVE_BYTES` is the most the later steps add. `FALLBACK_BYTES` is the largest
  fallback: its fixed parts, the reason or job allowance, and the larger of the stamp and the stamp-saved
  warning. When the stamp keeps the fallback over the budget, the stamp stays in the saved result and
  `chain.provenance.stamp_saved` takes its place (FR-048). A test computes both values from `findings.py` and
  the contracts' bounds, and checks that `FALLBACK_BYTES` plus the reserve is under spec 008's bound.
- **The budget, rechecked** (lead amendment for 008, after the approval packet). The fallback also carries
  `warm` and `warm_reason`, the `synthetic` flag, and on `pending` the job follow-up call. The largest fallback
  is the `pending` one. Its parts, in RFC 8785 bytes (estimates; T025 measures them):

  | Part | Bytes |
  | --- | --- |
  | the job handle, `JOB_HANDLE_MAX_BYTES` (spec 004) | 11,264 |
  | `warm` and `warm_reason`: 200 characters, each at most 6 bytes as a `\u00XX` escape | about 1,230 |
  | the `chain.result.over_bound` finding: fixed message and action, the counts, `synthetic: true` | about 600 |
  | the `chain.provenance.stamp_saved` warning, in place of a stamp that doesn't fit | about 400 |
  | the retrieve action: `result.retrieve` and the 32-character handle (FR-058) | about 200 |
  | the job follow-up action: `jobs.status` or `jobs.result` and a job id of at most 64 characters | about 200 |
  | `truncated` with its counts and payload size, the status, the verdict and the keys | about 250 |
  | `FALLBACK_BYTES`, `pending` | about 14,150 |
  | `CHAIN_RESERVE_BYTES`: five fixed findings of about 400 each | about 2,000 |
  | total, against spec 008's 20,000-byte bound | about 16,150 |

  A `refused` fallback holds `FALLBACK_REASON_BYTES` (1 KiB) in place of the job handle and its follow-up
  action, so it is about 10 KB smaller.
- **The largest handle is built, not assumed**: T025 generates it from the bundled `jobs/job` schema. Each
  string is filled to its `maxLength` with the character whose RFC 8785 form is longest among those its
  pattern accepts. Each timestamp takes the longest form its pattern accepts, and each nullable field takes its
  longer branch. The test checks that the handle validates, then measures it.
- **Until spec 008's B6 lands**, `bounding.py` is an identity and the seam test is marked to wait for it.
- **One seam test** (`test_cut_seam.py`) covers both the ordinary cut and the fallback. For each it checks the
  schema, the measured bytes after every later step has added its finding, the status, the verdict, and a handle
  that `result.retrieve` follows to the rest. It also checks the handle's other outcomes (FR-029):
  `envelope.handle_not_saved` after a cut whose save fails, and `envelope.handle_expired` after a drop at the
  session limits. It checks the order of later findings (FR-028). A later warning comes after the part shown,
  and an outbound validation error comes first. A part that shows no findings keeps guidance that names the
  saved result's first finding.
- **Rationale**: validating before the cut would check an envelope that is never sent, and cutting after
  validation would send an unchecked envelope (analyze C4).

## R18. Containment of reported files

*Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-065. Current work resolves the path under an allowed root and checks by `stat`, before the open, that it is a regular file. The descriptor walk, `O_NOFOLLOW`, the post-open `fstat` and the identity pinning below are not required. The text stays as history.*

- **Decision** (analyze S2; verify 2026-11-28): `containment.py` opens a reported path in three steps:
  1. `os.path.realpath` resolves it, and the result must lie under an allowed root;
  2. starting from a descriptor of the root folder, it opens each part of the resolved path relative to the one
     before, with `os.open(part, O_NOFOLLOW | O_DIRECTORY | O_NONBLOCK, dir_fd=parent)` for folders and
     `O_RDONLY | O_NOFOLLOW | O_NONBLOCK` for the file. A part that has become a link fails the open;
  3. `fstat` on the opened descriptor must show a regular file. Anything else is closed and refused;
  4. only then is `O_NONBLOCK` cleared, with `fcntl(fd, F_SETFL, flags & ~O_NONBLOCK)`, for the body's reads.

  `O_NONBLOCK` makes the open of a FIFO return at once, where a blocking open waits for a writer and never
  reaches the type check (verify 2026-11-28). It has no effect on a regular file's reads, and step 4 clears it
  anyway.

  No link in the path redirects the open, because each part is opened inside the folder before it and no part may be a
  link. A parent swapped for a link after step 1 makes the walk fail, and never redirects it. A parent moved
  out of the root while the walk holds it open is not stopped: the walk pins identity, not ancestry (FR-065). The handle that
  `ToolReport.open_input` returns is that descriptor, so the stamp hashes the file the body reads, never another
  file that took its path. Hashing reads that file and rewinds it, and doesn't snapshot it: a process that writes
  the file in place while the body runs can make the bytes the body reads differ from the digest. The stamp then
  digests what the file held when it was hashed. Under the single-user model, that writer is the user.
  `dir_fd` and `O_NOFOLLOW` are POSIX. Windows runs the core in spec 010's container, so they're available there
  too. The allowed roots are the project folder and the named roots
  `user-config`, `package` and `provider`, whose folders the edge sets in `CallContext`. A file under a named root
  is stamped as `{root, path}` with the path relative to that root, so no absolute or home path enters the stamp.
  `env.doctor`, `env.setup` and `rules.compile` read such files (ledger 009-M2). A failure gives
  `chain.provenance.input_outside_roots`, naming the path as the tool gave it, and no digest.
- **Other outside files**: a file outside every root enters the record as a user-supplied source in `design/`
  (ADR-0023) before a tool reads it.
- **Rationale**: checking the path string alone misses links and a race between check and open (CWE-22, CWE-59,
  CWE-367). A `realpath` check followed by one `open` of the full path still races on the parents. The walk from
  the root's descriptor removes that race.

## R19. Startup integrity

*Superseded in part by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-070. A `contracts-check` test proves each bundled schema has no external `$ref`, and the runtime does not reject one. The registry load checks and the clean-environment smoke test stay. The text below stays as history.*

- **Decision** (analyze S7): the runtime registry refuses to load when `registry.json` fails its contract, a
  bundled schema is missing or lies outside the installed `benchhand_contracts` package, a bundled schema holds a
  non-local `$ref`, a schema's `$id` or version differs from its entry, or a body and an entry don't pair up
  (FR-070). `tests/test_installed_registry.py` builds the wheels, installs them in a clean virtual environment
  and loads the registry there.
- **Rationale**: the drift check protects the source tree, not what a user installs (CWE-345).

## R20. The call-path rule

- **Decision** (analyze C1; amended by bhn-nwazt): an `import-linter` contract in `pyproject.toml` fails when an
  edge module imports `benchhand_core.tools`, directly or through other modules, other than through
  `benchhand_core.middleware`. `just import-lint` runs it, so `just check` does too.
- A contract follows the explicit edges of its graph. Three static checks in `tests/test_call_path_imports.py`
  cover the rest. The first finds an edge module that reaches a tool body through a package initializer or a
  literal dynamic import (`importlib.import_module("x")` or `__import__("x")`) on its import path. The second finds
  a call to `ToolRegistry.load` outside `benchhand_core.middleware`. The third finds a registry that hands out a
  body. Each check has a forced fault.
- `tests/test_import_contracts.py` runs the production contracts over a scratch tree with one bad import each.
  Ruff's `TID251` bans dynamic imports in the command line.
- No exception lists `record migrate`, because it imports no tool body (spec 009, FR-018).
- Each entry surface has a check that calls a synthetic tool through it and finds the audit entry and the stamp.
  That is the chain's entry point in Phase 2. In Phase 3 it is MCP (spec 24), `debug call` and the command line
  (spec 009).
- **Alternatives**: a walker of the import graph in the tests alone, the first design. It needed its own
  self-tests and a definition of a tool-body module. `import-linter` replaces the graph walk, and what it can't
  see stays as the three small checks.

## R21. Tunable limits (ADR-0024)

*Superseded in part by [ADR-0026](../../docs/adr/0026-threat-model.md) and the amendment of [ADR-0024](../../docs/adr/0024-settings-tunable-limits.md). The "project may raise" column is dropped, because precedence is plain. A key that became a fixed constant or was removed is retired and gives `settings.retired_key`. The table below stays as history. `audit.budget_bytes` and `audit.lock_wait_ms` are retired (FR-071).*

- **Decision** (owner, 2026-11-29, Plannotator Inbox `msg_01M8KDKC7846J17BX5HXGJJ69C`): each limit below is a
  named entry in spec 009's limit registry (009 FR-071), a field of the `chain` and `audit` tables in
  `benchhand.toml`. Its default is unchanged. Its ceiling follows ADR-0024's starting rule, 16 times the default
  and 256 for a nesting depth, unless the table gives another value and its reason. A project's file may lower
  each one, and may raise only the ones the table marks (009 FR-074).

  | Name | Default | Ceiling | Project may raise | Source |
  | --- | --- | --- | --- | --- |
  | `chain.max_arguments_bytes` | 1 MiB | 16 MiB | no | FR-069 |
  | `chain.max_arguments_depth` | 64 | 256 | no | FR-069 |
  | `audit.retention_days` | 30 | 480 | yes | FR-047 |
  | `audit.rotate_bytes` | 8 MiB | 128 MiB | no | FR-071 |

- **Not tunable**:
  - `CHAIN_RESERVE_BYTES`, `FALLBACK_BYTES` and `FALLBACK_REASON_BYTES` (R17), which a test computes from the
    chain's fixed messages and the contracts' bounds, and checks against spec 008's bound;
  - spec 004's `JOB_HANDLE_MAX_BYTES`, a wire budget (004 research R21);
  - the 30 s threshold of FR-011, which is ADR-0018's figure under the hosts' 60 s timeouts. A change to it
    goes through that ADR.
- **Before the registry**: a task that builds a limit before spec 009's registry (bead `bhn-5gsb`) keeps its
  default as a constant marked `# STUB(bhn-5gsb)`, and spec 009's swap (bead `bhn-ektj`) moves it. Bead
  `bhn-3muc.1` measures the values.
