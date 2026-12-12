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
@baseUri("https://benchhand.github.io/benchhand/contracts/tool/audit/")
namespace Tool.Audit;

/** Provisional: one tool call's audit entry, written when the call ends. A known tool is named by tool, with its access and stage-gate class; an unknown tool name only by unknown_tool: true, with no name and no hash. An unknown tool name's entry has status error, no access, class or arguments digest, and a provenance stamp, if any, that also has unknown_tool: true and holds no arguments digest. A dispatch refusal has no access, class or arguments digest, and a validation refusal no arguments digest. reason_code appears only on a refused entry with findings, and every such entry has one. Its producer sets it to the first of finding_codes. job_id is on a pending start's entry and on the entry that finalising the job writes. An entry holds no argument value and no free text */
@summary("benchhand audit entry, provisional")
@id("https://benchhand.github.io/benchhand/contracts/tool/audit.schema.json")
@extension("x-version", "0.2.0")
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

// The provenance stamps are tool/provenance's examples, and the tool is the one of tool/registry's example.

@@example(
  AuditEntry,
  #{
    time: "2026-03-02T09:14:07.412Z",
    call_id: "c-7f3a91d2",
    tool: "version.seal",
    access: "write",
    stage_gate_class: "seal",
    arguments_sha256: "3f2a9c1e7b5d40868a1f6e2c9d3b7a5014e8c6f2a9d3b1e7c5f08a2d4b6e9c13",
    status: "ok",
    finding_codes: #[],
    duration_ms: 214,
    provenance: #{
      tool: "version.seal",
      benchhand_version: "0.3.0",
      contracts: #{
        input: #{
          id: "https://benchhand.github.io/benchhand/contracts/versioning/seal.schema.json#/$defs/VersionSealInput",
          version: "0.1.0",
        },
        payload: #{
          id: "https://benchhand.github.io/benchhand/contracts/versioning/seal.schema.json#/$defs/VersionSealPayload",
          version: "0.1.0",
        },
      },
      arguments_sha256: "3f2a9c1e7b5d40868a1f6e2c9d3b7a5014e8c6f2a9d3b1e7c5f08a2d4b6e9c13",
      inputs: #[
        #{
          path: "design/product.yaml",
          sha256: "c4e7a1d3f6b9e2a5c8d1f4b7e3a6c9d2f5b8e1a4c7d3f6b9e2a5c8d1f4b7e3a6",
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
    tool: "version.seal",
    access: "write",
    stage_gate_class: "seal",
    arguments_sha256: "8d1f4b7e3a6c9d2f5b8e1a4c7d3f6b9e2a5c8d1f4b7e3a6c9d2f5b8e1a4c7d3f",
    status: "refused",
    reason_code: "flow.stage.gate_closed",
    finding_codes: #["flow.stage.gate_closed", "record.version_unsupported"],
    duration_ms: 9,
  }
);
@@example(
  AuditEntry,
  #{
    time: "2026-03-02T09:16:02Z",
    call_id: "c-51ce2f07",
    tool: "version.seal",
    access: "write",
    stage_gate_class: "seal",
    status: "refused",
    reason_code: "chain.validation.argument_invalid",
    finding_codes: #["chain.validation.argument_invalid"],
    duration_ms: 2,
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
@@example(
  AuditEntry,
  #{
    time: "2026-03-02T09:17:11Z",
    call_id: "c-e2b7740c",
    tool: "collision.sweep",
    access: "read",
    stage_gate_class: "none",
    arguments_sha256: "b7e3a6c9d2f5b8e1a4c7d3f6b9e2a5c8d1f4b7e3a6c9d2f5b8e1a4c7d3f6b9e2",
    status: "pending",
    finding_codes: #[],
    duration_ms: 31,
    job_id: "3f9c1a7b02de",
  }
);
@@example(
  AuditEntry,
  #{
    time: "2026-03-02T09:19:45Z",
    call_id: "c-e2b7740c",
    tool: "collision.sweep",
    access: "read",
    stage_gate_class: "none",
    arguments_sha256: "b7e3a6c9d2f5b8e1a4c7d3f6b9e2a5c8d1f4b7e3a6c9d2f5b8e1a4c7d3f6b9e2",
    status: "ok",
    finding_codes: #["collision.pair.clearance_low"],
    duration_ms: 154000,
    job_id: "3f9c1a7b02de",
  }
);

@@example(AuditSettings, #{});
@@example(AuditSettings, #{ retention_days: 90, rotate_bytes: 16777216 });
