// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The audit of tool calls (spec 011, FR-043 to FR-047, FR-066, FR-068, FR-071). The audit step builds each entry
// from its own allowlist of the fields below (FR-066), and writes it as one JSON line under
// .benchhand/logs/audit/, or under logs/audit/ in the user state directory for a call with no project. No field
// carries an argument value, a message, a reason or any other free text, so the contract has none to hold.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../envelope/envelope.tsp";
import "../jobs/job.tsp";
import "../provider/protocol.tsp";
import "./descriptor.tsp";
import "./provenance.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/tool/audit/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.2",
      note: """
        `tool/audit.schema.json` 0.3.2 changes two `@@example`s (bead `bhn-frwtm`). The pending start and the finalised line of one job named `collision.sweep`, a tool the v8 registry doesn't hold, with a finding code no tool emits. They are the two lines of one `model.build` call now, as `benchhand mcp` wrote them on a copy of `tests/fixtures/lamp-fdm`. No accepted instance changes and no field or constraint changes.
        """,
    },
    #{
      version: "0.3.1",
      note: """
        `tool/audit.schema.json` 0.3.1 changes `@@example` values only (bead `bhn-am9yq`; PR #1672 review r1, r2, and the lead's check of fix1). No registry holds `version.seal` since M5.7b: a call to it is an unknown tool, and the examples named it as a known tool and one of them listed the finding code `record.version_unsupported`, which went with the record store in M5.7 slice f3. The `ok` entry is now a `record.read` call, with the access `read`, the stage-gate class `none`, and the input `parts/LMP-0001/part.toml` and contract ids the tool gives, taken from a real audit line of a copy of `tests/fixtures/lamp-fdm`. The refused entry that held a `version.seal` call is a `project.open` call refused with `project.not_found`, as the tool returns it for a folder that holds no project. The `chain.validation.argument_invalid` entry is a `version.save` call, with the access `write` and the stage-gate class `none`, and its status is `error`, as the chain gives it, with no `reason_code`, which only a refused entry carries. No accepted instance changes and no field or constraint changes.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `tool/audit.schema.json` (version `0.3.0`) is provisional too. `AuditEntry` is one line of the tool-call audit (spec 011, FR-043 to FR-047). It names the tool, or marks an unknown tool name with `unknown_tool: true` and no name or hash, with the tool's access and stage-gate class. It also holds the time, the call id, the arguments digest, the status, a refusal's reason code, the finding codes, the duration, the job id and the provenance stamp. Each field refers to the shared scalar of its owner: `Timestamp` and `JobId` of `jobs/job`, `ToolName`, `Access` and `StageGateClass` of `tool/descriptor`, `Sha256` of `provider/protocol`, `EnvelopeStatus` of `envelope/envelope` and `FindingCode` of `common/finding`. The object is closed, so it refuses an argument value or a free-text reason. An unknown tool name's entry has status `error`, and its provenance stamp, when present, also holds `unknown_tool: true` and no arguments digest. A refused entry with findings has a `reason_code`, and only such an entry has one. That the code is the first finding code is a producer rule, which `benchhand_contracts.AuditEntry` checks. `AuditSettings` is the `audit` table of `benchhand.toml`, which spec 009 composes into `config/benchhand.schema.json`: `retention_days` and `rotate_bytes`, each at least 1. The ceilings are in spec 009's limit registry, not in the schema. It moves to `1.0.0` with the descriptor and the registry. Migration note for `0.1.0`: none, because no audit existed before this contract. Version `0.2.0` is a breaking change, announced by a minor version before the first release (spec 011, FR-043, FR-066, FR-068 and FR-071; ADR-0026). `tool_sha256` is gone: an unknown tool name is recorded as `unknown_tool: true`, with no name and no hash, and the `oneOf` asks for exactly one of `tool` and `unknown_tool`. `AuditSettings` loses `budget_bytes` and `lock_wait_ms`. The audit has no byte budget, and takes its file lock without waiting. Its `provenance` refers to `tool/provenance` 0.2.0. Migration note: a reader of the audit reads `unknown_tool` in place of `tool_sha256`, and old lines that hold `tool_sha256` stay in their files and no longer validate. Remove `audit.budget_bytes` and `audit.lock_wait_ms` from `benchhand.toml`; the loader warns about each as a retired key and ignores it.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `tool/audit.schema.json` moves from 0.2.0 to 0.3.0.
        """,
    },
    #{
      version: "0.1.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    }
  ]
)
namespace Tool.Audit;

/** Provisional: one tool call's audit entry, written when the call ends. A known tool is named by tool, with its access and stage-gate class; an unknown tool name only by unknown_tool: true, with no name and no hash. An unknown tool name's entry has status error, no access, class or arguments digest, and a provenance stamp, if any, that also has unknown_tool: true and holds no arguments digest. A dispatch refusal has no access, class or arguments digest, and a validation refusal no arguments digest. reason_code appears only on a refused entry with findings, and every such entry has one. Its producer sets it to the first of finding_codes. job_id is on a pending start's entry and on the entry that finalising the job writes. An entry holds no argument value and no free text */
@summary("benchhand audit entry, provisional")
@id("https://benchhand.dev/contracts/tool/audit.schema.json")
@extension("x-version", "0.3.2")
@extension("x-status", "provisional")
@extension(
  "oneOf",
  #[#{ required: #["tool"] }, #{ required: #["unknown_tool"] }]
)
@extension(
  "dependentRequired",
  #{ access: #["stage_gate_class"], stage_gate_class: #["access"] }
)
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ status: #{ `const`: "refused" } } },
      `else`: #{ not: #{ required: #["reason_code"] } },
    },
    #{
      `if`: #{
        properties: #{
          status: #{ `const`: "refused" },
          finding_codes: #{ minItems: 1 },
        },
      },
      then: #{ required: #["reason_code"] },
    },
    #{
      `if`: #{ required: #["reason_code"] },
      then: #{ properties: #{ finding_codes: #{ minItems: 1 } } },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "pending" } } },
      then: #{ required: #["job_id"] },
    },
    #{
      `if`: #{ required: #["unknown_tool"] },
      then: #{
        properties: #{
          status: #{ `const`: "error" },
          provenance: #{
            required: #["unknown_tool"],
            not: #{ required: #["arguments_sha256"] },
          },
        },
        not: #{
          anyOf: #[
            #{ required: #["access"] },
            #{ required: #["stage_gate_class"] },
            #{ required: #["arguments_sha256"] }
          ],
        },
      },
    }
  ]
)
model AuditEntry {
  /** When the call ended */
  time: Jobs.Job.Timestamp;

  /** The call's id */
  @minLength(1)
  call_id: string;

  /** The tool's name; absent for an unknown tool name */
  tool?: Tool.Descriptor.ToolName;

  /** True for an unknown tool name, in place of the name. The entry holds neither the name nor a hash of it */
  unknown_tool?: true;

  /** The tool's access, copied from its descriptor; absent on a dispatch refusal */
  access?: Tool.Descriptor.Access;

  /** The tool's stage-gate class, copied from its descriptor; absent on a dispatch refusal */
  stage_gate_class?: Tool.Descriptor.StageGateClass;

  /** The arguments digest, as in the provenance stamp; absent when dispatch or validation refused the call */
  arguments_sha256?: Provider.Protocol.Sha256;

  /** The status of the call's final envelope */
  status: Envelope.Envelope.EnvelopeStatus;

  /** A refusal's first finding code, the first of finding_codes, never its free-text reason; present on a refused entry with findings and on no other */
  reason_code?: Common.Finding.FindingCode;

  /** Each finding's code, in the envelope's order */
  finding_codes: Common.Finding.FindingCode[];

  /** The call's wall time, in milliseconds */
  @minValue(0)
  duration_ms: integer;

  /** The job of a pending start, or of the job whose result was finalised */
  job_id?: Jobs.Job.JobId;

  /** The call's provenance stamp; absent only when the provenance step failed */
  provenance?: Tool.Provenance.ProvenanceStamp;
}

/** Provisional: the audit table of the user's and the project's benchhand.toml, which spec 009 composes into its settings contract. Each field is a positive integer that takes its default when unset, and is also the limit registry's entry audit.<field>, which holds its ceiling. A project's benchhand.toml may lower each one */
model AuditSettings {
  /** Days an audit file is kept. Older files are removed at chain start and at each rotation */
  @minValue(1)
  retention_days?: integer = 30;

  /** Bytes an audit file may reach before the audit rotates to a new one; it also rotates at each UTC day */
  @minValue(1)
  rotate_bytes?: integer = 8388608;
}

// The first entry's values are those of a real audit line: record.read of parts/LMP-0001/part.toml on a copy of
// tests/fixtures/lamp-fdm, and its provenance stamp is tool/provenance's first example. The entry of version.save
// is a real line too, a call whose message the input contract refused.

@@example(
  AuditEntry,
  #{
    time: "2026-03-02T09:14:07.412Z",
    call_id: "c-7f3a91d2",
    tool: "record.read",
    access: "read",
    stage_gate_class: "none",
    arguments_sha256: "70198cc6dc5368458d9e4087018f4cca72d789390492abc5fe7e9b8955e36029",
    status: "ok",
    finding_codes: #[],
    duration_ms: 9,
    provenance: #{
      tool: "record.read",
      benchhand_version: "0.3.0",
      contracts: #{
        input: #{
          id: "https://benchhand.dev/contracts/record/read.schema.json",
          version: "0.5.1",
        },
        payload: #{
          id: "https://benchhand.dev/contracts/record/read.schema.json#/$defs/RecordReadPayload",
          version: "0.5.1",
        },
      },
      arguments_sha256: "70198cc6dc5368458d9e4087018f4cca72d789390492abc5fe7e9b8955e36029",
      inputs: #[
        #{
          path: "parts/LMP-0001/part.toml",
          sha256: "65d13a489cf85773895af40a552413d231e84de3c559df6f897d5b55006bfa36",
        }
      ],
      providers: #[],
      cached: false,
    },
  }
);
@@example(
  AuditEntry,
  #{
    time: "2026-03-02T09:15:30Z",
    call_id: "c-0b44e6a8",
    tool: "project.open",
    access: "write",
    stage_gate_class: "none",
    arguments_sha256: "8d1f4b7e3a6c9d2f5b8e1a4c7d3f6b9e2a5c8d1f4b7e3a6c9d2f5b8e1a4c7d3f",
    status: "refused",
    reason_code: "project.not_found",
    finding_codes: #["project.not_found"],
    duration_ms: 9,
  }
);
@@example(
  AuditEntry,
  #{
    time: "2026-03-02T09:16:02Z",
    call_id: "c-51ce2f07",
    tool: "version.save",
    access: "write",
    stage_gate_class: "none",
    status: "error",
    finding_codes: #["chain.validation.argument_invalid"],
    duration_ms: 2,
    provenance: #{
      tool: "version.save",
      benchhand_version: "0.3.0",
      contracts: #{
        input: #{
          id: "https://benchhand.dev/contracts/version/save.schema.json",
          version: "0.2.0",
        },
        payload: #{
          id: "https://benchhand.dev/contracts/version/save.schema.json#/$defs/VersionSavePayload",
          version: "0.2.0",
        },
      },
      inputs: #[],
      providers: #[],
      cached: false,
    },
  }
);
@@example(
  AuditEntry,
  #{
    time: "2026-03-02T09:16:40Z",
    call_id: "c-9a0d3b61",
    unknown_tool: true,
    status: "error",
    finding_codes: #["chain.dispatch.unknown_tool"],
    duration_ms: 0,
    provenance: #{
      unknown_tool: true,
      benchhand_version: "0.3.0",
      inputs: #[],
      providers: #[],
      cached: false,
    },
  }
);
// The last two entries are the two lines of one real model.build call, on a copy of tests/fixtures/lamp-fdm in a
// folder with no FreeCAD and no kernel environment: the start returns pending, and the line written when its job
// ended repeats the call_id and job_id. Each holds the status and codes the call had; neither is invented.
@@example(
  AuditEntry,
  #{
    time: "2026-12-31T11:09:52.041Z",
    call_id: "65bf9d88555743e3900a4ca653ad8c72",
    tool: "model.build",
    access: "write",
    stage_gate_class: "none",
    arguments_sha256: "701d838178929148f2eb418c3c97c99636c033fc2efa6874d65299f6df4929d2",
    status: "pending",
    finding_codes: #[],
    duration_ms: 33,
    job_id: "01MB5WNG0QD6YXHRFQSNYVMQEJ",
  }
);
@@example(
  AuditEntry,
  #{
    time: "2026-12-31T11:09:52.164Z",
    call_id: "65bf9d88555743e3900a4ca653ad8c72",
    tool: "model.build",
    access: "write",
    stage_gate_class: "none",
    arguments_sha256: "701d838178929148f2eb418c3c97c99636c033fc2efa6874d65299f6df4929d2",
    status: "error",
    finding_codes: #[
      "build.part_not_built",
      "build.part_not_built",
      "build.part_not_built",
      "build.part_not_built",
      "build.part_not_built",
      "build.part_not_built",
      "chain.job.not_succeeded",
      "fcstd.freecad_missing",
      "output.missing",
      "kernel.reuse_unkeyed",
      "kernel.reuse_unkeyed"
    ],
    duration_ms: 5,
    job_id: "01MB5WNG0QD6YXHRFQSNYVMQEJ",
  }
);

@@example(AuditSettings, #{});
@@example(AuditSettings, #{ retention_days: 90, rotate_bytes: 16777216 });
