<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data model: Tool contract and middleware

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

This file describes the entities in prose. Their shapes have one source, the TypeSpec files that
[plan.md, Contracts](plan.md#contracts-typespec-under-contracts) lists. Nothing here is a schema, and no shape
may be copied from here into code (ADR-0017). Field names below are the planned TypeSpec names.

## Wire entities, which have contracts

### Tool descriptor

Source: `contracts/tool/descriptor.tsp`, namespace `Tool.Descriptor`, model `ToolDescriptor`.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `name` | the tool's name | unique; the `ToolName` pattern, which a next action also uses | FR-004 |
| `title` | short human title | non-empty | FR-002 |
| `description` | what the tool does and its preconditions | non-empty; never says when to use it (a review rule, not a schema rule) | FR-005 |
| `access` | `read`, `write` or `admin` | `admin` is never registered as an MCP tool | FR-006, FR-007 |
| `stage_gate_class` | `none`, `seal`, `freeze` or `release` | a `read` tool is `none` | FR-008 |
| `execution_mode` | `sync`, `sync-or-job` or `job` | `job` always returns `pending` | FR-011 |
| `idempotency_key` | the input field that carries the key | optional; the field must exist in the input contract | FR-012 |
| `phase` | the design-plan phase that delivers the tool | an integer from 0 to 7 | FR-013 |
| `flag` | the feature flag that gates the tool | optional; must name a flag in `flags.yaml` | FR-013 |
| `annotations` | declared `read_only`, `destructive`, `idempotent` and `open_world` hints | must agree with `access` (below) | FR-014 |

Two more parts sit on the tool's input model, not in the const (research R2):

- **Input contract**: the input model itself, which carries `@extension("x-tool", …)`. It validates the whole
  arguments object (FR-009). A tool without arguments uses `Tool.Descriptor.NoArguments`, a closed empty
  object.
- **Payload contract**: `@extension("x-tool-payload", <model>)`, which narrows the envelope's `payload`
  (FR-010). A tool with no payload of its own names `Tool.Descriptor.NoPayload`.

**Checks, beyond what the schema can say.** The descriptor check runs in the generator and again when the registry
loads:

| Check | Fails when | FR |
| --- | --- | --- |
| Name | two descriptors share a name, or an admin name equals an MCP tool's | FR-004 |
| Read hints | a `read` tool isn't read-only, is destructive, or isn't idempotent | FR-014 |
| Write hints | a `write` tool is read-only | FR-014 |
| Read class | a `read` tool has a class other than `none` | FR-008 |
| Key field | `idempotency_key` names a field that the input contract lacks | FR-012 |
| Flag | `flag` isn't defined in `flags.yaml` | FR-013 |
| Payload | a tool names no payload contract | FR-010 |

The open-world hint can't be checked mechanically. Review checks it: it is true only when the tool reaches beyond
the project and the local machine.

### Tool registry

Source: `contracts/tool/registry.tsp`, namespace `Tool.Registry`, model `ToolRegistry`. It is generated, never
written by hand (research R3).

| Field | Meaning |
| --- | --- |
| `tools` | one `ToolRegistryEntry` per descriptor, sorted by name |
| `ToolRegistryEntry.descriptor` | the `ToolDescriptor` value |
| `ToolRegistryEntry.input` | the published `$id` of the input contract, with its `x-version` |
| `ToolRegistryEntry.payload` | the published `$id` of the payload contract, with its `x-version` |
| `ToolRegistryEntry.input_schema`, `output_schema` | the paths of the bundled schemas generated for the host |

The registry is how `just capabilities` sees the built tools (FR-015), and how spec 24 registers them (FR-001).

### Provenance stamp

Source: `contracts/tool/provenance.tsp`, namespace `Tool.Provenance`, model `ProvenanceStamp`. Spec 008 places
it in the envelope as an optional `provenance` part (FR-052). It is optional because a failed provenance step
gives a warning instead of a stamp (FR-048).

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `tool` | the tool's name | `ToolName`; absent for an unknown tool name | FR-049 |
| `unknown_tool` | `true` for an unknown tool name, with no name and no hash. Replaces `tool_sha256` (superseded by ADR-0026; see FR-066) | `true` only when `tool` is absent; exactly one of `tool` and `unknown_tool` | FR-043, FR-049 |
| `benchhand_version` | the running benchhand version | non-empty | FR-049 |
| `contracts.input`, `contracts.payload` | each contract's `$id` and `x-version` | as in the registry | FR-049 |
| `arguments_sha256` | sha256 of the validated arguments in RFC 8785 canonical JSON, less the idempotency key field | `Provider.Protocol.Sha256`; absent when validation refused | FR-049 |
| `inputs` | `{root?, path, sha256}` for each input file the tool reported | Sorted by root and path. Without `root`, `path` is project-relative. With `root` (`user-config`, `package` or `provider`), `path` is relative to that root. Each passed the containment check. | FR-049, FR-051, FR-065 |
| `state_rows` | `{table, key, sha256}` for each state-database row the tool reported it relied on, which is no file | sorted by table, then by the RFC 8785 canonical JSON of `key`; `table` is `staged_results`; `key` is the row's primary key by column name, each value as text; `sha256` is of the RFC 8785 canonical JSON of the columns read, key included; absent when the tool reported none | FR-049, FR-051 |
| `providers` | `{name, version, code_sha256?, runtime?}` for each provider used, policy providers included | sorted by name; the digest only when the provider reports one; `runtime` is `common/runtime`'s `RuntimeReport`, only when the provider's process sent one (spec 015, FR-033); fields from the host's report only | FR-049, FR-066 |
| `cached` | whether the result came from the cache | always `false` until the fact cache lands; a hit's stamp is the stored miss's stamp with `cached` true, so it's the only field they differ in | FR-049, FR-050, FR-053 |

**Determinism**: no time and no call id. The same arguments, input bytes, provider code and runtime report give
the same stamp, and a different runtime version or addon commit gives a different one (FR-050; spec 015,
FR-053).

**Shared path rule**: `inputs[].path` uses the same project-relative path rule as `Finding.path`. The rule is
lifted into one named scalar in `contracts/common/finding.tsp`, which changes no accepted instance (a patch),
and both fields reference it. That file is spec 008's, so the change lands as one reviewed contract change with
spec 008. Until it lands, `tool/provenance` copies the rule, and a temporary contract test holds the two patterns
equal. The swap removes both.

### Audit entry

Source: `contracts/tool/audit.tsp`, namespace `Tool.Audit`, model `AuditEntry`. One entry is one JSON line in
`.benchhand/logs/audit/<YYYY-MM-DD>.jsonl`, or in `logs/audit/` under the user state directory for a call with no
project (research R9).

Each audit file's name starts with its UTC day. The day's first file is `<YYYY-MM-DD>.jsonl`. Each rotation by size
starts `<YYYY-MM-DD>.<n>.jsonl`, where n is 1, 2 and so on. Under the audit's write lock, a writer picks n as the
highest n of that day plus 1. Pruning by age removes the oldest file first (superseded by ADR-0026; see FR-071: there is no byte budget), ordered by the
parsed date and then n as a number, never by the file name's text (FR-047, FR-071).

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `time` | when the call ended | `Jobs.Job.Timestamp` | FR-043 |
| `call_id` | the call's id | non-empty | FR-043 |
| `tool` | the tool's name | `ToolName`; absent for an unknown tool name | FR-043, FR-064 |
| `unknown_tool` | `true` for an unknown tool name, with no name and no hash. Replaces `tool_sha256` (superseded by ADR-0026; see FR-066) | only for an unknown tool name; exactly one of `tool` and `unknown_tool` | FR-043, FR-066 |
| `access`, `stage_gate_class` | copied from the descriptor | the descriptor's unions; absent on a dispatch refusal | FR-043 |
| `arguments_sha256` | as in the stamp | `Provider.Protocol.Sha256`; absent when dispatch or validation refused | FR-043 |
| `status` | the envelope status | `Envelope.Envelope.EnvelopeStatus` | FR-043 |
| `reason_code` | a refusal's first finding code | finding code pattern; only on `refused`; never free text | FR-043, FR-066 |
| `finding_codes` | each finding's code, in order | finding code pattern | FR-043 |
| `duration_ms` | wall time of the call | non-negative | FR-043 |
| `job_id` | the job of a pending start, or of the job whose result was finalised | `Jobs.Job.JobId`; only on the `pending` start's entry and on the entry `ResultFinaliser.finalise` writes | FR-043, FR-062 |
| `provenance` | the stamp | absent only when the provenance step failed | FR-043, FR-048 |

**What an entry never holds**: argument values, file contents, secrets, free text, or a home-directory path
outside the project (FR-044, FR-066). The schema can't express "no argument values", so the entry is built from
an allowlist of the fields above. Superseded by ADR-0026; see FR-066: the seeded-secret test is not built.

**How it is written** (FR-068, FR-071): one line of the generated model's JSON, control characters escaped, with default
folder and file modes (superseded by ADR-0026: no 0700 or 0600). The audit is best effort and isn't tamper-evident.

`AuditSettings` (same file): `retention_days`, an integer of at least 1, defaulting to 30; and `rotate_bytes`, defaulting to 8 MiB (ceiling 128 MiB). `budget_bytes` and `lock_wait_ms` are retired (superseded by ADR-0026; see FR-071). Spec 009 composes it
into `benchhand.toml` (FR-047, FR-071, research R16).

### Field allowlists

Each output copies only these fields (FR-066). A field that isn't listed isn't written.

| Output | Fields | Never |
| --- | --- | --- |
| Audit entry | the fields of the table above | argument values, messages, reasons, paths outside the project |
| Provenance stamp | the fields of its table, provider fields from the host's report | argument values, provider text |
| Telemetry | `tool` (left out for an unknown tool name), `access`, `stage_gate_class`, `status`, finding codes, `duration_ms`, `cached` | paths, digests, argument values, messages, an unknown tool name |

### Changes to contracts other specs own

| Contract | Change | Owner | Needed for |
| --- | --- | --- | --- |
| `common/finding` | a way to name a tool argument without a project file, plus the schema path of the rule | spec 008 | FR-035, FR-038 |
| `common/finding` | the named project-relative path scalar (above) | spec 008 | FR-049 |
| `common/finding` | optional `after_cut`, only ever `true`, on a finding added after the cut (plan, A9) | spec 008 | FR-028 |
| `envelope/envelope` | optional `provenance: Tool.Provenance.ProvenanceStamp` | spec 008 | FR-048, FR-052 |
| `envelope/envelope` | `EnvelopeNextAction.tool` references `Tool.Descriptor.ToolName` | spec 008 | FR-004 |
| `provider/protocol` | the code digest in `InitializeResult` | spec 010 (FR-029) | FR-049, Phase 4 |

## In-process entities, which are not wire shapes

These are Python types in `benchhand_core.middleware`. They cross no process boundary and are not written to
disk, so ADR-0017 doesn't apply. Whatever of them reaches the wire goes through a contract above.

| Entity | Holds | Notes |
| --- | --- | --- |
| `CallContext` | project root or none, the named roots' folders (`user-config`, `package`, `provider`), session id, call id, benchhand version, surface (`mcp`, `debug`, `cli`) | built by trusted edge code, never from a client value; dispatch reads the surface, and only `cli` reaches an admin descriptor; FR-024, FR-064, FR-065 |
| `CallState` | the descriptor, the context, the `ToolReport`, the envelope and the findings steps added; `arguments`, the validated plain JSON value, set only when validation passed and never changed after; `refusal`, the codes and pointers of a refused validation, with no values. It holds no raw arguments: the chain hands the raw value to the validation step alone, through `check(raw, call)`. The descriptor is none only on a `chain.dispatch.unknown_tool` refusal, and then `unknown_tool_digest` holds the sha256 of the UTF-8 name the caller sent. The chain keeps the raw name out of the call's state, which `test_an_unknown_name_reaches_the_steps_only_as_its_digest` checks. | the one argument of every other step method; FR-024, FR-043, FR-066, FR-067, research R4, R6 |
| `ToolReport` | reported input files with their digests, and reported providers | the body opens each input through `open_input(path)`, which runs the containment walk and hashes the bytes read; read by provenance; FR-051, FR-065 |
| `Step` | `inbound(call) -> Envelope or None`, `outbound(call) -> None`, `commit(call) -> None` | a Protocol; `commit` runs after the outbound pass; FR-021, FR-026, research R6 |
| `ChainSlots` | `stage_check`, `cache` and `telemetry` | the only configurable part; FR-030 |
| `StageCheck` | `check(context, stage_gate_class) -> StageDecision` | spec 001 supplies the real one; research R8 |
| `ResultFinaliser` | spec 004's protocol, `finalise(finished: FinishedJob) -> bytes`; the chain's implementation holds the starting call's `CallContext`, descriptor, arguments digest and `ToolReport` | built per job start by `CallState.job_finaliser()` and passed by the body in spec 004's `JobStart`; returns RFC 8785 bytes; a second call returns the same bytes and runs nothing; FR-062, research R11 |
| `ToolRegistry` (runtime) | the descriptors from `registry.json`, each bound to its body | `tools()` holds every tool whose flag is on, admin included, and the chain is built over it, so dispatch's surface check refuses admin on `mcp` and `debug`. `view(surface)` lists tools for a surface: `mcp` and `debug` leave out admin descriptors, `cli` includes them (ledger 009-M7). The registry refuses a body without a descriptor and an inconsistent registry or schema at load; FR-001, FR-007, FR-064, FR-070 |

## State of one call

```text
received ─ dispatch ─┬─ refused: unknown tool, admin on mcp or debug, over budget (error) ─────────┐
                     └─ validation ─┬─ refused (error) ─────────────────────────────────────────┤
                                    └─ policy ─┬─ refused (refused or error) ───────────────────┤
                                               └─ audit ─ provenance ─ cache ─┬─ hit (Phase 4) ─┤
                                                                              └─ tool body ─────┤
                                                                                                ▼
   outbound, in reverse order: telemetry ─ cache ─ provenance ─ cut (MCP) or refresh_guidance() (cli) ─ audit ─ policy ─ validation
                                                                                                ▼
                                     commit: the audit writes its line; the cache stores an ok miss; telemetry sees the final envelope
                                                                                                ▼
                                                                                  envelope returned

job ends ─ ResultFinaliser.finalise, once per job ─ outbound steps and commit with the starting tool's descriptor
```

- Dispatch acts before validation, in this order: it looks up the tool, checks the surface, then parses the raw
  argument bytes against the argument budget (FR-064, FR-067, FR-069). The name and the surface don't depend on
  the arguments, so arguments that fail to parse never hide `chain.dispatch.unknown_tool` or
  `chain.dispatch.admin_refused`. Its refusal still gets an audit entry and a stamp.
- A refusal on the way in skips the later inbound steps and the body. Audit, provenance and telemetry still act on
  the way out (FR-021). After a validation refusal they see only the refusal data, never the raw arguments
  (FR-024).
- The inbound audit and provenance steps only start their records.
- The cut runs after provenance and before validation's outbound check, with room for the commit's warning
  (FR-063). It is an identity until spec 008's B6. On `cli`, spec 008's `refresh_guidance()` runs at the same
  point, and nothing is cut.
- A finding added after the cut or the refresh is appended after the part shown, and outbound validation's
  error goes first (FR-028). It carries `after_cut: true`, which no saved finding carries, and it isn't in the
  saved result. The refresh runs on `cli` only. `debug` gets neither the cut nor the refresh.
- On the way out, validation checks the envelope last, so no step can add an invalid part (FR-037).
- The commit phase runs after validation, so the audit entry carries the final status and the cache stores the final stamped envelope (research R6).
- A `pending` result returns through the same outbound pass. The job's final envelope passes the outbound steps
  and commit once, through `ResultFinaliser`, when the job ends (FR-062, research R11).
