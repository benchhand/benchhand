<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: Result envelope and guidance

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

Each entry says what this plan decides, why, and which alternatives it weighed. The Technical Context of the plan has no open
"needs clarification" item. Five entries depend on a question to the owner, and each names it.

## R1. Where the code and the guide content live

- **Decision**:
  - The envelope builder, the finding order, the verdict rule, the warm report, the finding conventions, the cut
    and the result store go in a new module `benchhand_core.envelope`.
  - The guide service and the bootstrap text go in a new module `benchhand_core.guide`.
  - The guide content is Markdown under `guides/`, beside the shipped `flow.yaml`, because a
    `FlowGuideFragment` is a path relative to `flow.yaml` (`contracts/flow/flow.tsp:73`). Spec 001's plan places
    the shipped flow. The design plan names the folder `flow/guides/` (design plan §2 and §9).
- **Rationale**: the design plan puts the guide service in `benchhand-core` (§1, §2). Spec 011 puts its chain in
  the same package (its research R1). The builder has no dependency outside core and `benchhand-contracts`.
- **Alternatives**: a new `benchhand-guide` package. It was rejected because the guide service doesn't need its
  own release or its own dependencies.

## R2. Contract versions before the first release

- **Decision**: every block that changes a contract raises its `x-version` and adds a migration note to
  `docs/contract/versioning.md` (FR-001).
  - `common/finding` is at `1.0.0`. B1 takes it to `1.1.0`, and B8 to `1.2.0`. Both changes widen the schema.
  - `envelope/envelope` is provisional at `0.1.0`. A breaking change before `1.0.0` raises the minor version,
    as Semantic Versioning item 4 allows. B2 takes it to `0.2.0`, B3 to `0.3.0` and B6 to `0.4.0`. It stays
    at 0.x while benchhand is pre-release (ADR-0026, cut 13). *Superseded: the earlier plan moved it to `1.0.0` when
    spec 24 registered the first tools in Phase 3, as `docs/contract/versioning.md` says.*
  - The two new contracts, `flow/guide` and `envelope/retrieve`, start provisional at `0.1.0`.
- **Rationale**: the versioning doc lets a narrowing keep its version before the first release, but this spec
  asks for a bump on every change. A bump per block lets a reader of the version tell which parts exist.
- **The breaking-change check**: no release tag is reachable, so the check skips. The `common/finding` changes
  add a `oneOf` and a `dependentRequired`. The check would report them as `constraint-added` and
  `required-added`. The versioning doc then argues the widening, as it did for `record/part` `1.2.0`: every
  `1.0.0` finding has a `path` and no `argument`, so it matches exactly one branch and meets the new rule.
- **Alternatives**: keep every version until `1.0.0`. That was rejected because of FR-001.

## R3. The finding about a tool argument

- **Decision**:
  - `Finding.path` leaves `required`. A new optional `argument` holds `pointer`, the JSON Pointer of the
    argument in the call's arguments, and `schema_path`, the keyword location of the failing rule.
  - A `oneOf` asks for exactly one of `path` and `argument`, so a finding with both or with neither fails
    (spec Edge Cases).
  - The existing `pointer` and the new `line` point into the file at `path`. A `dependentRequired` ties both to
    `path`.
  - `schema_path` has the form that the runtime validator already gives: the `$id` of the schema that holds the
    keyword, a `#` and a JSON Pointer (`packages/benchhand-contracts/src/benchhand_contracts/validation.py:41`).
- **Rationale**: spec 011's validation step (its FR-035) needs a finding with the argument's pointer and the
  rule's schema path, and no project file. One nested object keeps the two fields together.
- **Alternatives**:
  - two flat fields, `argument_pointer` and `schema_path`. That needs a second joint rule;
  - reusing `pointer` for the argument when `path` is absent. One field would then have two meanings.

## R4. The project path scalar

- **Decision**: the rules of `Finding.path` move into `scalar ProjectPath` in `contracts/common/finding.tsp`: a
  minimum length of 1, the pattern, and the `not` of a `..` segment. `Finding.path` references it. Spec 011's
  stamp references the same scalar for its `inputs[].path`.
- **Rationale**: FR-044. The published schema changes from inline rules to a `$ref`, which the check reports as
  `ref-changed`. No accepted instance changes, which the versioning note argues.
- **Alternatives**: none. A copy of the pattern in the stamp breaks ADR-0017.

## R5. The finding order and the first actionable finding

- **Decision**:
  - `benchhand_core.envelope.order_findings(findings)` is a stable sort by severity, in the order error,
    warning, info. It keeps the producer's order within a severity.
  - The builder calls it on every result. Spec 011's chain calls it when a step adds findings, in place of its
    own stable sort (its research R7).
  - The first finding after the sort is the first actionable one. The builder's guidance names its subject and
    its location:
    - `path:line`, or `path` alone when there is no line;
    - the argument's pointer for a finding about a tool argument.
  - The order function and `Finding.line` land in Phase 2, in blocks B1 and B2. The spec's Assumptions put
    them in Phase 3, which question Q4 raises.
- **Rationale**: spec 001 FR-041 and FR-042 report the engine's findings with `path:line` in Phase 2, and spec
  011's B3 calls the order function in Phase 2. The order is one line of code, and bead `bhn-9l9`'s order test
  already overlaps `bhn-4vc`.
- **Oracle**: `reference/skills/cad-record/tests/test_emit.py:149`, where errors block and warnings never do,
  and `test_emit.py:154`, where a finding is described by its identity, subject and message.
- **Alternatives**: a sort with a key per producer. It was rejected because FR-008 keeps the producer's order.

## R6. The verdict rule

- **Decision**: `weakest(verdicts)` returns the weakest verdict in the order fail, unknown, not_assessed, pass.
  - An empty input gives `not_assessed`, because nothing was assessed.
  - A result that carries a finding about left-out items (FR-005) is held at `not_assessed` or weaker.
  - Spec 001's gate aggregation (its FR-021) calls the same function. Mismatch M2 covers it.
- **Rationale**: RULE-34, IR-078 and constitution V. One function gives one order.
- **Oracle**:
  - `reference/skills/cad-model/tests/test_cad_model.py:1681`: an abstaining or unexamined row is unknown, never
    pass;
  - `test_cad_model.py:1746`: a failing part outweighs an unknown one;
  - `test_cad_model.py:1133`: a changed-only check leaves the occurrences it skipped unknown.
- **Alternatives**: the prototype falls back to `ok` when a result has no verdict (`test_emit.py:179`). It was
  rejected because a check with nothing assessed must not read as a pass.

## R7. The warm report

- **Decision**:
  - The envelope gets a required `warm: boolean` and an optional `warm_reason`. A conditional requires
    `warm_reason` when `warm` is false.
  - The builder takes the providers that the call used, each with whether it started cold:
    - no provider gives `warm: true` and the reason "no provider ran";
    - any cold provider gives `warm: false`, with a reason that names each cold provider;
    - only warm providers give `warm: true` and no reason.
  - Until the fast edit loop (item 30, bead `bhn-6t0`) defines what warm means for a resident kernel, a
    provider that spec 010's host started for this call counts as cold. Mismatch M10 covers it.
- **Rationale**: FR-002 and FR-003. A flat boolean at the top level is what the agent reads first.
- **Alternatives**: an object `warm: {value, reason}`. It was rejected because the spec puts the boolean at the
  top level.

## R8. Malformed input and the YAML finding

- **Decision**:
  - The YAML reader in `benchhand_core.record.formats` keeps the line and the offending text when it raises
    `FormatError`. PyYAML gives both in the error's problem mark.
  - `RecordReadError` passes them on.
  - `benchhand_core.envelope.conventions.read_error_finding` turns that error into a finding with the file's
    project path, a 1-based `line` and a message that quotes the offending value when it is a scalar. Its code is
    `record.unreadable`, the existing code (`packages/benchhand-core/src/benchhand_core/record/errors.py:45`).
  - A result that holds such a finding has status `error`.
  - The quoted value is one line, cut to the quote bound of 005 FR-082, and only a rejected scalar is quoted:
    never a whole object or array (FR-035). Neither the value nor PyYAML's raw message is logged (spec 001
    FR-064, which routes its read errors here).
  - Superseded by ADR-0026; see FR-035 (the sentence below is kept as history): the quoted value is one line of
    at most 200 characters. A value whose key or text matches the sensitive
    pattern, `SENSITIVE_PATTERN` in `conventions.py` (keys such as `password`, `secret`, `token`, `api_key` or
    `credential`, and values shaped like a bearer token or a private key header), is replaced by
    `<redacted>` before it reaches the finding (security review S2).
- **Rationale**: FR-035, IR-085 and RULE-08. Spec 001 FR-042 reports the engine's parse errors through the same
  function. The record service is the one YAML reader, so the change sits there.
- **Oracle**:
  - `reference/skills/cad-record/tests/test_yaml_loader.py:122`: the errors name the file;
  - `reference/skills/cad-record/tests/test_validate.py:501`: a malformed value is a finding, not a crash;
  - `test_validate.py:981`: a bare word that YAML read as a boolean is reported with its fix.
- **Alternatives**: parsing the line number out of the message text. It was rejected because the text can change.

## R9. The size bound

- **Decision**: one bound for every tool, `RESULT_BOUND_BYTES = 20_000`. It is the size of the envelope in UTF-8
  as compact JSON, with no whitespace between tokens. It is one constant in `benchhand_core.envelope.bounded`.
- **Rationale**: Claude Code's default limit is 25k tokens (`MAX_MCP_OUTPUT_TOKENS`, design plan §11). JSON runs
  at about 2.5 to 4 bytes a token (estimate), so 20,000 bytes is about 5k to 8k tokens. A host that receives
  the envelope both as structured content and as a text copy then sees at most about 16k tokens. The phase
  doc measures the real ratio on the test results.
- **Alternatives**:
  - a bound in tokens. No tokenizer holds for every host;
  - 50 KB. Sent twice, that could pass the 25k-token limit;
  - a bound per tool. The spec asks for one.

## R10. Where the cut runs (question Q2)

- **Decision**:
  - A tool body builds the whole envelope with `build()` and doesn't cut it.
  - `bound(envelope, context, budget)` cuts it once. Spec 011's chain calls it on the MCP surface after the
    outbound provenance step, and before the outbound audit, policy and validation steps and the commit (lead
    008-Q2; spec 011 FR-063). The budget is the bound less the chain's reserve, which holds the findings those
    later steps can add.
  - `bound` is a function of spec 008 that the chain calls. It isn't a seventh middleware step.
- **Rationale**: the provenance stamp and the chain's own findings are added after the body returns. A result cut
  in the body could pass the bound once the stamp is on it. The stamp's input list grows with the record. Spec
  011's FR-037 asks that validation check the result after the cut, which this order gives.
- **Alternatives**:
  - a cut in the body with room kept for the stamp. It was rejected because the stamp has no fixed size;
  - a new middleware step. It was rejected because spec 011's chain has six fixed steps, and the conformance
    checklist forbids a spec's own middleware.

## R11. What the cut keeps and what it shortens

- **Decision**:
  - **Kept whole**: status, verdict, `warm`, `warm_reason`, reason, guidance, next actions, job, artifacts and
    provenance. FR-037 lists the first eight. Artifacts stay because FR-042 lists the full report there.
    Provenance stays because it says what made the result.
  - **Shortened**: the findings, after `order_findings`, keep their longest prefix that fits. Then each payload
    list that the payload contract marks with `@extension("x-bounded", true)` keeps its longest prefix, in the
    order the contract declares them.
  - **A payload with no mark** that doesn't fit leaves the part shown whole and comes back whole in the first
    retrieved part. The bundled output schema keeps `payload` optional, which mismatch M8 confirms with spec
    011.
  - **Kept parts that pass the budget on their own**: `bound()` saves the whole and issues the handle, then
    reports that the result doesn't fit. Spec 011's chain sends its fallback, whose fields and overrides FR-053
    lists per status (its FR-063; lead, spec 011 plan A6). The status and verdict stay the original's. The
    earlier `envelope.bound_exceeded` error is dropped, so one wire behaviour holds (task review T1).
  - **The first finding doesn't fit** beside the kept parts: an `ok`, `refused` or `pending` result shows no
    findings, the guidance still names the first finding, and the first retrieved part starts with it. An
    `error` result needs at least one finding, so it gets the fallback, whose `chain.result.over_bound` finding
    points to the saved result (FR-041, FR-053; lead, analyze check C1).
  - **When to cut**: against the budget the chain passes, not the bound. A result between the budget and the
    bound is cut, because the later steps can add up to the chain's reserve (analyze check C1).
  - **An item that can't fit in an empty retrieved part**, whether a finding, a marked list item or an unmarked
    payload: that part shows `envelope.part_unshowable` in its place, with `synthetic: true`. Its `subject` is
    the item's JSON Pointer into the saved whole and its message the item's RFC 8785 size. The part sets
    `lossy: true`, and the next part goes on. Each part advances by at least one item, or is
    the last, so retrieval always ends (FR-049). The command line prints the whole result, which is the
    recovery the finding names.
  - **Guidance**: a truncated result's guidance says how many findings it shows and how many errors it left out
    (FR-041).
- **Rationale**: a prefix of a marked list validates against the resolved contract when the list has no
  `minItems`, `contains` or `minContains`, and sits under no conditional or combinator branch. After resolving
  `$ref`s, a contract test refuses a mark that breaks one of those rules, and validates every prefix of a fixture
  for each shipped mark. So a cut payload validates, and spec 011's outbound check passes (FR-037, SC-013;
  critique C2).
- **Oracle**:
  - `reference/skills/cad-record/tests/test_emit.py:97`: the short form names the verdict, the first blockers,
    a count of the rest and where the whole result is;
  - `test_emit.py:113`: a result that fits in its short form prints whole;
  - `test_emit.py:120`: the saved whole equals what the full mode prints.
- **Alternatives**:
  - cutting any list in the payload and validating after. A list with `minItems` would fail, and the tool would
    return `error`;
  - dropping the payload whenever it doesn't fit. That loses the payload's small fields for no reason.

## R12. The retrieve handle and the result store (question Q5)

- **Decision**:
  - `ResultStore` keeps each cut result in memory for the server session, keyed by the handle, with the
    project and the session of the call that made it. A session is one run of the server process, as spec 004
    FR-001 uses for jobs. Spec 011's chain passes the project and the session from the call context (its
    FR-069).
  - A handle is 128 random bits as 32 lowercase hexadecimal characters, the `RetrieveHandle` scalar. It holds no
    project path, session id or count, so no handle can be guessed from another (security review S1). Each
    handle names one part, so `result.retrieve` is idempotent.
  - Limits (FR-048; security review S4): one result at most `STORE_RESULT_MAX_BYTES`, 16 MiB; one session at
    most `STORE_SESSION_MAX_BYTES`, 64 MiB, and `STORE_SESSION_MAX_RESULTS`, 256 results (estimates, measured in
    the phase doc). A new result that would pass a session limit drops the oldest saved results first. A save is
    whole or nothing: a result over the one-result limit, or a failed save, keeps only a marker of the handle,
    project and session, which counts toward both session limits at a fixed size and is dropped oldest first.
    The refusal state is therefore bounded (analyze check S4).
  - When a project is open, the store also writes one row per cut result to a `result_handles` table in
    `.benchhand/state.sqlite`: the project id, the session token, the handle, the original tool, the allowed
    arguments and the time. The arguments are kept only for a `read` tool, and aren't scanned for values.
    Rows older than 14 days, or past the newest 1,000,
    are removed at each write, and a lookup treats such a row as no row, so an idle project can't replay an older
    one (analyze check S2). Spec 003 FR-043 lets a later table land with the capability that fills it, and
    losing the table only weakens a refusal (spec 003 FR-040). Superseded by ADR-0026; see FR-040 (kept as
    history): the arguments were kept only when they held no value that matches FR-035's sensitive pattern
    (security review S2), and the database and its `-wal` and `-shm` files were private to the user.
  - Refusals:
    - a handle of an ended session is refused with `envelope.handle_expired`, and so is one from another session
      in the same project or of a result dropped at the limits. Its next action runs the original call with its
      arguments only when the tool is still registered for the surface with access `read`, and the arguments
      validate against its current input contract. Otherwise the next action is `flow.guide`, and the reason
      names the tool (security review S5). With no row, the next action is `flow.guide` (critique C4);
    - a handle that names no saved result, or whose row names another project, is refused with
      `envelope.handle_unknown` and the next action `flow.guide`. It carries no replay data and no tool name,
      whether its session is live or ended (analyze check S1);
    - a handle of a result that wasn't kept is refused with `envelope.handle_not_saved` while its marker is
      kept. Its reason says the command line prints the result whole.
  - A client that disconnects and reconnects to the same server process keeps its handles. Benchhand serves one
    person (owner, 003-Q1), so the session is the caller: another session in the same project reads an ended
    session's handle and gets the expired refusal, with the re-run call when the checks pass.
  - The retrieve call never runs the original call. It only suggests it.
- **Rationale**: FR-039 and FR-040. Memory is enough while the server runs. The re-run call after the session
  ends needs the original arguments, which memory doesn't keep. Spec 004 keeps a job's arguments in its
  journal to build its re-run call (its FR-012).
- **Alternatives**:
  - memory only, with a refusal that names only the tool, which FR-040 doesn't allow;
  - putting the tool and the arguments in the handle, which makes handles as long as the arguments;
  - result files under `.benchhand/work/`, which are as disposable as the table but need cleaning.

## R13. The retrieved part

- **Decision**: `result.retrieve` returns an `ok` envelope with no verdict, because it isn't a check (FR-034).
  - Its findings are the next findings of the saved result.
  - Its payload is a `RetrievedPart`: the original tool's name, the whole result's status and verdict, the part
    number, and the next slice of the original payload. After a fallback, the leading parts first carry the
    saved whole's `guidance`, `reason`, `next_actions`, `artifacts` and `stamp`, in that order, as much as each
    part's budget holds. Strings split at character boundaries and lists between items; the stamp stays whole,
    or gets the `/stamp` stand-in when it can't fit in an empty part (FR-049).
    Each part before the metadata ends sets `metadata_continues: true` (FR-054; lead, re-check of fix pass 2). A
    part that holds a stand-in sets `lossy: true` (FR-049).
  - When more remains, it is truncated again, with a handle to the next part.
  - Its next actions list the retrieve call for the next part first, if there is one, then the whole result's
    next actions.
- **Joining**: retrieval is exact for the saved items it shows. The findings shown, followed by each part's
  findings, less every finding with `synthetic: true` or `after_cut: true`, equal the whole result's findings. Each marked payload
  list joins the same way, and each unmarked payload field is taken from the first envelope that holds it
  (SC-012). With a lossy part, the join equals the whole less the items the stand-ins name; MCP can't return
  those items, and the command line prints them. The whole result's outcome is `whole_status` and
  `whole_verdict`, never the retrieve envelope's own `ok`, so a cut `refused` or `error` result reads back as
  that status (critique C2). The retrieve envelope's own next actions aren't part of the whole.
- **Rationale**: FR-039 and FR-041. Status and verdict come from the whole result and never change. A retrieved
  part carries them in its payload, so FR-034 still holds for the retrieve call.
- **Alternatives**: returning each part with the original status and verdict. A read tool's result would then
  carry a check's verdict.

## R14. Who owns the `flow.guide` contracts (question Q1)

- **Decision** (lead 001-Q2 / 008-Q1): spec 008 owns `flow.guide`'s request and payload contracts and writes its descriptor
  `const`, with the values in spec 001's FR-052 except the description (mismatch M1).
- **Rationale**:
  - spec 008 FR-014 to FR-016 and FR-020 say what the guide returns and refuses, and spec 001 lists "the guide
    service" as a dependency;
  - spec 011's research R2 has the spec that owns a tool write its `const` beside the tool's input and payload
    models.
- **Alternatives**: spec 001 owns the contracts and the `const`, and spec 008 fills them. The payload's parts
  would then be specified in one spec and filled in another.

## R15. The guide payload and where its parts come from

- **Decision**:
  - The next action isn't copied into the payload. It is the first entry of the envelope's `next_actions`.
  - The open gates and the next actions come from spec 001's engine: one call that gives the stage, the open
    gates with what each needs, and the next actions. It is the same call that a transition result uses (FR-017).
    `open_gates` reuses spec 001's `GateState` from its transition payload (its FR-053), not a copy.
  - The stage goal is the first paragraph of the stage's lead fragment, and a guide test checks that it exists.
    `flow.yaml` has no goal field (`contracts/flow/flow.tsp:62`).
  - The steps are the Markdown section that the fragment's anchor names, or the whole file without an anchor.
  - The tools relevant now are three sets joined:
    - the check tools that the checks-by-iteration rule list selects now, through spec 001's evaluation, so a
      check that the profile turns off isn't listed (FR-018, IR-166);
    - the tools under the fragment's "Tools" heading;
    - the tools in the next actions.
  - Each tool gets its note from `guides/tools.md`, which has one heading per tool name (FR-032). A guide test
    fails when:
    - a listed tool has no note;
    - a listed tool has no descriptor in the registry;
    - a fragment lists a tool that the rule list can select.
  - With no open project, the service renders `guides/open-project.md`, whose next action is the project-open
    call (FR-020).
  - The open gates come from spec 001's gate-state reader, which ignores pending decisions and applies pending
    VOIDs (001 FR-017, FR-061). `open_gates` references 001's `GateState`.
  - A unit narrows the result (FR-016; critique C5):
    - findings, to those whose subject is the unit;
    - next actions and open gates, to those that the engine's state says concern the unit. An argument value
      that equals the unit doesn't count;
    - with nothing that concerns the unit, the guide says so and lists no other item's next action.

    The record service says whether the unit exists, and a unit that names two items is refused with
    `guide.unit_ambiguous`.
  - Fragments and `tools.md` are read by name from the shipped guide resources, after the relative-name check, with
    the file and the heading resolved separately (FR-050; ADR-0026).
  - The service reports each package file it reads, the shipped flow, the fragment and `tools.md`, to spec 011's
    input reporting under the root `package` (FR-052; critique C7).
- **Rationale**: FR-014 to FR-018. One source for each part.
- **Alternatives**: a `goal` field in `flow.yaml`. That changes spec 001's contract for a sentence of prose.

## R16. The guide content

- **Decision**:
  - The 13 stage files and their role anchors follow the prototype's flow at `412b5d9`
    (`tests/fixtures/flow/prototype-412b5d9/flow.yaml:17` to `:57`). They are cut from the prototype's
    `skills/*/SKILL.md` and `skills/cad-flow/references/flow.md` at `release.toml` `reference_commit`.
  - Register entries change them:
    - the start questions drop the offer to wait for a test print (IR-171, RULE-03);
    - the intent guide asks the two IR-175 questions and records both answers as requirements;
    - the guides state the RULE-06 rule on variants.
  - Every embedded example is a fenced block tagged with its contract's `$id`, so the guide test can validate it
    (FR-023).
  - The CI `prose` job runs slopvac on the guides like any Markdown (FR-027).
- **Oracle**: `reference/skills/cad-flow/tests/test_flow_profile.py:78` gives the nine start questions verbatim.
  The port keeps them, except the one at `test_flow_profile.py:45`, which loses its test-print offer.
- **Until spec 001's shipped flow lands**, the guide tests run against the fixture flow. The swap points them at
  the shipped flow.

## R17. The bootstrap text

- **Decision**:
  - The server instructions and the bootstrap skill are two files in `benchhand_core.guide`, `instructions.md`
    and `SKILL.md`.
  - A test checks that the first 512 characters of the instructions hold the whole message of FR-029.
  - The same test checks that the skill holds the same message, has at most 25 lines and has no process steps.
  - The agent profile body is one template. It states the role and the call
    `flow.guide(role=<role>, unit=<unit>)`.
  - Spec 24 delivers the instructions, and the Phase 6 harness install writes the skill and the profiles.
- **Rationale**: FR-029 to FR-031 and SC-008. The text has one source, and its consumers read it.
- **Oracle**: `reference/harness/test_generate.py:75`: the neutral sources hold only contract metadata.

## R18. The bound on the command line (question Q3)

- **Decision** (owner 008-Q3): the cut applies only when the call's surface is `mcp`. `debug call` and the CLI's
  `--json` print the whole envelope.
- **Rationale**: a CLI command ends its process, and with it the session, so a handle it prints could never be
  fetched. The bound exists for hosts' output limits, which a terminal doesn't have. Spec 011's call context
  already names the surface (its data model).
- **Alternatives**:
  - cut everywhere, which prints handles that can't be fetched;
  - on the CLI, write the whole result to a file and print the cut part with that file as an artifact.

## R19. Tunable limits (ADR-0024)

*Superseded in part by [ADR-0026](../../docs/adr/0026-threat-model.md) and the amendment of [ADR-0024](../../docs/adr/0024-settings-tunable-limits.md). The "project may raise" column is dropped, because precedence is plain. A key that became a fixed constant or was removed is retired and gives `settings.retired_key`. The table below stays as history.*

- **Decision** (owner, 2026-11-29, Plannotator Inbox `msg_01M8KDKC7846J17BX5HXGJJ69C`): each limit below is a
  named entry in spec 009's limit registry (009 FR-071), a field of the `envelope` table in `benchhand.toml`. Its
  default is unchanged. Its ceiling follows ADR-0024's starting rule, 16 times the default and 256 for a nesting
  depth, unless the table gives another value and its reason. A project's file may lower each one, and may raise
  only the ones the table marks (009 FR-074). Superseded by ADR-0026 and the amendment of ADR-0024; see 009
  FR-074: precedence is plain within the ceiling, and the "Project may raise" column is history.

  | Name | Default | Ceiling | Project may raise | Source |
  | --- | --- | --- | --- | --- |
  | `envelope.result_bound_bytes` | 20,000, minimum 16,384 | 320,000 | no | R9 |
  | `envelope.store_max_result_bytes` | 16 MiB | 256 MiB | no | FR-048, R12 |
  | `envelope.store_max_session_bytes` | 64 MiB | 1 GiB | no | FR-048, R12 |
  | `envelope.store_max_session_results` | 256 | 4,096 | no | FR-048, R12 |
  | `envelope.handle_retention_days` | 14 | 224 | yes | R12 |
  | `envelope.handle_max_rows` | 1,000 | 16,000 | yes | R12 |
  | `envelope.quote_max_chars` (the guidance bound of FR-051; FR-035's quote of a YAML scalar uses 005 FR-082's bound). | 200 | 3,200 | yes | FR-051 |

- **`envelope.quote_max_chars`**: Superseded by security cut (owner item 62; bead bhn-9l9; S23 retired settings-tunable limits). FR-051's quote bound is a fixed constant of 200 characters, and no registry entry or ceiling exists. The key was planned only: no config contract carried it, so it is not a retired key (ADR-0024 amendment). History: the table's last row, with default 200, ceiling 3,200 and "project may raise" yes.
- **The bound's minimum**: spec 011's largest fallback plus its reserve must fit, about 15,750 bytes (011
  research R17), so the minimum is 16,384. Spec 011's T025 measures it.
- **Not tunable**: `warm_reason`'s 200 characters, a contract bound that the fallback counts (FR-003); the first
  512 characters of the instructions, which is Codex's cut (FR-029); and the bootstrap skill's 25 lines
  (SC-008).
- **Before the registry**: a task that builds a limit before spec 009's registry (bead `bhn-5gsb`) keeps its
  default as a constant marked `# STUB(bhn-5gsb)`, and spec 009's swap (bead `bhn-ektj`) moves it. Bead
  `bhn-3muc.1` measures the values.
