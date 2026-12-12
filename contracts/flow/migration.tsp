// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/check.tsp";
import "../common/finding.tsp";
import "../provider/protocol.tsp";
import "../record/common.tsp";
import "../record/product.tsp";
import "../tool/descriptor.tsp";
import "./activation.tsp";
import "./flow.tsp";

using TypeSpec.JsonSchema;
using Flow.Activation;
using Flow.Flow;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/flow/migration/")
namespace Flow.Migration;

const flowMigrateTool: Tool.Descriptor.ToolDescriptor = #{
  name: "flow.migrate",
  title: "Move to the hybrid profile",
  description: "Shows what moving the project to the hybrid flow profile would do, and changes nothing. With apply and the digest of the preview the user saw, it makes the move, and refuses when the preview changed or doesn't show every section.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  flag: "flow-migration",
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of the flow.migrate tool (spec 001, FR-075). Without apply the call returns the preview and changes nothing. An apply carries back the preview_sha256 of the preview the user saw; the body previews again and refuses a different digest with flow.migration.preview_changed and the new preview, writing nothing. The engine refuses an apply whose preview doesn't show every section */
@summary("flow.migrate arguments, provisional")
@id("https://benchhand.github.io/benchhand/contracts/flow/migration.schema.json")
@extension("x-version", "0.1.1")
@extension("x-status", "provisional")
@extension("x-tool", flowMigrateTool)
@extension("x-tool-payload", MigrationResult)
@extension(
  "if",
  #{ properties: #{ apply: #{ `const`: true } }, required: #["apply"] }
)
@extension("then", #{ required: #["preview_sha256"] })
model MigrationInput {
  /** Make the move, not only preview it */
  apply?: boolean = false;

  /** The digest of the preview the user saw, MigrationPreview.preview_sha256 of the preview call. Required with apply */
  preview_sha256?: Provider.Protocol.Sha256;
}

/** What the call did: the preview it judged, and whether it made the move */
model MigrationResult {
  /** Whether the call moved the project to the hybrid profile */
  applied: boolean;

  preview: MigrationPreview;
}

/** What the move to the hybrid profile would do, read-only (FR-075). A section the engine can't show yet is not available, never an empty list. A ready preview shows every section. preview_sha256 binds the whole preview, the project it read included */
@extension("if", #{ properties: #{ status: #{ `const`: "ready" } } })
@extension(
  "then",
  #{
    properties: #{
      phase: #{ properties: #{ available: #{ `const`: true } } },
      commitments: #{ properties: #{ available: #{ `const`: true } } },
      states: #{ properties: #{ available: #{ `const`: true } } },
      failed_versions: #{ properties: #{ available: #{ `const`: true } } },
      expected_checks: #{ properties: #{ available: #{ `const`: true } } },
    },
  }
)
model MigrationPreview {
  status: PreviewStatus;

  /** The phase the record would show under the hybrid profile */
  phase: PhaseSection;

  /** The commitments the move would add, each migrated from a legacy approval and unconfirmed */
  commitments: CommitmentsSection;

  /** The state of every commitment the record would hold after the move */
  states: StatesSection;

  /** The gate decisions the move leaves as they are, in id order */
  kept: KeptGate[];

  /** The versions with a failed result of an expected check, which stay failed */
  failed_versions: VersionsSection;

  /** The check ids the hybrid profile expects that the legacy profile didn't */
  expected_checks: ChecksSection;

  /** The accepted design decisions that name no accepts scope and no owner confirmation confirms, in id order. They stay unscoped (FR-071) */
  unscoped_acceptances: Records.Common.decision[];

  /** Why a section is not available, or why the record can't be previewed */
  findings: Common.Finding.Finding[];

  /** The digest that binds the preview. An apply passes it back, and the move runs only on the same preview */
  preview_sha256: Provider.Protocol.Sha256;
}

/** ready: every section is shown, and an apply may run. incomplete: a section is not available, and an apply refuses. migrated: the record already runs under the hybrid profile, and an apply writes nothing. refused: the record can't be previewed; the findings say why */
union PreviewStatus {
  "ready",
  "incomplete",
  "migrated",
  "refused",
}

/** The phase section: its value when available, and no value when it isn't */
@extension("if", #{ properties: #{ available: #{ `const`: true } } })
@extension("then", #{ required: #["value"] })
@extension("else", #{ not: #{ required: #["value"] } })
model PhaseSection {
  /** Whether the engine can show the section */
  available: boolean;

  value?: FlowPhase;
}

/** The commitments section: its value when available, and no value when it isn't */
@extension("if", #{ properties: #{ available: #{ `const`: true } } })
@extension("then", #{ required: #["value"] })
@extension("else", #{ not: #{ required: #["value"] } })
model CommitmentsSection {
  /** Whether the engine can show the section */
  available: boolean;

  value?: Records.Product.commitment[];
}

/** The commitment states section: its value when available, and no value when it isn't */
@extension("if", #{ properties: #{ available: #{ `const`: true } } })
@extension("then", #{ required: #["value"] })
@extension("else", #{ not: #{ required: #["value"] } })
model StatesSection {
  /** Whether the engine can show the section */
  available: boolean;

  value?: JudgedCommitments;
}

/** The failed versions section: its value when available, and no value when it isn't */
@extension("if", #{ properties: #{ available: #{ `const`: true } } })
@extension("then", #{ required: #["value"] })
@extension("else", #{ not: #{ required: #["value"] } })
model VersionsSection {
  /** Whether the engine can show the section */
  available: boolean;

  value?: Records.Common.version[];
}

/** The newly expected checks section: its value when available, and no value when it isn't */
@extension("if", #{ properties: #{ available: #{ `const`: true } } })
@extension("then", #{ required: #["value"] })
@extension("else", #{ not: #{ required: #["value"] } })
model ChecksSection {
  /** Whether the engine can show the section */
  available: boolean;

  value?: Common.Check.check_id[];
}

/** The state of every commitment the record would hold, in its order, on the version the states were derived on */
model JudgedCommitments {
  /** The version the states were derived on; absent before any version */
  version?: Records.Common.version;

  states: CommitmentFacts[];
}

/** A gate decision the move leaves as it is */
model KeptGate {
  decision: Records.Common.decision;
  gate: Records.Common.gate_id;
}

@@example(MigrationInput, #{ apply: false });
@@example(
  MigrationInput,
  #{
    apply: true,
    preview_sha256: "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0",
  }
);
@@example(
  MigrationResult,
  #{
    applied: false,
    preview: #{
      status: "ready",
      phase: #{
        available: true,
        value: #{
          id: "choose",
          label: "Choose a design",
          view: "risks_and_options",
          stages: #[Records.Common.stage.concept, Records.Common.stage.layout],
        },
      },
      commitments: #{ available: true, value: #[] },
      states: #{ available: true, value: #{ version: "v1", states: #[] } },
      kept: #[#{ decision: "DR-001", gate: "intent_review" }],
      failed_versions: #{ available: true, value: #[] },
      expected_checks: #{ available: true, value: #["fea.stale_cases"] },
      unscoped_acceptances: #["DR-003"],
      findings: #[],
      preview_sha256: "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0",
    },
  }
);
@@example(
  MigrationResult,
  #{
    applied: false,
    preview: #{
      status: "incomplete",
      phase: #{ available: false },
      commitments: #{
        available: true,
        value: #[
          #{
            kind: "approach",
            version: "v1",
            decision: "DR-002",
            basis: #[
              #{
                item: "variant:chosen",
                sha256: "9a8b7c6d5e4f30211203f4e5d6c7b8a99a8b7c6d5e4f30211203f4e5d6c7b8a9",
              }
            ],
            migrated_from: "DR-002",
          }
        ],
      },
      states: #{ available: false },
      kept: #[],
      failed_versions: #{ available: false },
      expected_checks: #{ available: false },
      unscoped_acceptances: #[],
      findings: #[
        #{
          code: "flow.migration.not_available",
          severity: "error",
          path: "design/product.yaml",
          message: "the migration can't show the failed versions yet, so it can't run",
        }
      ],
      preview_sha256: "1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f00f",
    },
  }
);
