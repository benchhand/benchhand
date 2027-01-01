// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../jobs/job.tsp";
import "../provider/protocol.tsp";
import "../tool/descriptor.tsp";
import "../tool/provenance.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}envelope/envelope/")
@extension(
  "x-history",
  #[
    #{
      version: "0.10.0",
      note: """
        `envelope/envelope.schema.json` 0.10.0 adds `op_id`, an optional ULID (bead `bhn-9rd01`): the id of the write a write tool's call ran on. The seven write tools that take an `op_id` now take it as optional and make one when the call leaves it out, so the envelope reports the one used, given or made. A retry with it returns the stored first reply of a write that finished; a refusal stores none. A made id reaches the caller only in this result, so a call whose reply is lost isn't safe to retry unless it gave its own `op_id` before the first attempt. No other result carries it. A new optional field is additive, so the minor version goes up. Migration note: none.
        """,
    },
    #{
      version: "0.9.4",
      note: """
        `envelope/envelope.schema.json` 0.9.4 changes one `@@example` (bead `bhn-frwtm`). The pending example was a `collision/sweep` job, a kind the v8 server doesn't start, whose next action was `jobs.result`. It is the pending reply of `model.build` on a copy of `tests/fixtures/lamp-fdm` now, as `benchhand mcp` returned it: the `model/build` job, and `jobs.status` as the next action. No accepted instance changes and no field or constraint changes.
        """,
    },
    #{
      version: "0.9.3",
      note: """
        `envelope/envelope.schema.json` 0.9.3 changes one `@@example` finding (bead `bhn-am9yq`; PR #1672 review r1, r2). The refused-record example carried `record.version_unsupported`, which went with the record store in M5.7 slice f3. It is the error `record.edit` returns for a text that breaks `part.toml`'s contract now, with its `record.schema` findings, in place of a refused record. No accepted instance changes and no field or constraint changes.
        """,
    },
    #{
      version: "0.9.2",
      note: """
        `envelope/envelope.schema.json` 0.9.2 changes two `@@example` next actions (bead `bhn-1frvd`). The `jobs.status` and `jobs.result` next actions carried `{jobId}`, but the input field of both tools is `job_id` (`jobs/tools` `JobIdInput`); they now carry `{job_id}`. The `job` object keeps `jobId`, which is its field in `jobs/job`. No accepted instance changes and no field or constraint changes.
        """,
    },
    #{
      version: "0.9.1",
      note: """
        `envelope/envelope.schema.json` 0.9.1 changes one `@@example` (bead `bhn-ygz0f`). The example's next action named the retired `flow.transition` with `{to: parts, version: v3}`; it now names `flow.advance` with `{op_id, to: parts}`, a `flow/advance` `FlowAdvanceArguments`. No accepted instance changes and no field or constraint changes.
        """,
    },
    #{
      version: "0.9.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `envelope/envelope.schema.json` moves from 0.8.0 to 0.9.0.
        """,
    },
    #{
      version: "0.7.0",
      note: """
        `envelope/envelope.schema.json` 0.7.0 adds `result_bound_bytes` to `EnvelopeSettings`, an optional integer of at least 16,384 with the default 20,000 (spec 008, FR-037; research R9 and R19; ADR-0024; bead `bhn-nro4`). It is the bound on a result on the MCP surface, and a registry entry whose ceiling is derived as 16 times the default, 320,000. The minimum keeps spec 011's fallback and its reserve inside the bound. `Envelope` itself doesn't change. The field is optional, so the minor version goes up. Migration note: none.\n
        `envelope/envelope.schema.json` (version `0.7.0`) is provisional. It is the result of every MCP tool call ([result envelope](../../../envelope.md)). Phase 2 fills its `next_actions` from the flow engine, and Phase 3 gives each tool's `payload` its own schema. Version `1.0.0` comes with the MCP tools. Version `0.2.0` is a breaking change, made while the schema is provisional (spec 008, FR-002 to FR-004). It adds the required `warm` and the optional `warm_reason`, which is required when `warm` is false and has at most 200 characters. It also adds `not_assessed` to `verdict`. Migration note: every producer sets `warm`, with `warm_reason` set to `no provider ran` when no provider ran. Every consumer accepts `not_assessed`. No instance of `0.1.0` was published, and no release tag reachable from `HEAD` holds the schema, so the breaking-change check skips it. Version `0.3.0` is additive (spec 008, FR-045 and FR-046). It adds the optional `provenance`, a `$ref` to `tool/provenance`'s `ProvenanceStamp`, which spec 011's provenance step fills. `EnvelopeNextAction.tool` refers to `tool/descriptor`'s `ToolName` in place of a pattern of its own. The pattern is the same, so that change alone is a patch, and the two share one minor bump. Migration note: none, because the stamp is optional and the tool names the envelope accepts didn't change. Two changes reach consumers. A next action with an invalid tool name is still refused at `/next_actions/0/tool`, but the failing keyword is now `tool/descriptor.schema.json#/$defs/ToolName/pattern`, and Ajv's `schemaPath` is `../tool/descriptor.schema.json#/$defs/ToolName/pattern`. A consumer pinned to the closed `0.2.0` schema refuses an envelope that carries `provenance`. Version `0.4.0` is a breaking change, announced by a minor version before the first release. It follows `tool/provenance` 0.2.0, which the envelope's `provenance` refers to: a stamp for an unknown tool name now holds `unknown_tool: true` in place of `tool_sha256`. Migration note: a producer sets `unknown_tool: true` on the stamp of an unknown tool name, and a consumer reads that field in place of `tool_sha256`. See `tool/provenance` for the stamp. Version `0.5.0` adds the optional `truncated` and the scalar `RetrieveHandle` (see Version bumps). Migration note: none. Version `0.6.0` adds `EnvelopeSettings`, the `envelope` table of `benchhand.toml` (see Version bumps). Migration note: none. Version `0.7.0` adds `EnvelopeSettings.result_bound_bytes` (see Version bumps). Migration note: none.
        """,
    },
    #{
      version: "0.6.0",
      note: """
        `envelope/envelope.schema.json` 0.6.0 adds `EnvelopeSettings`, the `envelope` table of `benchhand.toml`, with `store_max_result_bytes` (default 16,777,216), `store_max_session_bytes` (default 67,108,864) and `store_max_session_results` (default 256), each an integer of at least 1 (spec 008, FR-048; research R19; ADR-0024; bead `bhn-4zxb`). They are the limits of the result store behind the retrieve handle, and registry entries whose ceiling is derived as 16 times the default: 256 MiB, 1 GiB and 4,096. `Envelope` itself doesn't change. The change adds a model and no instance changes, so the minor version goes up. Migration note: none.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `envelope/envelope.schema.json` 0.5.0 adds the optional `truncated`, an `EnvelopeTruncation`, on a result that spec 008's cut shortened to fit the result bound (spec 008, FR-037 to FR-039; bead `bhn-nhlq`). It holds `left_out` and `handle`. `left_out.findings` counts the findings of each severity the part shown leaves out, as `error`, `warning` and `info`, and `left_out.payload_bytes` is the size of the payload left out. Each count is an integer of at least 0. `handle` is a `RetrieveHandle`, a new scalar of exactly 32 lowercase hexadecimal digits, with the `not` of `provider/protocol`'s `Sha256` that refuses a control character. The handle is opaque: the pattern admits no project path, separator, session id or count (security review S1). `result.retrieve` takes it (`envelope/retrieve` 0.1.0). The verdict's values move to a named `Verdict` union, which the envelope's `verdict` and `envelope/retrieve`'s `whole_verdict` both reference. The alias rule reads that as unchanged, and the generated Python class keeps its name, `Verdict`. A refusal of an invalid verdict now reports the schema path `envelope.schema.json#/$defs/Verdict/enum`, where it reported the inline `#/properties/verdict/enum`, so a consumer that matched on the old path matches on the new one. The accepted values and the pointer, `/verdict`, don't change. A new `@@example` shows a truncated `ok` result with its `result.retrieve` next action. The plan named this change `0.3.0` to `0.4.0`. The envelope had reached `0.4.1` on `main` before the bead landed, so the minor version goes from there. The change is additive, so the minor version goes up. Migration note: none. A producer sets `truncated` only on a cut result, and a consumer pinned to `0.4.1`'s closed schema refuses an envelope that carries it.
        """,
    },
    #{
      version: "0.4.1",
      note: """
        `envelope/envelope.schema.json` 0.4.1 changes one `@@example`. The example's next action names `flow.transition` with `{to: parts, version: v3}`, a `flow/flow` `TransitionRequest`, where it named the dropped `flow.record_provisional` (spec 012, FR-003; bead `bhn-e8i`). No accepted instance changed, so only the patch version goes up. Migration note: none.
        """,
    },
    #{
      version: "0.3.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    }
  ]
)
namespace Envelope.Envelope;

/** Provisional: the result of every benchhand MCP tool call, carried as structuredContent. status is the call outcome: ok (the call did what was asked), refused (a guided refusal, such as an out-of-order transition, with a reason and at least one next action), pending (the work runs as a job, and job is its handle) or error (the tool failed, with at least one finding). verdict is the outcome of a check and is set only on an ok result of a check-type tool. warm says whether the work ran on a warm path, and warm_reason says why not when it is false. Each tool's own result is the payload. The flow engine fills next_actions, so the agent rarely needs flow.guide again. A result cut short on the MCP surface carries truncated, with what it left out and the handle that result.retrieve takes */
@summary("benchhand MCP tool result envelope, provisional")
@id("${ID_PREFIX}envelope/envelope.schema.json")
@extension("x-version", "0.10.0")
@extension("x-status", "provisional")
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ status: #{ `const`: "refused" } } },
      then: #{
        required: #["reason"],
        properties: #{ next_actions: #{ minItems: 1 } },
      },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "pending" } } },
      then: #{ required: #["job"] },
      `else`: #{ not: #{ required: #["job"] } },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "error" } } },
      then: #{ properties: #{ findings: #{ minItems: 1 } } },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "ok" } } },
      `else`: #{ not: #{ required: #["verdict"] } },
    },
    #{
      `if`: #{ properties: #{ warm: #{ `const`: false } } },
      then: #{ required: #["warm_reason"] },
    }
  ]
)
model Envelope {
  status: EnvelopeStatus;

  /** A check's outcome, no stronger than its weakest assessed part in the order fail, unknown, not_assessed, pass: pass, fail, unknown when coverage is missing, or not_assessed when a part was not assessed. Never on a refused, pending or error result */
  verdict?: Verdict;

  /** Whether the work ran on a warm path. true when no provider ran; false when any provider the call used started cold */
  warm: boolean;

  /** Why the work was not warm, naming the first cold provider and counting the others, or "no provider ran". Required when warm is false */
  @minLength(1)
  @maxLength(200)
  warm_reason?: string;

  /** Why the call was refused, for a refused result */
  @minLength(1)
  reason?: string;

  /** The tool's own result. Each tool's output schema narrows it */
  payload?: unknown;

  findings: Common.Finding.Finding[];

  /** What to do next, most useful first */
  next_actions: EnvelopeNextAction[];

  /** Files the call wrote or names, each by its absolute path */
  artifacts?: Provider.Protocol.Artifact[];

  /** Text for the agent: what the result means and how to go on */
  @minLength(1)
  guidance?: string;

  /** The job that carries a long call's work, for a pending result */
  job?: Jobs.Job.JobHandle;

  /** What the result was made from, as spec 011's provenance step stamps it. Absent when the provenance step failed, which gives a warning finding instead */
  provenance?: Tool.Provenance.ProvenanceStamp;

  /** The id of the write this call ran on, a ULID: the `op_id` the call gave, or the one the server made when it left it out. Only on the result of a write tool that takes an `op_id`. A retry with it returns the stored first reply only of a write that finished; a refusal stores none, so an op_id it carries names no reply. A made op_id reaches the caller only in this result: to retry safely after a lost reply, give an op_id before the first attempt */
  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  op_id?: string;

  /** Present only on a result cut short to fit the result bound: what the part shown leaves out, and the handle of the next part (spec 008, FR-037 to FR-039) */
  truncated?: EnvelopeTruncation;
}

/** A check's outcome: pass, fail, unknown when coverage is missing, or not_assessed when a part was not assessed. An envelope's verdict and a retrieved part's whole_verdict take it */
union Verdict {
  "pass",
  "fail",
  "unknown",
  "not_assessed",
}

union EnvelopeStatus {
  "ok",
  "refused",
  "pending",
  "error",
}

/** What a cut result leaves out, and the handle of its next part */
model EnvelopeTruncation {
  left_out: EnvelopeLeftOut;

  /** The handle that result.retrieve takes to return the next part */
  handle: RetrieveHandle;
}

/** The envelope table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling (16 times the default); each layer overrides the ones below it within that range (ADR-0024, ADR-0026; spec 008, FR-048 and research R19) */
model EnvelopeSettings {
  /** The bound on a result on the MCP surface, in bytes of compact JSON. A result over the budget that spec 011's chain passes, which is this bound less the chain's reserve, is cut short (spec 008, FR-037; research R9). The minimum keeps spec 011's fallback and its reserve inside the bound */
  @minValue(16384)
  result_bound_bytes?: integer = 20000;

  /** The most bytes of one saved result. A result over it isn't saved, and its handle is refused with envelope.handle_not_saved (spec 008, FR-048) */
  @minValue(1)
  store_max_result_bytes?: integer = 16777216;

  /** The most bytes one session's saved results and markers hold. A save past it drops the oldest results first (spec 008, FR-048) */
  @minValue(1)
  store_max_session_bytes?: integer = 67108864;

  /** The most results and markers one session holds. A save past it drops the oldest first (spec 008, FR-048) */
  @minValue(1)
  store_max_session_results?: integer = 256;

  /** The days a result_handles row is kept. A row older than this is removed at each write, and a lookup treats it as no row (spec 008, FR-040; research R12) */
  @minValue(1)
  handle_retention_days?: integer = 14;

  /** The newest result_handles rows kept. A row past them is removed at each write, and a lookup treats it as no row (spec 008, FR-040; research R12) */
  @minValue(1)
  handle_max_rows?: integer = 1000;
}

/** An estimate of what the part shown leaves out */
model EnvelopeLeftOut {
  findings: EnvelopeLeftOutFindings;

  /** The size of the payload left out, in the bound's measure, RFC 8785 bytes */
  @minValue(0)
  payload_bytes: integer;
}

/** How many findings of each severity the part shown leaves out */
model EnvelopeLeftOutFindings {
  @minValue(0)
  error: integer;

  @minValue(0)
  warning: integer;

  @minValue(0)
  info: integer;
}

/** The handle of a saved result's next part: 32 lowercase hexadecimal digits, 128 random bits from the operating system's random source. It is opaque and holds no project path, session id or count; the server's store maps it to the project, the session, the result and the part. The not refuses a final newline, which a pattern's $ admits in some engines */
@pattern("^[0-9a-f]{32}$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar RetrieveHandle extends string;

/** A tool call the agent can make next. arguments holds the arguments the server already knows; the agent supplies the rest. needs_user is true when the call must wait for the user, such as recording a human-gate decision */
model EnvelopeNextAction {
  /** The MCP tool name, such as flow.guide */
  tool: Tool.Descriptor.ToolName;

  arguments?: Record<unknown>;

  @minLength(1)
  reason: string;

  needs_user: boolean;
}

@@example(
  Envelope,
  #{
    status: "ok",
    verdict: "pass",
    warm: false,
    warm_reason: "the freecad provider started cold",
    payload: #{ pairs: 30, interferences: 0 },
    findings: #[],
    next_actions: #[
      #{
        tool: "flow.advance",
        arguments: #{ op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WX", to: "parts" },
        reason: "v3 passed every fast check",
        needs_user: false,
      }
    ],
    artifacts: #[
      #{
        path: "/home/user/lamp/.benchhand/sealed/checks/v3/static/result.json",
        mediaType: "application/json",
        role: "check-result",
        bytes: 2048,
        sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      }
    ],
  }
);
@@example(
  Envelope,
  #{
    status: "ok",
    verdict: "fail",
    warm: true,
    warm_reason: "no provider ran",
    payload: #{ pairs: 30, interferences: 412 },
    findings: #[
      #{
        code: "collision.interference",
        severity: "error",
        path: "design/parts/LMP-0001/part.yaml",
        message: "LMP-0001 and LMP-0002 overlap by 0.4 mm",
        action: "Move LMP-0002 clear of LMP-0001, then check v3 again.",
      }
    ],
    next_actions: #[
      #{
        tool: "result.retrieve",
        arguments: #{ handle: "5d41402abc4b2a76b9719d911017c592" },
        reason: "the result was cut short; the next part holds the findings left out",
        needs_user: false,
      }
    ],
    guidance: "The check failed: LMP-0001 and LMP-0002 overlap by 0.4 mm (design/parts/LMP-0001/part.yaml). This part shows 1 finding and leaves out 411 errors; call result.retrieve for the rest.",
    truncated: #{
      left_out: #{
        findings: #{ error: 411, warning: 3, info: 0 },
        payload_bytes: 0,
      },
      handle: "5d41402abc4b2a76b9719d911017c592",
    },
  }
);
@@example(
  Envelope,
  #{
    status: "refused",
    warm: true,
    warm_reason: "no provider ran",
    reason: "the layout_freeze human gate opens only after the full check of v3 passed",
    findings: #[],
    next_actions: #[
      #{
        tool: "jobs.status",
        arguments: #{ job_id: "3f9c1a7b02de" },
        reason: "the full check of v3 is still running",
        needs_user: false,
      }
    ],
    guidance: "Wait for the full check, then present the gate packet and ask the user.",
  }
);
@@example(
  Envelope,
  #{
    status: "pending",
    warm: true,
    warm_reason: "no provider ran",
    findings: #[],
    next_actions: #[
      #{
        tool: "jobs.status",
        arguments: #{ job_id: "01MB5WNG0QD6YXHRFQSNYVMQEJ" },
        reason: "the work runs as a job; follow it until it finishes",
        needs_user: false,
      }
    ],
    job: #{
      jobId: "01MB5WNG0QD6YXHRFQSNYVMQEJ",
      kind: "model/build",
      idempotencyKey: null,
      inputsDigest: "701d838178929148f2eb418c3c97c99636c033fc2efa6874d65299f6df4929d2",
      status: "running",
      progress: #{ fraction: null, message: null },
      resultPath: null,
      logPath: "/home/user/lamp/.benchhand/logs/jobs/01MB5WNG0QD6YXHRFQSNYVMQEJ.log",
      exitCode: null,
      error: null,
      createdAt: "2026-12-31T11:09:52Z",
      startedAt: "2026-12-31T11:09:52Z",
      finishedAt: null,
    },
  }
);
@@example(
  Envelope,
  #{
    status: "error",
    warm: true,
    warm_reason: "no provider ran",
    findings: #[
      #{
        code: "record.schema",
        severity: "error",
        path: "parts/LMP-0004/part.toml",
        pointer: "",
        message: "/: the value doesn't match the field's rule (project/part.schema.json#/else/not)",
      },
      #{
        code: "record.schema",
        severity: "error",
        path: "parts/LMP-0004/part.toml",
        pointer: "/supply",
        line: 3,
        column: 1,
        message: "/supply: the value doesn't match the field's rule: \"borrow\" (project/part.schema.json#/$defs/PartSupply/enum)",
      }
    ],
    next_actions: #[],
  }
);
