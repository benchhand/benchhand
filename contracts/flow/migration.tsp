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
@baseUri("https://benchhand.dev/contracts/flow/migration/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `flow/migration.schema.json` 0.3.0 removes the `flowMigrateTool` descriptor from its root, so the tool registry no longer holds `flow.migrate`, behind the `flow-migration` flag or otherwise (design-v8.7 §13 and §14, M5.7b; bead `bhn-dvcjf.7`). The published schema doesn't change, but the registry entry goes, which is breaking, so the 0.x contract takes a minor bump. The shapes stay, historical, until M5.7h removes the contract. Its descriptions and examples of the removed tools are historical. Migration note: a call to `flow.migrate` is refused as an unknown tool (`chain.dispatch.unknown_tool`); a v8 project's flow is its `flow.toml`.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `flow/migration.schema.json` moves from 0.1.1 to 0.2.0.
        """,
    },
    #{
      version: "0.1.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `flow/migration.schema.json` (version `0.1.0`) is provisional. Its root, `MigrationInput`, holds the arguments of `flow.migrate`, a write tool (spec 001, FR-075). The root carries the `flowMigrateTool` descriptor, behind the `flow-migration` flag, and the payload is `MigrationResult`: whether the call made the move, and the `MigrationPreview` it judged. The preview holds the status, a section for each part that FR-075 names, the gate decisions the move leaves as they are, the unscoped acceptances, the findings and `preview_sha256`. Each section holds `available` and, only when it is true, its `value`. An `if`, `then` and `else` on the section require the value when it is available and refuse it when it isn't, so a section the engine can't show is never an empty list. The phase is `flow/flow`'s `FlowPhase`, a commitment is `record/product`'s `commitment`, a state is `flow/activation`'s `CommitmentFacts`, and a finding is `common/finding`'s `Finding`, each by `$ref`. `preview_sha256` binds the whole preview, the project it read included. An `if` and `then` make the input's `preview_sha256` required with `apply: true`. The generated Python model leaves out every `if`, `then` and `else`, so a caller checks the raw value with `benchhand_contracts.violations`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Flow.Migration;

/** Historical: the arguments of the flow.migrate tool, which no surface serves since M5.7b; a v8 project's flow is its flow.toml (spec 001, FR-075). Without apply the call returned the preview and changed nothing. An apply carried back the preview_sha256 of the preview the user saw; the body previewed again and refused a different digest with flow.migration.preview_changed and the new preview, writing nothing. The engine refused an apply whose preview didn't show every section */
@summary("flow.migrate arguments, provisional")
@id("https://benchhand.dev/contracts/flow/migration.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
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
