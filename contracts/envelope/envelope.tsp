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
@baseUri("https://benchhand.github.io/benchhand/contracts/envelope/envelope/")
namespace Envelope.Envelope;

/** Provisional: the result of every benchhand MCP tool call, carried as structuredContent. status is the call outcome: ok (the call did what was asked), refused (a guided refusal, such as an out-of-order transition, with a reason and at least one next action), pending (the work runs as a job, and job is its handle) or error (the tool failed, with at least one finding). verdict is the outcome of a check and is set only on an ok result of a check-type tool. warm says whether the work ran on a warm path, and warm_reason says why not when it is false. Each tool's own result is the payload. The flow engine fills next_actions, so the agent rarely needs flow.guide again. A result cut short on the MCP surface carries truncated, with what it left out and the handle that result.retrieve takes */
@summary("benchhand MCP tool result envelope, provisional")
@id("https://benchhand.github.io/benchhand/contracts/envelope/envelope.schema.json")
@extension("x-version", "0.8.0")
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
        tool: "flow.transition",
        arguments: #{ to: "parts", version: "v3" },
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
        arguments: #{ jobId: "3f9c1a7b02de" },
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
        tool: "jobs.result",
        arguments: #{ jobId: "3f9c1a7b02de" },
        reason: "the sweep runs longer than one tool call",
        needs_user: false,
      }
    ],
    job: #{
      jobId: "3f9c1a7b02de",
      kind: "collision/sweep",
      idempotencyKey: null,
      inputsDigest: "d007b8aba1d6c8265d215195734f1b6e07cb7f64dbad97fb305530b94b67edc5",
      status: "running",
      progress: #{ fraction: 0.4, message: "pair 12 of 30" },
      resultPath: null,
      logPath: "/home/user/lamp/.benchhand/logs/jobs/3f9c1a7b02de.log",
      exitCode: null,
      error: null,
      createdAt: "2026-11-25T05:08:13Z",
      startedAt: "2026-11-25T05:08:14Z",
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
        code: "record.version_unsupported",
        severity: "error",
        path: "design/product.yaml",
        pointer: "/record_version",
        message: "record_version 2 is not supported; this release reads record_version 3",
        action: "Use the benchhand release that wrote this record; nothing was changed.",
      }
    ],
    next_actions: #[
      #{
        tool: "project.open",
        reason: "open a project whose record is at version 3",
        needs_user: true,
      }
    ],
  }
);
