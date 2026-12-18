<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data model: Result envelope and guidance

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

This file describes the entities in prose. Their shapes have one source, the TypeSpec files that
[plan.md, Contracts](plan.md#contracts-typespec-under-contracts) lists. Nothing here is a schema, and no shape
may be copied from here into code (ADR-0017). The field names are the planned TypeSpec names.

## Wire entities, which have contracts

### Finding

Source: `contracts/common/finding.tsp`, namespace `Common.Finding`, model `Finding`. On `main` at `bb817137` it is at `1.0.0`.

| Field | Meaning | Rule | FR | Block |
| --- | --- | --- | --- | --- |
| `code` | stable rule name | unchanged | | |
| `severity` | `error`, `warning` or `info` | unchanged; sets the order | FR-008 | |
| `path` | the project file the finding is about | now optional; type `ProjectPath` | FR-043, FR-044 | B1 |
| `argument` | the tool argument the finding is about | optional; `FindingArgument` | FR-043 | B1 |
| `pointer` | JSON Pointer into the document at `path` | unchanged pattern; needs `path` | FR-043 | B1 |
| `line` | 1-based line in the file at `path` | optional integer of at least 1; needs `path` | FR-007, FR-011, FR-035 | B1 |
| `column` | 1-based column on `line` | optional integer of at least 1; needs `line` | FR-047 | B1 |
| `host_path` | a file outside the project, shown as the service read it. Superseded by security cut (owner item 62; bead bhn-9l9). History: "with `~` for the home folder" | optional, non-empty; never with `path` | FR-047 | B1 |
| `message` | text for people, naming subject, value and limit for a measurement | unchanged | FR-010 to FR-012 | |
| `action` | what fixes it | unchanged | | |
| `subject` | a part number, a document id, or the machine or tool a host diagnostic is about | unchanged; required when neither `path` nor `argument` is present | FR-010, FR-011, FR-036, FR-043 | B1 |
| `measured` | the measured value | optional; spec 005's `Common.Quantity.quantity` | FR-012 | B8 |
| `limit` | the limit the value was judged against | optional; the same quantity type | FR-012 | B8 |
| `synthetic` | the finding stands in for saved items that the part doesn't show | optional boolean, only ever `true`; on `envelope.part_unshowable` and spec 011's `chain.result.over_bound` | FR-039, FR-049, FR-053 | B1 |
| `after_cut` | a step of spec 011's chain added the finding after the cut, or after `refresh_guidance()` on the command line | optional boolean, only ever `true`; set by spec 011's chain (its FR-028), never on a saved finding; FR-039's join leaves it out | FR-036, FR-039 | B1 |

**Rules beyond the fields**:

- At most one of `path` and `argument` is present. A finding with neither MUST carry `subject` (lead decision
  010-Q3 / 009-M1 / 002-M6; FR-043). A finding with both fails, and so does one with neither and no `subject`.
- `host_path` never comes with `path`.
- `pointer` and `line` each need `path`, and `column` needs `line`, through `dependentRequired`.
- `measured` and `limit` don't replace the message. A finding that carries them still names both in its
  `message` (FR-012). The schema can't check that, so the builder's convention test does.

**`FindingArgument`** (B1):

| Field | Meaning | Rule |
| --- | --- | --- |
| `pointer` | JSON Pointer (RFC 6901) of the argument in the call's arguments | the pointer pattern; `""` is the whole arguments object |
| `schema_path` | where the failing rule is: the `$id` of the schema that holds it, `#`, and a JSON Pointer | non-empty; the form of `ContractViolation.schema_path` |

**`ProjectPath`** (B1): a scalar that holds the current rules of `Finding.path`: non-empty, `/` separators, no
leading `/` or `\`, and no `..` segment. `Finding.path` and spec 011's `ProvenanceStamp.inputs[].path` reference
it.

### Result envelope

Source: `contracts/envelope/envelope.tsp`, namespace `Envelope.Envelope`, model `Envelope`. On `main` at `bb817137` it is at `0.1.0`,
provisional.

| Field | Meaning | Rule | FR | Block |
| --- | --- | --- | --- | --- |
| `status` | `ok`, `refused`, `pending` or `error` | unchanged conditionals | FR-034 | |
| `verdict` | a check's outcome | adds `not_assessed`; still only on `ok` | FR-004 | B2 |
| `warm` | whether the work ran on a warm path | required boolean | FR-002, FR-003 | B2 |
| `warm_reason` | why the work was not warm, or "no provider ran" | non-empty, at most 200 characters; required when `warm` is false | FR-002, FR-003 | B2 |
| `reason` | why a call was refused | unchanged | | |
| `payload` | the tool's own result | unchanged; each tool's payload contract narrows it | | |
| `findings` | ordered errors, then warnings, then info | the builder sorts them; the schema doesn't check the order | FR-008 | |
| `next_actions` | calls that make sense next, most useful first | `EnvelopeNextAction.tool` references `Tool.Descriptor.ToolName` | FR-046 | B3 |
| `artifacts` | files by absolute path | unchanged | FR-042 | |
| `guidance` | text for the agent | unchanged; the builder's rules below | FR-013, FR-036, FR-041 | |
| `job` | the job handle of a pending result | unchanged | FR-006 | |
| `provenance` | spec 011's stamp | optional; `Tool.Provenance.ProvenanceStamp` | FR-045 | B3 |
| `truncated` | present only on a cut result | optional; `EnvelopeTruncation` | FR-037 to FR-039 | B6 |

**`EnvelopeTruncation`** (B6):

| Field | Meaning | Rule |
| --- | --- | --- |
| `left_out.findings.error`, `.warning`, `.info` | how many findings of each severity the part shown leaves out | integers of at least 0 |
| `left_out.payload_bytes` | the size of the payload left out, in the bound's measure | integer of at least 0 |
| `handle` | the handle of the next part | `RetrieveHandle` |

**`RetrieveHandle`** (B6): a scalar of 32 lowercase hexadecimal characters, 128 random bits from the operating
system's random source. It holds no project path, session id or count (FR-039, security review S1). The store maps
it to the project, the session, the result and the part.

**The guidance rules**, which the builder applies and a test checks:

- Guidance names the first finding with its subject and location, by what the finding names: `path:line` (with
  `:column` when present), `path`, the argument's pointer, the `host_path`, or the subject alone (FR-036).
- With no error finding, guidance says that nothing blocks, and names the first warning if there is one.
- Record values, provider text and parser excerpts appear only as quoted data, one line of at most 200
  characters each, and never become steps or next actions (FR-051).
- `bound()` re-derives the order and this guidance from the findings present when it runs, through the
  builder's `refresh_guidance()`, on every MCP result, cut or not. On the command line, spec 011's chain calls
  `refresh_guidance()` at the same point (FR-036).
- When a next action has `needs_user` true, the guidance gives the chat steps of FR-013.
- A truncated result's guidance says how many findings it shows and how many errors it leaves out (FR-041).

### Payload marks for the cut

A payload contract marks each list that the cut may shorten with `@extension("x-bounded", true)` on the array
property. Every prefix of a marked list must validate against the resolved payload contract (FR-037). After
resolving every `$ref`, a contract test refuses a mark:

- on a property that isn't an array;
- on an array with `minItems`, `contains` or `minContains`;
- on an array inside `if`, `then`, `else`, `dependentSchemas`, `oneOf`, `anyOf` or `not`.

For each marked list in the shipped payload contracts, the test also validates every prefix of a fixture.
Unmarked payload fields are never shortened (research R11).

### Retrieve request and retrieved part

Source: `contracts/envelope/retrieve.tsp`, namespace `Envelope.Retrieve`, new at `0.1.0`, provisional (B6).

`RetrieveRequest`, the input model of `result.retrieve`:

| Field | Meaning | Rule |
| --- | --- | --- |
| `handle` | the handle from a truncated result | `Envelope.Envelope.RetrieveHandle`; closed object |

`RetrievedPart`, the payload model of `result.retrieve`:

| Field | Meaning | Rule |
| --- | --- | --- |
| `tool` | the tool whose result this is a part of | `Tool.Descriptor.ToolName` |
| `whole_status` | the whole result's status | `Envelope.Envelope.EnvelopeStatus` |
| `whole_verdict` | the whole result's verdict, when it has one | the envelope's verdict values |
| `part` | the part number; the part shown is 1 | integer of at least 2 |
| `payload` | the next slice of the original payload | optional; valid against the original tool's payload contract (tested, SC-013) |
| `lossy` | the part holds a stand-in for an item it can't show | optional boolean, only ever `true` (FR-049) |
| `guidance` | the saved whole's guidance, or its next piece | optional; only in the leading parts after a fallback (FR-053, FR-054) |
| `reason` | the saved whole's reason at its full length, or its next piece | optional; only in the leading parts after a fallback of a `refused` result |
| `next_actions` | the next slice of the saved whole's next actions | optional; only in the leading parts after a fallback; `Envelope.Envelope.EnvelopeNextAction` items |
| `artifacts` | the next slice of the saved whole's artifacts | optional; only in the leading parts after a fallback; the envelope's artifact items |
| `stamp` | the saved whole's provenance stamp, whole | optional; only in a leading part after a fallback; `Tool.Provenance.ProvenanceStamp`. The retrieve envelope's own `provenance` stamps the retrieve call, not the whole. A stamp too large for an empty part is absent, and an `envelope.part_unshowable` stand-in with the pointer `/stamp` takes its place (FR-049, FR-054) |
| `metadata_continues` | more of the saved metadata follows in the next part | optional boolean, only ever `true` (FR-054) |

**Joining** (FR-039): retrieval is exact for every saved item a part shows. The whole result's findings are the
findings shown followed by each part's `findings`, leaving out every finding with `synthetic: true` or
`after_cut: true`. Each
marked list is the slice shown followed by the slices in each part's `payload`. Each unmarked payload field is
taken from the first envelope that holds it. After a fallback, the whole's guidance and reason are the leading
parts' pieces of those names concatenated in order, its next actions and artifacts are their slices joined in
order, and its stamp is the `stamp` field (FR-054). The whole result's status and verdict are
`whole_status` and `whole_verdict`, never the retrieve envelope's own `ok`. The retrieve envelope's own next
actions are not part of the whole. When a part has `lossy: true`, the join equals the whole less the items its
stand-ins name, and the command line prints those items whole. Findings that spec 011's steps add after the
cut carry `after_cut: true` and are not in the saved result (spec 011 FR-028).

### Guide request and guide payload (lead 001-Q2 / 008-Q1)

Source: `contracts/flow/guide.tsp`, namespace `Flow.Guide`, new at `0.1.0`, provisional (B5).

`GuideRequest`, the input model of `flow.guide`:

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `role` | an agent profile, such as `cad-part-designer` | optional, non-empty; the service refuses a role that the flow doesn't name | FR-015 |
| `unit` | one item of the record, such as a part number or a concept variant | optional, non-empty; the service refuses a unit that the record doesn't hold | FR-016 |

The request is a closed object. It holds no pattern for `role`, because the flow's role names are data in
`flow.yaml`. A copy of the `FlowGuides` key pattern would be a second source.

`GuidePayload`:

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `stage` | the current stage | `Records.Common.stage`; absent with no open project | FR-014, FR-020 |
| `goal` | the stage's goal | non-empty; the first paragraph of the lead fragment | FR-014 |
| `role` | the role asked for, or `lead` | non-empty | FR-015 |
| `fragment` | the fragment rendered, which shows when the lead's fragment stood in | `Flow.Flow.FlowGuideFragment` | FR-015 |
| `unit` | the unit asked for | optional | FR-016 |
| `steps` | the fragment's Markdown | non-empty | FR-014 |
| `tools` | the tools relevant now, each with its note | list of `GuideTool` | FR-014, FR-018, FR-032 |
| `open_gates` | the open gates and what each needs | spec 001's `GateState`, by reference, read through its gate-state reader | FR-014, FR-017 |

Lead decision (bhn-c1dt): `GuidePayload` is a `oneOf` of two closed objects. `GuideProjectPayload`, with a
project open, holds every field in the table. `GuideNoProjectPayload`, with no open project (FR-020), holds
`goal`, `role`, `fragment` (such as `guides/open-project.md`), `steps` and `tools`, and no `stage`, `unit` or
`open_gates`. A payload with no stage is valid only as the no-project object.

`GuideTool`: `tool`, a `Tool.Descriptor.ToolName`, and `note`, the non-empty note from `guides/tools.md`.

The payload holds no next action. The guide's next action is the first entry of the envelope's `next_actions`
(research R15).

### The two tool descriptors

Each is a TypeSpec `const` typed by `Tool.Descriptor.ToolDescriptor`. It sits in the file of its tool's input model,
which points at it with `@extension("x-tool", …)` and at its payload model with `@extension("x-tool-payload", …)`
(spec 011 research R2).

| Field | `flow.guide` (const `flowGuideTool`) | `result.retrieve` (const `resultRetrieveTool`) |
| --- | --- | --- |
| File | `contracts/flow/guide.tsp` | `contracts/envelope/retrieve.tsp` |
| `name` | `flow.guide` | `result.retrieve` |
| `title` | Guide for the current stage | Fetch the rest of a cut result |
| `description` | Returns the guidance of a stage, which is the project's current one unless a stage is asked for. For the current stage it gives the stage and its goal, the steps for a role, the tools relevant now, the open gates with what each needs, and the next action. For another stage, or with no project open, it gives reference guidance, marked reference: the stage's goal, the steps for a role and the tools its guide lists, with no open gates and no next action. A role must be an agent profile that the flow names, and a unit an item of the record. Without an open project and with no stage, returns the steps to open or start one. | Returns the next part of a result that was cut short, in the result's order, for the handle that the result carried. The handle is valid until the server session ends. |
| `access` | `read` | `read` |
| `stage_gate_class` | `none` | `none` |
| Input contract | `Flow.Guide.GuideRequest` | `Envelope.Retrieve.RetrieveRequest` |
| Payload contract | `Flow.Guide.GuidePayload` | `Envelope.Retrieve.RetrievedPart` |
| `execution_mode` | `sync` | `sync` |
| `idempotency_key` | none | none |
| `phase` | 3 | 3 |
| `flag` | none | none |
| `annotations` | read-only, not destructive, idempotent, closed world | read-only, not destructive, idempotent, closed world |
| Values from | spec 001 FR-052, with the description changed (mismatch M1) | spec 011 FR-058, with the title, description and annotations added here |

## Finding and refusal codes this spec adds

| Code | Severity | When | FR |
| --- | --- | --- | --- |
| `record.unreadable` (existing) | error | a YAML or CSV file that doesn't parse, now with `line` | FR-035 |
| `envelope.items_left_out` | warning | a result left out items it was asked to cover; the finding names them and why | FR-005 |
| `envelope.part_unshowable` | error; a finding below error keeps its own severity. A payload item, a next action, an artifact and the stamp (`/stamp`) are always errors | an item that can't fit in an empty retrieved part. `subject` is the item's JSON Pointer into the saved whole (`/findings/<index>`, `/payload/<pointer>/<index>`, `/payload/<field>`, `/next_actions/<index>`, `/artifacts/<index>`, `/stamp`), and the message gives its RFC 8785 size. For `/stamp`, the message also gives the saved stamp's sha256, because a rerun on the command line prints its own stamp. It carries `synthetic: true`, and its part sets `lossy` | FR-049 |
| `envelope.handle_expired` | error, on a `refused` result | a handle from an ended session or from another session of the same project, or one whose result or marker was dropped at the session limits | FR-040, FR-048 |
| `envelope.handle_unknown` | error, on a `refused` result | a handle that names no saved result, or whose saved row names another project; the same reason and next action in both cases, with no tool name | FR-040 |
| `envelope.handle_not_saved` | error, on a `refused` result | a handle of a result over the one-result limit, or whose save failed, while its marker is kept | FR-048 |
| `guide.unit_ambiguous` | error, on a `refused` result | a unit that names two items of the record | FR-016 |
| `guide.fragment_invalid` | error, on an `error` result | a fragment or tool-notes path outside the guide folder, or a heading the file lacks | FR-050 |
| `guide.role_unknown` | error, on a `refused` result | a role that the flow doesn't name | FR-015 |
| `guide.unit_unknown` | error, on a `refused` result | a unit that the record doesn't hold | FR-016 |
| `guide.unit_nothing_open` | info, on an `ok` result | no open gate or next action concerns the unit's item; `subject` is the unit | FR-016 |

Each refusal also carries its `reason` and the next action that its FR names. When the parts the cut keeps whole
don't fit, or an `error` result's first finding doesn't fit beside them, spec 011's chain sends its fallback with
its own `chain.result.over_bound` finding (its FR-063; FR-053 here). This spec adds no code for that case.

## In-process entities, which are not wire shapes

These are Python types in `benchhand_core.envelope` and `benchhand_core.guide`. They cross no process boundary,
so ADR-0017 doesn't apply to them. What reaches the wire goes through a contract above.

| Entity | Holds | Notes |
| --- | --- | --- |
| `ProviderUse` | a provider's name and whether it started cold for this call | the builder's input for `warm`; filled from spec 010's host report |
| `EnvelopeBuilder` / `build()` / `refresh_guidance()` | status, findings, payload, artifacts, next actions, job, provider uses | makes every tool's envelope; applies the order, verdict, warm and guidance rules; doesn't cut. `refresh_guidance()` re-derives the order and the guidance from the findings present; `bound()` calls it on `mcp`, and spec 011's chain on `cli` (FR-036) |
| `bound(envelope, context, budget)` | the whole envelope, spec 011's call context and the budget the chain passes | the one cut. Spec 011's chain calls it after the outbound provenance step, on the `mcp` surface only (lead 008-Q2, owner 008-Q3, spec 011 FR-063). It cuts when the envelope is over `budget`, not over the bound. It says when the result doesn't fit, so the chain sends its fallback (FR-053) |
| `ResultStore` | the session's saved whole results, by handle, each with its project and session, and a marker for each handle whose result wasn't kept | in memory for the server session. Limits: `STORE_RESULT_MAX_BYTES` (16 MiB), `STORE_SESSION_MAX_BYTES` (64 MiB) and `STORE_SESSION_MAX_RESULTS` (256), oldest dropped first. A save is whole or nothing. A marker holds only the handle, project and session, and counts toward both session limits at a fixed size (FR-048, research R12) |
| `result_handles` row | project id, session token, handle, tool, allowed arguments or none, time written | in `.benchhand/state.sqlite` when a project is open. Disposable. Rows older than 14 days, or past the newest 1,000, are removed at each write, and a lookup treats such a row as no row. Used only for the re-run call of FR-040. |
| `GuideService` | the flow, the guide content, spec 001's engine, the record service | builds the guide payload and its next actions |
| Guide fragment | a Markdown file under `guides/`, or the section under one of its headings | resolved from `FlowGuides`; the anchor is the heading's slug |
| Tool notes | `guides/tools.md`, one heading per tool name | the note of FR-032 |
| Bootstrap text | `instructions.md` and `SKILL.md` in `benchhand_core.guide` | one message, checked by one test |

## The life of one result

```text
tool body ─ build(): order findings, verdict, warm, guidance ─ whole envelope
   │
   ▼
spec 011's outbound provenance step adds the stamp
   │
   ▼
bound(envelope, context, budget): refresh_guidance(): re-derive the order and the guidance
   │   (on cli the chain calls refresh_guidance() here instead, and nothing is cut)
   ▼
size > budget? (budget = RESULT_BOUND_BYTES less spec 011's reserve)
   ├─ no ─────────────────────────────────────────────────────────────────┐
   └─ yes ─ save the whole in ResultStore (and a result_handles row);     │
              a failed or oversized save keeps a marker only (FR-048)     │
            ─ keep status, verdict, warm, reason, guidance, next actions, │
              job, artifacts, provenance                                  │
            ├─ kept parts over the budget, or an error result whose       │
            │  first finding doesn't fit ─ spec 011's fallback (FR-053) ──┤
            └─ otherwise                                                  │
               ─ keep the longest prefix of findings, then of each        │
                 x-bounded payload list                                   │
               ─ add truncated: left_out and handle                       │
               ─ add the result.retrieve call to next_actions             │
            ──────────────────────────────────────────────────────────────┤
                                                                          ▼
          spec 011's outbound audit, policy and validation steps, then the commit;
          the final wire size is at most RESULT_BOUND_BYTES
```

A `result.retrieve` call reads the saved whole for the call's project and session, and returns the next part by
the same rules. Each part advances by at least one item, or is the last (FR-049). It writes nothing.
