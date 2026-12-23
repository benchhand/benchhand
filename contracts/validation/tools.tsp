// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The inputs and payload of spec 007's three Phase 3 tools and their descriptors (spec 007, FR-028; plan.md,
// Tools; data-model.md, "Phase 3 tool contracts"; research R15). The names are the catalogue's (lead,
// 2026-11-28, 007-Q4). record.validate takes no arguments and has no payload of its own: its findings are the
// envelope's. evidence.assess returns the existing record/evidence-assessment. evidence.digest returns
// EvidenceDigest, this contract's root. Spec 011 owns the descriptor model and the chain.

import "@typespec/json-schema";
import "../record/common.tsp";
import "../record/evidence-assessment.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/validation/tools/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `validation/tools.schema.json` (version `0.2.0`) is provisional. It holds the arguments and payloads of spec 007's three Phase 3 tools and carries their descriptors (spec 007, FR-028 and FR-044; plan.md, Tools; research R15). The names are the catalogue's (lead, 2026-11-28, 007-Q4). Each descriptor is `read`, with stage-gate class `none`, phase 3, no flag and no idempotency key, and the annotations read-only, not destructive, idempotent and closed world:
        
        - `record.validate` (`recordValidateTool`, `sync`): its input, the `$defs` entry `RecordValidateInput`, is `NoArguments`. The payload is `tool/descriptor`'s `NoPayload`, because the findings are the envelope's.
        - `evidence.assess` (`evidenceAssessTool`, `sync-or-job`): its input, `EvidenceAssessInput`, holds the optional `version`, a `record/common` `version`. The payload is `record/evidence-assessment`.
        - `evidence.digest` (`evidenceDigestTool`, `sync`): its input, `EvidenceDigestInput`, holds the optional `version`. The payload is the root, `EvidenceDigest`. It requires `evidence_sha256`, a `record/common` `sha256`, and `inventory`, a map from project path to `sha256`, and refuses any other key.
        
        Without a `version`, both evidence tools resolve the latest sealed version once. Bead `bhn-f9nh` builds the bodies. Spec 007 owns the contract. Migration note: none, because no message of these shapes existed before.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `validation/tools.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Validation.Tools;

const recordValidateTool: Tool.Descriptor.ToolDescriptor = #{
  name: "record.validate",
  title: "Validate the record",
  description: "Checks the project's record against its contracts and the cross-document rules, and returns the findings. Needs a project with a record. Changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const evidenceAssessTool: Tool.Descriptor.ToolDescriptor = #{
  name: "evidence.assess",
  title: "Assess the evidence",
  description: "Assesses the evidence of one sealed version: each obligation's status, the per-level facets and staleness. Needs a sealed version; without `version`, reads the latest. A large version runs as a job.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync-or-job",
  phase: 3,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const evidenceDigestTool: Tool.Descriptor.ToolDescriptor = #{
  name: "evidence.digest",
  title: "Compute the acceptance digest",
  description: "Returns the acceptance digest of one sealed version and the inventory of hashed files. Needs a sealed version; without `version`, reads the latest.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the payload of evidence.digest (spec 007, FR-028, FR-044; data-model.md, "Phase 3 tool contracts"). It holds the acceptance digest of one sealed version and the inventory of the files hashed into it. evidence_sha256 is the sha256 of {"schema": "cad-acceptance-inventory/1", "files": the sorted [path, sha256] pairs} as canonical JSON, as record/evidence-assessment's formed acceptance has it. A refusal carries no digest, so this payload is only ever whole. The $defs hold the arguments of the three tools, each with its descriptor */
@summary("benchhand evidence.digest payload and spec 007's tool arguments, provisional")
@id("https://benchhand.dev/contracts/validation/tools.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model EvidenceDigest {
  /** The acceptance digest of the version */
  evidence_sha256: Records.Common.sha256;

  /** Each file hashed into the digest: its project-relative path to the sha256 of its bytes */
  inventory: Record<Records.Common.sha256>;
}

/** The arguments of record.validate, which takes none. Its payload is NoPayload: the findings are the envelope's */
@extension("x-tool", recordValidateTool)
@extension("x-tool-payload", Tool.Descriptor.NoPayload)
model RecordValidateInput is Tool.Descriptor.NoArguments;

/** The arguments of evidence.assess, whose payload is record/evidence-assessment */
@extension("x-tool", evidenceAssessTool)
@extension("x-tool-payload", Records.EvidenceAssessment.EvidenceAssessment)
model EvidenceAssessInput {
  /** The sealed version to assess. Without it, the tool resolves the latest sealed version once, before any other work */
  version?: Records.Common.version;
}

/** The arguments of evidence.digest, whose payload is EvidenceDigest */
@extension("x-tool", evidenceDigestTool)
@extension("x-tool-payload", EvidenceDigest)
model EvidenceDigestInput {
  /** The sealed version whose digest to compute. Without it, the tool resolves the latest sealed version once, before any other work */
  version?: Records.Common.version;
}

@@example(
  EvidenceDigest,
  #{
    evidence_sha256: "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
    inventory: #{
      `design/verification.csv`: "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
    },
  }
);
@@example(RecordValidateInput, #{});
@@example(EvidenceAssessInput, #{ version: "v3" });
@@example(EvidenceAssessInput, #{});
@@example(EvidenceDigestInput, #{ version: "v3" });
@@example(EvidenceDigestInput, #{});
