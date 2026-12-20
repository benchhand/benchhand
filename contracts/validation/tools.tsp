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
@baseUri("https://benchhand.github.io/benchhand/contracts/validation/tools/")
namespace Validation.Tools;

const recordValidateTool: Tool.Descriptor.ToolDescriptor = #{
  name: "record.validate",
  title: "Validate the record",
  description: "Checks the project's record against its contracts and the cross-document rules, and returns the findings. Needs a project with a record. Changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

const evidenceAssessTool: Tool.Descriptor.ToolDescriptor = #{
  name: "evidence.assess",
  title: "Assess the evidence",
  description: "Assesses the evidence of one sealed version: each obligation's status, the per-level facets and staleness. Needs a sealed version; without `version`, reads the latest. A large version runs as a job.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync-or-job",
  phase: 3,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

const evidenceDigestTool: Tool.Descriptor.ToolDescriptor = #{
  name: "evidence.digest",
  title: "Compute the acceptance digest",
  description: "Returns the acceptance digest of one sealed version and the inventory of hashed files. Needs a sealed version; without `version`, reads the latest.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the payload of evidence.digest (spec 007, FR-028, FR-044; data-model.md, "Phase 3 tool contracts"). It holds the acceptance digest of one sealed version and the inventory of the files hashed into it. evidence_sha256 is the sha256 of {"schema": "cad-acceptance-inventory/1", "files": the sorted [path, sha256] pairs} as canonical JSON, as record/evidence-assessment's formed acceptance has it. A refusal carries no digest, so this payload is only ever whole. The $defs hold the arguments of the three tools, each with its descriptor */
@summary("benchhand evidence.digest payload and spec 007's tool arguments, provisional")
@id("https://benchhand.github.io/benchhand/contracts/validation/tools.schema.json")
@extension("x-version", "0.1.0")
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
